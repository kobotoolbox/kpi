import threading
from datetime import timedelta
from unittest.mock import MagicMock, call, patch

import pytest
from billiard.exceptions import SoftTimeLimitExceeded
from constance import config
from constance.test import override_config
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from kpi.models import Asset
from ..constants import PURGER_SLOT_KEY
from ..models.account import AccountTrash
from ..models.attachment import AttachmentTrash
from ..models.base import TrashPriority, TrashStatus
from ..models.project import ProjectTrash
from ..purgers.base import ChunkResult
from ..tasks.purger import purge_trash, start_purgers
from ..utils.purger import (
    TRASH_MODELS,
    claim_trash_records,
    count_free_purger_slots,
    purger_slot,
    run_purger,
)

MINUTE = 60
# Indexes of the trash models in the rotation of the claim
ACCOUNT, PROJECT, ATTACHMENT = (
    TRASH_MODELS.index(model) for model in (AccountTrash, ProjectTrash, AttachmentTrash)
)


def _clear_purger_slots():
    cache.delete_many([PURGER_SLOT_KEY.format(index=index) for index in range(10)])


class PurgerSlotTestCase(TestCase):
    """
    Test how purgers take, release and count purger slots
    """

    def setUp(self):
        _clear_purger_slots()

    def tearDown(self):
        _clear_purger_slots()

    @override_config(TRASH_BIN_PURGER_SLOTS=2)
    def test_purger_takes_the_first_free_slot_and_releases_it(self):
        slot_key = PURGER_SLOT_KEY.format(index=0)

        with purger_slot() as slot_index:
            assert slot_index == 0
            assert cache.has_key(slot_key)
            assert 0 < cache.ttl(slot_key) <= settings.TRASH_BIN_PURGER_TIME_LIMIT

        assert not cache.has_key(slot_key)

    @override_config(TRASH_BIN_PURGER_SLOTS=2)
    def test_purger_takes_the_next_slot_when_the_first_one_is_taken(self):
        with purger_slot() as first_index:
            with purger_slot() as second_index:
                assert first_index == 0
                assert second_index == 1

    @override_config(TRASH_BIN_PURGER_SLOTS=1)
    def test_purger_gets_no_slot_when_all_are_taken(self):
        with purger_slot():
            with purger_slot() as slot_index:
                assert slot_index is None

            # The purger that got no slot must not release the slot of another
            assert cache.has_key(PURGER_SLOT_KEY.format(index=0))

    @override_config(TRASH_BIN_PURGER_SLOTS=0)
    def test_purger_gets_no_slot_when_purging_is_paused(self):
        with purger_slot() as slot_index:
            assert slot_index is None

    @override_config(TRASH_BIN_PURGER_SLOTS=1)
    def test_slot_is_released_when_the_purger_raises(self):
        with pytest.raises(RuntimeError):
            with purger_slot():
                raise RuntimeError

        assert not cache.has_key(PURGER_SLOT_KEY.format(index=0))

    @override_config(TRASH_BIN_PURGER_SLOTS=3)
    def test_count_free_purger_slots(self):
        assert count_free_purger_slots() == 3

        with purger_slot():
            assert count_free_purger_slots() == 2

        assert count_free_purger_slots() == 3


@override_config(TRASH_BIN_PURGER_SLOTS=2)
@override_settings(TRASH_BIN_PURGER_TIME_BUDGET=5 * MINUTE)
@patch('kobo.apps.trash_bin.utils.purger.claim_trash_records')
@patch('kobo.apps.trash_bin.utils.purger.time')
class RunPurgerTestCase(TestCase):
    """
    Test the loop of a purger: its time budget, and when it exits
    """

    def setUp(self):
        # The trash model of the claimed records, which purges them
        self.trash_model = MagicMock()
        self.purge_chunk_mock = self.trash_model.purge_chunk

    def test_next_chunk_starts_when_it_fits_in_the_budget(self, time_mock, claim_mock):
        # After four 1-minute chunks, 4 + 1 = 5 minutes: a fifth chunk starts
        self._run_chunks(time_mock, claim_mock, [1, 1, 1, 1, 1])

        assert self.purge_chunk_mock.call_count == 5

    def test_purger_exits_when_the_next_chunk_could_not_end_in_time(
        self, time_mock, claim_mock
    ):
        # After 3 chunks, 2 + 1 + 1 = 4 minutes, and the longest took 2:
        # 4 + 2 = 6 minutes, so the fourth does not start
        self._run_chunks(time_mock, claim_mock, [2, 1, 1, 1])

        assert self.purge_chunk_mock.call_count == 3

    def test_first_chunk_starts_even_if_it_takes_the_whole_budget(
        self, time_mock, claim_mock
    ):
        self._run_chunks(time_mock, claim_mock, [10, 1])

        assert self.purge_chunk_mock.call_count == 1

    def test_purger_exits_when_nothing_can_be_claimed(self, time_mock, claim_mock):
        time_mock.monotonic.return_value = 0
        claim_mock.return_value = None

        run_purger(slot_index=0)

        claim_mock.assert_called_once()
        self.purge_chunk_mock.assert_not_called()

    @patch('kobo.apps.trash_bin.utils.purger.random.randrange', return_value=PROJECT)
    def test_each_claim_starts_with_the_next_trash_model(
        self, randrange_mock, time_mock, claim_mock
    ):
        time_mock.monotonic.return_value = 0
        claim = (self.trash_model, [MagicMock()])
        claim_mock.side_effect = [claim, claim, claim, None]

        run_purger(slot_index=0)

        # Each claim starts with the next model, from the random one, and the
        # rotation wraps around
        assert claim_mock.call_args_list == [
            call(PROJECT),
            call(ATTACHMENT),
            call(ACCOUNT),
            call(PROJECT),
        ]

    def test_purger_exits_when_the_slot_count_drops_to_its_slot(
        self, time_mock, claim_mock
    ):
        time_mock.monotonic.return_value = 0
        claim_mock.return_value = (self.trash_model, [MagicMock()])

        def lower_slot_count(records):
            config.TRASH_BIN_PURGER_SLOTS = 1

        self.purge_chunk_mock.side_effect = lower_slot_count

        run_purger(slot_index=1)

        assert self.purge_chunk_mock.call_count == 1

    @override_config(TRASH_BIN_PURGER_SLOTS=0)
    def test_purger_starts_no_chunk_when_purging_is_paused(self, time_mock, claim_mock):
        time_mock.monotonic.return_value = 0

        run_purger(slot_index=0)

        claim_mock.assert_not_called()

    def _run_chunks(self, time_mock, claim_mock, minutes):
        """
        Run a purger whose chunks take `minutes`, one value per chunk.
        """

        clock = {'now': 0}
        durations = iter(minutes)
        records = [MagicMock()]

        def advance_clock(claimed_records):
            assert claimed_records == records
            clock['now'] += next(durations) * MINUTE

        time_mock.monotonic.side_effect = lambda: clock['now']
        claim_mock.return_value = (self.trash_model, records)
        self.purge_chunk_mock.side_effect = advance_clock

        run_purger(slot_index=0)


class TrashRecordsMixin:
    """
    Create trash records of the three trash models, trashed `days_ago` days ago
    """

    def setUp(self):
        super().setUp()
        self.trash_author = get_user_model().objects.create(username='trash_author')

    def _account_trash(self, days_ago: int, **fields) -> AccountTrash:
        user = get_user_model().objects.create(
            username=f'trashed_user_{get_user_model().objects.count()}'
        )
        return AccountTrash.objects.create(
            user=user,
            request_author=self.trash_author,
            date_created=timezone.now() - timedelta(days=days_ago),
            **fields,
        )

    def _attachment_trash(self, days_ago: int, **fields) -> AttachmentTrash:
        # `bulk_create()` skips `AttachmentTrash.save()`, which requires an
        # attachment that the claim does not read
        (record,) = AttachmentTrash.objects.bulk_create(
            [
                AttachmentTrash(
                    attachment_id=AttachmentTrash.objects.count() + 1,
                    request_author=self.trash_author,
                    date_created=timezone.now() - timedelta(days=days_ago),
                    **fields,
                )
            ]
        )
        return record

    def _project_trash(self, days_ago: int, **fields) -> ProjectTrash:
        asset = Asset.objects.create(owner=self.trash_author, asset_type='survey')
        return ProjectTrash.objects.create(
            asset=asset,
            request_author=self.trash_author,
            date_created=timezone.now() - timedelta(days=days_ago),
            **fields,
        )


class PurgeChunkTestCase(TrashRecordsMixin, TestCase):
    """
    Test what `purge_chunk()` does with the claimed records, whatever their
    trash model
    """

    def test_first_chunk_only_marks_the_records_as_started(self):
        project_trash = self._project_trash(days_ago=31)

        with patch.object(ProjectTrash, 'purger_class') as purger_class_mock:
            assert ProjectTrash.purge_chunk([project_trash]) == ChunkResult.MORE_TO_DO

        project_trash.refresh_from_db()
        assert project_trash.status == TrashStatus.STARTED
        assert not purger_class_mock.called

    def test_chunk_that_deletes_something_resets_the_failures(self):
        project_trash = self._project_trash(
            days_ago=31,
            status=TrashStatus.STARTED,
            attempts=3,
            next_attempt_at=timezone.now() - timedelta(minutes=1),
            last_error='RuntimeError: boom',
        )

        with patch.object(ProjectTrash, 'purger_class') as purger_class_mock:
            purger_class_mock.return_value.process_chunk.return_value = (
                ChunkResult.MORE_TO_DO
            )
            ProjectTrash.purge_chunk([project_trash])

        project_trash.refresh_from_db()
        assert project_trash.attempts == 0
        assert project_trash.next_attempt_at is None
        assert project_trash.last_error == 'RuntimeError: boom'

    def test_chunk_without_records_is_done(self):
        assert ProjectTrash.purge_chunk([]) == ChunkResult.DONE


@override_settings(TRASH_BIN_PURGER_MAX_ATTEMPTS=10)
class RecordFailureTestCase(TrashRecordsMixin, TestCase):
    """
    Test how a failed chunk is counted on its trash records
    """

    def test_each_record_counts_its_own_failures(self):
        first = self._attachment_trash(days_ago=31, status=TrashStatus.STARTED)
        second = self._attachment_trash(
            days_ago=31, status=TrashStatus.STARTED, attempts=2
        )

        AttachmentTrash.record_failure([first, second], 'RuntimeError: boom')

        first.refresh_from_db()
        second.refresh_from_db()
        assert (first.attempts, second.attempts) == (1, 3)
        assert first.last_error == second.last_error == 'RuntimeError: boom'

    def test_record_is_failed_after_the_last_attempt(self):
        project_trash = self._project_trash(
            days_ago=31, status=TrashStatus.STARTED, attempts=8
        )

        ProjectTrash.record_failure([project_trash], 'RuntimeError: boom')
        project_trash.refresh_from_db()
        assert project_trash.status == TrashStatus.STARTED

        ProjectTrash.record_failure([project_trash], 'RuntimeError: boom')
        project_trash.refresh_from_db()
        assert project_trash.status == TrashStatus.FAILED
        assert project_trash.attempts == 10

    def test_retry_delay_doubles_up_to_a_day(self):
        expected_delays = {
            0: timedelta(minutes=5),
            1: timedelta(minutes=10),
            4: timedelta(minutes=80),
            9: timedelta(hours=24),
        }
        records = {
            attempts: self._project_trash(
                days_ago=31, status=TrashStatus.STARTED, attempts=attempts
            )
            for attempts in expected_delays
        }

        before = timezone.now()
        for project_trash in records.values():
            ProjectTrash.record_failure([project_trash], 'RuntimeError: boom')
        after = timezone.now()

        for attempts, project_trash in records.items():
            project_trash.refresh_from_db()
            delay = expected_delays[attempts]
            assert before + delay <= project_trash.next_attempt_at <= after + delay


@override_config(TRASH_BIN_PURGER_SLOTS=1)
class ChunkFailureTestCase(TrashRecordsMixin, TestCase):
    """
    Test what a purger does when a chunk raises
    """

    def test_failed_chunk_is_counted_and_the_purger_goes_on(self):
        failing = self._project_trash(
            days_ago=31, status=TrashStatus.STARTED, empty_now=True
        )
        other = self._project_trash(
            days_ago=1, status=TrashStatus.STARTED, empty_now=True
        )

        with patch.object(ProjectTrash, 'purger_class') as purger_class_mock:
            # The failing record goes first. The other one waits for its
            # children, so that nothing is claimed after it
            purger_class_mock.return_value.process_chunk.side_effect = [
                RuntimeError('boom'),
                ChunkResult.WAITING_FOR_CHILDREN,
            ]
            run_purger(slot_index=0)

        failing.refresh_from_db()
        assert failing.attempts == 1
        assert failing.last_error == 'RuntimeError: boom'
        assert failing.next_attempt_at > timezone.now()
        # The purger went on with the next claim
        assert purger_class_mock.return_value.process_chunk.call_count == 2
        other.refresh_from_db()
        assert other.attempts == 0

    def test_only_the_records_that_caused_the_error_count_a_failure(self):
        culprit = self._attachment_trash(
            days_ago=31, status=TrashStatus.STARTED, empty_now=True
        )
        healthy = self._attachment_trash(
            days_ago=31, status=TrashStatus.STARTED, empty_now=True
        )

        with patch.object(
            AttachmentTrash, 'purger_class'
        ) as purger_class_mock, patch.object(
            AttachmentTrash, 'get_failed_records', return_value=[culprit]
        ):
            # Both records fail together, then the healthy one is claimed again
            # at once, and waits for its children, so that nothing is claimed
            # after it
            purger_class_mock.return_value.process_chunk.side_effect = [
                RuntimeError('boom'),
                ChunkResult.WAITING_FOR_CHILDREN,
            ]
            run_purger(slot_index=0)

        culprit.refresh_from_db()
        healthy.refresh_from_db()
        assert culprit.attempts == 1
        assert healthy.attempts == 0
        assert purger_class_mock.return_value.process_chunk.call_count == 2

    def test_soft_time_limit_is_counted_as_a_failure(self):
        project_trash = self._project_trash(
            days_ago=31, status=TrashStatus.STARTED, empty_now=True
        )

        with patch.object(ProjectTrash, 'purger_class') as purger_class_mock:
            purger_class_mock.return_value.process_chunk.side_effect = (
                SoftTimeLimitExceeded()
            )
            run_purger(slot_index=0)

        project_trash.refresh_from_db()
        assert project_trash.attempts == 1
        assert project_trash.last_error == 'SoftTimeLimitExceeded'

    def test_writes_of_a_failed_chunk_are_undone(self):
        project_trash = self._project_trash(
            days_ago=31, status=TrashStatus.STARTED, empty_now=True
        )

        def rename_then_fail():
            Asset.objects.filter(pk=project_trash.asset_id).update(name='Renamed')
            raise RuntimeError('boom')

        with patch.object(ProjectTrash, 'purger_class') as purger_class_mock:
            purger_class_mock.return_value.process_chunk.side_effect = rename_then_fail
            run_purger(slot_index=0)

        assert Asset.objects.get(pk=project_trash.asset_id).name != 'Renamed'
        project_trash.refresh_from_db()
        assert project_trash.attempts == 1


@override_config(
    AUTO_EMPTY_TRASH_BIN=True,
    ACCOUNT_TRASH_RETENTION=30,
    ATTACHMENT_TRASH_RETENTION=30,
    PROJECT_TRASH_RETENTION=30,
)
@patch.object(AttachmentTrash, 'purger_batch_size', 3)
class ClaimTrashRecordsTestCase(TrashRecordsMixin, TestCase):
    """
    Test which due trash records a purger claims, and in which order
    """

    def test_claim_starts_with_the_given_trash_model(self):
        account_trash = self._account_trash(days_ago=31)
        project_trash = self._project_trash(days_ago=31)
        attachment_trash = self._attachment_trash(days_ago=31)

        assert claim_trash_records(ACCOUNT) == (AccountTrash, [account_trash])
        assert claim_trash_records(PROJECT) == (ProjectTrash, [project_trash])
        assert claim_trash_records(ATTACHMENT) == (AttachmentTrash, [attachment_trash])

    def test_claim_moves_to_the_next_trash_model_when_nothing_is_due(self):
        account_trash = self._account_trash(days_ago=31)

        assert claim_trash_records(PROJECT) == (AccountTrash, [account_trash])

    def test_user_records_of_any_model_go_before_system_records(self):
        self._attachment_trash(days_ago=60, priority=TrashPriority.SYSTEM)
        account_trash = self._account_trash(days_ago=31)

        assert claim_trash_records(ATTACHMENT) == (AccountTrash, [account_trash])

    def test_system_records_are_claimed_when_no_user_record_is_due(self):
        attachment_trash = self._attachment_trash(
            days_ago=31, priority=TrashPriority.SYSTEM
        )

        assert claim_trash_records(ACCOUNT) == (AttachmentTrash, [attachment_trash])

    def test_empty_now_records_go_before_older_records(self):
        self._project_trash(days_ago=60)
        project_trash = self._project_trash(days_ago=1, empty_now=True)

        assert claim_trash_records(PROJECT) == (ProjectTrash, [project_trash])

    def test_oldest_due_record_goes_first(self):
        self._project_trash(days_ago=31)
        project_trash = self._project_trash(days_ago=60)

        assert claim_trash_records(PROJECT) == (ProjectTrash, [project_trash])

    def test_attachment_claim_fills_up_with_the_oldest_due_records(self):
        empty_now = self._attachment_trash(days_ago=1, empty_now=True)
        # The newest due record does not fit in the chunk size of 3
        self._attachment_trash(days_ago=31)
        oldest = self._attachment_trash(days_ago=60)
        middle = self._attachment_trash(days_ago=45)

        assert claim_trash_records(ATTACHMENT) == (
            AttachmentTrash,
            [empty_now, oldest, middle],
        )

    def test_records_that_are_not_due_are_not_claimed(self):
        self._account_trash(days_ago=29)
        self._project_trash(days_ago=60, status=TrashStatus.FAILED)
        self._attachment_trash(
            days_ago=60,
            empty_now=True,
            next_attempt_at=timezone.now() + timedelta(minutes=5),
        )

        assert claim_trash_records(ACCOUNT) is None

    def test_record_is_claimed_again_once_its_next_attempt_time_has_passed(self):
        account_trash = self._account_trash(
            days_ago=31, next_attempt_at=timezone.now() - timedelta(minutes=1)
        )

        assert claim_trash_records(ACCOUNT) == (AccountTrash, [account_trash])

    @override_config(AUTO_EMPTY_TRASH_BIN=False)
    def test_only_empty_now_records_are_claimed_when_auto_empty_is_off(self):
        self._attachment_trash(days_ago=60)
        empty_now = self._attachment_trash(days_ago=1, empty_now=True)

        assert claim_trash_records(ATTACHMENT) == (AttachmentTrash, [empty_now])

    @override_config(PROJECT_TRASH_RETENTION=90)
    def test_claim_follows_the_current_retention(self):
        self._project_trash(days_ago=60)

        assert claim_trash_records(PROJECT) is None


@override_config(AUTO_EMPTY_TRASH_BIN=True, PROJECT_TRASH_RETENTION=30)
class ClaimSkipLockedTestCase(TrashRecordsMixin, TransactionTestCase):
    """
    Test that a purger skips the trash records that another purger holds
    """

    def test_claim_skips_the_records_that_another_purger_holds(self):
        held = self._project_trash(days_ago=60)
        free = self._project_trash(days_ago=31)
        record_held = threading.Event()
        claim_done = threading.Event()

        def hold_oldest_record():
            try:
                with transaction.atomic():
                    assert claim_trash_records(PROJECT) == (ProjectTrash, [held])
                    record_held.set()
                    claim_done.wait(timeout=10)
            finally:
                connection.close()

        other_purger = threading.Thread(target=hold_oldest_record)
        other_purger.start()
        try:
            assert record_held.wait(timeout=10)
            with transaction.atomic():
                assert claim_trash_records(PROJECT) == (ProjectTrash, [free])
        finally:
            claim_done.set()
            other_purger.join()


class PurgerTasksTestCase(TestCase):
    """
    Test the purger task and the starter that sends purgers
    """

    def setUp(self):
        _clear_purger_slots()

    def tearDown(self):
        _clear_purger_slots()

    @override_config(TRASH_BIN_PURGER_SLOTS=2)
    @patch('kobo.apps.trash_bin.tasks.purger.run_purger')
    def test_purge_trash_runs_in_a_slot_and_releases_it(self, run_purger_mock):
        purge_trash()

        run_purger_mock.assert_called_once_with(0)
        assert count_free_purger_slots() == 2

    @override_config(TRASH_BIN_PURGER_SLOTS=1)
    @patch('kobo.apps.trash_bin.tasks.purger.run_purger')
    def test_purge_trash_does_nothing_when_all_slots_are_taken(self, run_purger_mock):
        with purger_slot():
            purge_trash()

        run_purger_mock.assert_not_called()

    @override_config(TRASH_BIN_PURGER_SLOTS=3)
    @patch('kobo.apps.trash_bin.tasks.purger.purge_trash.apply_async')
    def test_start_purgers_sends_one_purger_per_free_slot(self, apply_async_mock):
        with purger_slot():
            start_purgers()

        assert apply_async_mock.call_args_list == [
            call(expires=settings.TRASH_BIN_PURGER_MESSAGE_EXPIRY),
            call(expires=settings.TRASH_BIN_PURGER_MESSAGE_EXPIRY),
        ]

    @override_config(TRASH_BIN_PURGER_SLOTS=0)
    @patch('kobo.apps.trash_bin.tasks.purger.purge_trash.apply_async')
    def test_start_purgers_sends_nothing_when_purging_is_paused(self, apply_async_mock):
        start_purgers()

        apply_async_mock.assert_not_called()

from unittest.mock import MagicMock, call, patch

import pytest
from constance import config
from constance.test import override_config
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings

from ..constants import PURGER_SLOT_KEY
from ..tasks.purger import purge_trash, start_purgers
from ..utils.purger import count_free_purger_slots, purger_slot, run_purger

MINUTE = 60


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
@patch('kobo.apps.trash_bin.utils.purger.purge_chunk')
@patch('kobo.apps.trash_bin.utils.purger.claim_trash_records')
@patch('kobo.apps.trash_bin.utils.purger.time')
class RunPurgerTestCase(TestCase):
    """
    Test the loop of a purger: its time budget, and when it exits
    """

    def test_next_chunk_starts_when_it_fits_in_the_budget(
        self, time_mock, claim_mock, purge_chunk_mock
    ):
        # After four 1-minute chunks, 4 + 1 = 5 minutes: a fifth chunk starts
        self._run_chunks(time_mock, claim_mock, purge_chunk_mock, [1, 1, 1, 1, 1])

        assert purge_chunk_mock.call_count == 5

    def test_purger_exits_when_the_next_chunk_could_not_end_in_time(
        self, time_mock, claim_mock, purge_chunk_mock
    ):
        # After 4 minutes with a 2-minute chunk, 4 + 2 = 6 minutes: it exits
        self._run_chunks(time_mock, claim_mock, purge_chunk_mock, [2, 1, 1, 1])

        assert purge_chunk_mock.call_count == 3

    def test_first_chunk_starts_even_if_it_takes_the_whole_budget(
        self, time_mock, claim_mock, purge_chunk_mock
    ):
        self._run_chunks(time_mock, claim_mock, purge_chunk_mock, [10, 1])

        assert purge_chunk_mock.call_count == 1

    def test_purger_exits_when_nothing_can_be_claimed(
        self, time_mock, claim_mock, purge_chunk_mock
    ):
        time_mock.monotonic.return_value = 0
        claim_mock.return_value = []

        run_purger(slot_index=0)

        claim_mock.assert_called_once_with()
        purge_chunk_mock.assert_not_called()

    def test_purger_exits_when_the_slot_count_drops_to_its_slot(
        self, time_mock, claim_mock, purge_chunk_mock
    ):
        time_mock.monotonic.return_value = 0
        claim_mock.return_value = [MagicMock()]

        def lower_slot_count(records):
            config.TRASH_BIN_PURGER_SLOTS = 1

        purge_chunk_mock.side_effect = lower_slot_count

        run_purger(slot_index=1)

        assert purge_chunk_mock.call_count == 1

    @override_config(TRASH_BIN_PURGER_SLOTS=0)
    def test_purger_starts_no_chunk_when_purging_is_paused(
        self, time_mock, claim_mock, purge_chunk_mock
    ):
        time_mock.monotonic.return_value = 0

        run_purger(slot_index=0)

        claim_mock.assert_not_called()

    def _run_chunks(self, time_mock, claim_mock, purge_chunk_mock, minutes):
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
        claim_mock.return_value = records
        purge_chunk_mock.side_effect = advance_clock

        run_purger(slot_index=0)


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

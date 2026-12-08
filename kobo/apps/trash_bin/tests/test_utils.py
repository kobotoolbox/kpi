from datetime import timedelta
from unittest.mock import patch

import pytest
from constance import config
from constance.test import override_config
from ddt import data, ddt, unpack
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError
from django.db.models.signals import pre_delete
from django.http import Http404
from django.test import TestCase, override_settings
from django.utils import timezone
from freezegun import freeze_time

from kobo.apps.audit_log.models import (
    AuditAction,
    AuditLog,
    AuditType,
    ProjectHistoryLog,
)
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.exceptions import TemporarilyUnavailableError
from kobo.apps.openrosa.apps.logger.models import Attachment, Instance, XForm
from kobo.apps.openrosa.apps.logger.models.attachment import AttachmentDeleteStatus
from kobo.apps.openrosa.apps.logger.signals import pre_delete_attachment
from kpi.exceptions import MissingXFormException
from kpi.models import Asset
from kpi.tests.mixins.create_asset_and_submission_mixin import AssetSubmissionTestMixin
from ..exceptions import TrashIntegrityError, TrashTaskInProgressError
from ..models import TrashStatus
from ..models.account import AccountTrash
from ..models.attachment import AttachmentTrash
from ..models.project import ProjectTrash
from ..purgers import SubmissionPurger
from ..tasks import (
    empty_account,
    task_restarter,
)
from ..utils import (
    move_to_trash,
    process_deletion,
    put_back,
    trash_bin_task_failure,
    trash_bin_task_retry,
)
from ..utils.purger import run_purger


@ddt
class AccountTrashTestCase(TestCase):

    fixtures = ['test_data']

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3375')
    def test_delete_user(self):
        """
        Test everything related to user is deleted even their account
        """
        someuser = get_user_model().objects.get(username='someuser')
        someuser_uid = someuser.extra_details.uid
        someuser_id = someuser.pk
        admin = get_user_model().objects.get(username='adminuser')

        # Create dummy logs for someuser
        audit_log = AuditLog.objects.create(
            app_label='foo',
            model_name='bar',
            object_id=1,
            user=someuser,
            log_type=AuditType.ACCESS,
        )

        grace_period = 0
        assert someuser.assets.count() == 2
        assert not AccountTrash.objects.filter(user=someuser).exists()
        move_to_trash(
            request_author=admin,
            objects_list=[
                {
                    'pk': someuser.pk,
                    'username': someuser.username,
                }
            ],
            grace_period=grace_period,
            trash_type='user',
            retain_placeholder=False,
        )
        account_trash = AccountTrash.objects.get(user=someuser)
        empty_account.apply([account_trash.pk])

        assert not get_user_model().objects.filter(pk=someuser_id).exists()
        assert not Asset.objects.filter(owner_id=someuser_id).exists()
        assert not AccountTrash.objects.filter(user_id=someuser_id).exists()

        # Ensure logs have been anonymized
        audit_log.refresh_from_db()
        assert audit_log.user is None
        assert audit_log.user_uid == someuser_uid

    @pytest.mark.skip(
        reason='The old deletion tasks do nothing, see DEV-3370 and DEV-3375'
    )
    def test_delete_user_starts_deletion_right_away(self):
        """
        "Delete selected users" uses a grace period of 0: the deletion must be
        sent as soon as the transaction commits, without waiting for
        `task_restarter`
        """
        someuser = get_user_model().objects.get(username='someuser')
        someuser_id = someuser.pk
        admin = get_user_model().objects.get(username='adminuser')

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            move_to_trash(
                request_author=admin,
                objects_list=[{'pk': someuser.pk, 'username': someuser.username}],
                grace_period=0,
                trash_type='user',
                retain_placeholder=False,
            )

        assert len(callbacks) == 1
        assert not get_user_model().objects.filter(pk=someuser_id).exists()
        assert not AccountTrash.objects.filter(user_id=someuser_id).exists()

    def test_move_to_trash(self):
        someuser = get_user_model().objects.get(username='someuser')
        someuser_id = someuser.pk
        grace_period = 1
        assert not AccountTrash.objects.filter(user=someuser).exists()

        before = timezone.now()
        move_to_trash(
            request_author=someuser,
            objects_list=[
                {
                    'pk': someuser.pk,
                    'username': someuser.username,
                }
            ],
            grace_period=grace_period,
            trash_type='user',
        )
        after = timezone.now()

        someuser.refresh_from_db()
        assert not someuser.is_active
        assert before <= someuser.extra_details.date_removal_requested <= after

        # Ensure someuser is in trash, due once the Constance retention has passed
        account_trash = AccountTrash.objects.get(user=someuser)
        assert account_trash.periodic_task_id is None
        assert account_trash.scheduled_time == account_trash.date_created + timedelta(
            days=config.ACCOUNT_TRASH_RETENTION
        )

        # Ensure action is logged
        assert AuditLog.objects.filter(
            app_label='kobo_auth',
            model_name='user',
            object_id=someuser_id,
            user=someuser,
            action=AuditAction.IN_TRASH,
            log_type=AuditType.USER_MANAGEMENT,
        ).exists()

    def test_put_back(self):
        self.test_move_to_trash()
        someuser = get_user_model().objects.get(username='someuser')
        admin = get_user_model().objects.get(username='adminuser')
        assert not someuser.is_active
        put_back(
            request_author=admin,
            objects_list=[
                {
                    'pk': someuser.pk,
                    'username': someuser.username,
                }
            ],
            trash_type='user',
        )

        someuser.refresh_from_db()
        assert someuser.is_active

        # Ensure someuser is not in trash anymore
        assert not AccountTrash.objects.filter(user=someuser).exists()

        # Ensure action is logged
        assert AuditLog.objects.filter(
            app_label='kobo_auth',
            model_name='user',
            object_id=someuser.pk,
            user=admin,
            action=AuditAction.PUT_BACK,
            log_type=AuditType.USER_MANAGEMENT,
        ).exists()

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3375')
    def test_remove_user(self):
        """
        Test related objects to user are deleted and user is anonymized, i.e.:
        everything from their account is deleted except their username
        """
        someuser = get_user_model().objects.get(username='someuser')
        uid = someuser.extra_details.uid
        admin = get_user_model().objects.get(username='adminuser')
        someuser.extra_details.data['name'] = 'someuser'
        someuser.extra_details.save(update_fields=['data'])

        grace_period = 0
        assert someuser.assets.count() == 2
        assert not AccountTrash.objects.filter(user=someuser).exists()

        before = timezone.now() + timedelta(days=grace_period)
        move_to_trash(
            request_author=admin,
            objects_list=[
                {
                    'pk': someuser.pk,
                    'username': someuser.username,
                }
            ],
            grace_period=grace_period,
            trash_type='user',
            retain_placeholder=True,
        )
        account_trash = AccountTrash.objects.get(user=someuser)
        empty_account.apply([account_trash.pk])
        after = timezone.now() + timedelta(days=grace_period)

        someuser.refresh_from_db()
        assert not someuser.is_active
        assert someuser.assets.count() == 0
        assert someuser.email == ''
        assert someuser.extra_details.data.get('name') == ''

        assert not AccountTrash.objects.filter(user=someuser).exists()
        assert before <= someuser.extra_details.date_removed <= after
        assert someuser.extra_details.uid == uid

        # Ensure action is logged
        assert AuditLog.objects.filter(
            app_label='kobo_auth',
            model_name='user',
            object_id=someuser.pk,
            user=admin,
            action=AuditAction.REMOVE,
            log_type=AuditType.USER_MANAGEMENT,
        ).exists()

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    @data(
        # Format: (task status, within grace period, is stuck, expected restart count)

        # Trivial case: Task is pending and still within the grace period
        (TrashStatus.PENDING, False, False, 0),
        # Task is pending but the grace period has expired — it should be restarted
        (TrashStatus.PENDING, True, False, 1),
        # Task has started and is still running normally
        (TrashStatus.IN_PROGRESS, True, False, 0),
        # Task has started but is now stuck — it should be restarted
        (TrashStatus.IN_PROGRESS, True, True, 1),
        # Task failed but is not considered stuck — no restart needed
        (TrashStatus.FAILED, True, False, 0),
        # Task failed and is considered stuck — still no restart (handled differently)
        (TrashStatus.FAILED, True, True, 0),
    )
    @unpack
    def test_task_restarter(self, status, is_time_frozen, is_stuck, restart_count):
        """
        A freshly created task should not be restarted if it is in grace period.
        """
        someuser = get_user_model().objects.get(username='someuser')
        grace_period = config.ACCOUNT_TRASH_RETENTION
        admin = get_user_model().objects.get(username='adminuser')

        if is_time_frozen:
            frozen_time = '2023-12-10'
        else:
            frozen_time = str(timezone.now())

        with freeze_time(frozen_time):
            move_to_trash(
                request_author=admin,
                objects_list=[
                    {
                        'pk': someuser.pk,
                        'username': someuser.username,
                    }
                ],
                grace_period=grace_period,
                trash_type='user',
                retain_placeholder=True,
            )

        if status != TrashStatus.PENDING:
            # Only tasks that are not pending can be considered as stuck
            if is_stuck:
                # Fake the task was started but is now stuck (its last run is older than
                # the expected threshold).
                last_run = timezone.now() - timedelta(
                    seconds=settings.CELERY_LONG_RUNNING_TASK_TIME_LIMIT + 60 * 5 + 10
                )
            else:
                last_run = timezone.now()

            AccountTrash.objects.filter(user=someuser).update(
                status=status,
                date_modified=last_run,
            )

        with patch('kobo.apps.trash_bin.tasks.empty_account', return_value=True):
            with patch(
                'kobo.apps.trash_bin.tasks.empty_account.delay'
            ) as patched_spawned_task:
                task_restarter()

                assert patched_spawned_task.call_count == restart_count

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    def test_status_on_error_when_killed(self):
        someuser = get_user_model().objects.get(username='someuser')
        admin = get_user_model().objects.get(username='adminuser')
        assert someuser.assets.count() == 2
        move_to_trash(
            request_author=admin,
            objects_list=[
                {
                    'pk': someuser.pk,
                    'username': someuser.username,
                }
            ],
            grace_period=1,
            trash_type='user',
            retain_placeholder=False,
        )
        account_trash = AccountTrash.objects.get(user=someuser)
        assert account_trash.status == TrashStatus.PENDING
        trash_bin_task_failure(
            AccountTrash,
            args=[account_trash.pk],
            exception='Worker exited prematurely',
        )
        account_trash.refresh_from_db()
        # The failure is transient: the object is left in progress, so that
        # `task_restarter` picks it up
        assert account_trash.status == TrashStatus.IN_PROGRESS
        assert account_trash.metadata['retryable_failure_count'] == 1
        trash_bin_task_failure(
            AccountTrash, args=[account_trash.pk], exception='Random error'
        )
        account_trash.refresh_from_db()
        assert account_trash.status == TrashStatus.FAILED
        # A non-transient failure does not extend the automatic restart budget
        assert account_trash.metadata['retryable_failure_count'] == 1


@ddt
class ProjectTrashTestCase(TestCase, AssetSubmissionTestMixin):

    fixtures = ['test_data']

    def tearDown(self):
        # Postgres is rolled back between tests, MongoDB is not: leftover
        # documents make the next real deletion fail on unknown submission ids
        settings.MONGO_DB.instances.delete_many({})

    def test_move_to_trash(self):
        asset = Asset.objects.get(pk=1)
        asset.save()  # create a version
        asset.deploy(backend='mock', active=True)
        asset.deployment.mock_submissions(
            [
                {
                    'q1': 'foo',
                    'q2': 'bar',
                }
            ]
        )

        grace_period = 1
        assert not ProjectTrash.objects.filter(asset=asset).exists()
        assert not asset.pending_delete
        assert not asset.deployment.xform.pending_delete

        move_to_trash(
            request_author=asset.owner,
            objects_list=[
                {
                    'pk': asset.pk,
                    'asset_uid': asset.uid,
                    'asset_name': asset.name,
                }
            ],
            grace_period=grace_period,
            trash_type='asset',
        )

        asset.refresh_from_db()
        asset.deployment.xform.refresh_from_db()
        assert asset.pending_delete
        assert asset.deployment.xform.pending_delete

        # Ensure project is in trash, due once the Constance retention has passed
        project_trash = ProjectTrash.objects.get(asset=asset)
        assert project_trash.periodic_task_id is None
        assert project_trash.scheduled_time == project_trash.date_created + timedelta(
            days=config.PROJECT_TRASH_RETENTION
        )

        # Ensure action is logged
        assert AuditLog.objects.filter(
            app_label='kpi',
            model_name='asset',
            object_id=asset.pk,
            user=asset.owner,
            action=AuditAction.IN_TRASH,
            log_type=AuditType.ASSET_MANAGEMENT,
        ).exists()

        return project_trash

    def test_put_back(self):
        self.test_move_to_trash()
        asset = Asset.all_objects.get(pk=1)
        assert asset.pending_delete
        assert asset.deployment.xform.pending_delete
        put_back(
            request_author=asset.owner,
            objects_list=[
                {
                    'pk': asset.pk,
                    'asset_uid': asset.uid,
                    'asset_name': asset.name,
                }
            ],
            trash_type='asset',
        )

        asset.refresh_from_db()
        asset.deployment.xform.refresh_from_db()
        assert not asset.pending_delete
        assert not asset.deployment.xform.pending_delete

        # Ensure the project is not in trash anymore
        assert not ProjectTrash.objects.filter(asset=asset).exists()

        # Ensure action is logged
        assert AuditLog.objects.filter(
            app_label='kpi',
            model_name='asset',
            object_id=asset.pk,
            user=asset.owner,
            action=AuditAction.PUT_BACK,
            log_type=AuditType.ASSET_MANAGEMENT,
        ).exists()

    def test_delete_project(self):

        project_trash = self.test_move_to_trash()
        asset_uid = project_trash.asset.uid
        xform_queryset = XForm.all_objects.filter(kpi_asset_uid=asset_uid)
        xform_ids = list(xform_queryset.values_list('pk', flat=True))
        mongo_userform_id = project_trash.asset.deployment.mongo_userform_id

        assert Asset.all_objects.filter(uid=asset_uid).exists()
        assert xform_queryset.exists()
        assert Instance.objects.filter(xform_id__in=xform_ids)
        assert (
            settings.MONGO_DB.instances.count_documents(
                {'_userform_id': mongo_userform_id}
            )
            >= 0
        )
        self._purge(project_trash)
        assert not Asset.all_objects.filter(uid=asset_uid).exists()
        assert not xform_queryset.exists()
        assert not Instance.objects.filter(xform_id__in=xform_ids).exists()
        assert (
            settings.MONGO_DB.instances.count_documents(
                {'_userform_id': mongo_userform_id}
            )
            == 0
        )

    def test_owner_other_projects_accept_submissions_during_deletion(self):
        project_trash = self.test_move_to_trash()

        # The trashed project already refuses submissions
        with self.assertRaises(Http404):
            project_trash.asset.deployment.mock_submissions(
                [{'q1': 'foo', 'q2': 'bar'}]
            )

        other_asset = Asset.objects.create(
            owner=project_trash.asset.owner,
            asset_type='survey',
            content=project_trash.asset.content,
        )
        other_asset.deploy(backend='mock', active=True)
        captured = {}
        process_chunk = SubmissionPurger.process_chunk

        def submit_to_other_project(purger):
            try:
                other_asset.deployment.mock_submissions([{'q1': 'foo', 'q2': 'bar'}])
            except TemporarilyUnavailableError:
                captured['accepted'] = False
            else:
                captured['accepted'] = True
            return process_chunk(purger)

        with patch.object(
            SubmissionPurger,
            'process_chunk',
            autospec=True,
            side_effect=submit_to_other_project,
        ) as mock_delete:
            self._purge(project_trash)

        # The trashed project already refuses submissions, the owner's other
        # projects must keep accepting them
        assert mock_delete.called
        assert captured.get('accepted') is True

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    @data(
        # Format: (task status, within grace period, is stuck, expected restart count)
        # Trivial case: Task is pending and still within the grace period
        (TrashStatus.PENDING, False, False, 0),
        # Task is pending but the grace period has expired — it should be restarted
        (TrashStatus.PENDING, True, False, 1),
        # Task has started and is still running normally
        (TrashStatus.IN_PROGRESS, True, False, 0),
        # Task has started but is now stuck — it should be restarted
        (TrashStatus.IN_PROGRESS, True, True, 1),
        # Task failed but is not considered stuck — no restart needed
        (TrashStatus.FAILED, True, False, 0),
        # Task failed and is considered stuck — still no restart (handled differently)
        (TrashStatus.FAILED, True, True, 0),
    )
    @unpack
    def test_task_restarter(self, status, is_time_frozen, is_stuck, restart_count):
        """
        A freshly created task should not be restarted if it is in grace period.
        """
        someuser = get_user_model().objects.get(username='someuser')
        asset = someuser.assets.first()
        grace_period = config.PROJECT_TRASH_RETENTION

        if is_time_frozen:
            frozen_time = '2024-12-10'
        else:
            frozen_time = str(timezone.now())

        with freeze_time(frozen_time):
            move_to_trash(
                request_author=asset.owner,
                objects_list=[
                    {
                        'pk': asset.pk,
                        'asset_uid': asset.uid,
                        'asset_name': asset.name,
                    }
                ],
                grace_period=grace_period,
                trash_type='asset',
            )

        if status != TrashStatus.PENDING:
            # Only tasks that are not pending can be considered as stuck
            if is_stuck:
                # Fake the task was started but is now stuck (its last run is older than
                # the expected threshold).
                last_run = timezone.now() - timedelta(
                    seconds=settings.CELERY_LONG_RUNNING_TASK_TIME_LIMIT + 60 * 5 + 10
                )
            else:
                last_run = timezone.now()

            ProjectTrash.objects.filter(asset=asset).update(
                status=status,
                date_modified=last_run,
            )

        with patch('kobo.apps.trash_bin.tasks.empty_project', return_value=True):
            with patch(
                'kobo.apps.trash_bin.tasks.empty_project.delay'
            ) as patched_spawned_task:
                task_restarter()

                assert patched_spawned_task.call_count == restart_count

    def test_storage_updates_on_project_trash_and_restore(self):
        """
        Test that the user's storage leaves out a trashed project, and counts it
        again once restored. Counter on xform remains unchanged.
        """
        someuser = User.objects.get(username='someuser')
        asset, xform, instance, _, attachment = self._create_test_asset_and_submission(
            user=someuser
        )

        xform_storage_init = xform.attachment_storage_bytes
        user_storage_init = self._get_user_storage(someuser)
        self.assertGreater(xform_storage_init, 0)
        self.assertGreater(user_storage_init, 0)

        # Move the project to trash
        move_to_trash(
            request_author=asset.owner,
            objects_list=[
                {
                    'pk': asset.pk,
                    'asset_uid': asset.uid,
                    'asset_name': asset.name,
                }
            ],
            grace_period=1,
            trash_type='asset',
        )
        xform.refresh_from_db()
        self.assertEqual(xform.attachment_storage_bytes, xform_storage_init)
        self.assertEqual(self._get_user_storage(someuser), 0)

        # Restore the project
        put_back(
            request_author=asset.owner,
            objects_list=[
                {
                    'pk': asset.pk,
                    'asset_uid': asset.uid,
                    'asset_name': asset.name,
                }
            ],
            trash_type='asset',
        )
        xform.refresh_from_db()
        self.assertEqual(xform.attachment_storage_bytes, xform_storage_init)
        self.assertEqual(user_storage_init, self._get_user_storage(someuser))

    def test_storage_does_not_change_on_archive_unarchive(self):
        """
        Test that the storage of the XForm and the user remain unchanged when a
        project is archived or unarchived
        """
        someuser = User.objects.get(username='someuser')
        asset, xform, instance, _, attachment = self._create_test_asset_and_submission(
            user=someuser
        )

        xform_storage_init = xform.attachment_storage_bytes
        user_storage_init = self._get_user_storage(someuser)
        self.assertGreater(xform_storage_init, 0)
        self.assertGreater(user_storage_init, 0)

        # Simulate archiving the project by updating the status
        ProjectTrash.toggle_statuses(
            [asset.uid], active=False, toggle_delete=False
        )
        xform.refresh_from_db()
        self.assertEqual(xform_storage_init, xform.attachment_storage_bytes)
        self.assertEqual(user_storage_init, self._get_user_storage(someuser))

        # Simulate unarchiving the project by updating the status
        ProjectTrash.toggle_statuses(
            [asset.uid], active=True, toggle_delete=False
        )
        xform.refresh_from_db()
        self.assertEqual(xform_storage_init, xform.attachment_storage_bytes)
        self.assertEqual(user_storage_init, self._get_user_storage(someuser))

    def test_storage_does_not_go_negative_when_trashed_project_is_emptied(self):
        """
        Emptying a trashed project must not subtract its storage a second time.
        It used to: trashing subtracted it from the profile, and deleting its
        submissions subtracted it again.
        """
        someuser = User.objects.get(username='someuser')
        trashed_asset, trashed_xform, *_ = self._create_test_asset_and_submission(
            user=someuser
        )
        _, kept_xform, *_ = self._create_test_asset_and_submission(user=someuser)
        kept_storage = kept_xform.attachment_storage_bytes
        assert trashed_xform.attachment_storage_bytes > 0
        assert kept_storage > 0

        move_to_trash(
            request_author=someuser,
            objects_list=[
                {
                    'pk': trashed_asset.pk,
                    'asset_uid': trashed_asset.uid,
                    'asset_name': trashed_asset.name,
                }
            ],
            grace_period=1,
            trash_type='asset',
        )
        assert self._get_user_storage(someuser) == kept_storage

        self._purge(ProjectTrash.objects.get(asset=trashed_asset))

        assert not XForm.all_objects.filter(pk=trashed_xform.pk).exists()
        assert self._get_user_storage(someuser) == kept_storage

    def test_storage_is_right_when_interrupted_deletion_is_restored(self):
        """
        Submissions deleted from a trashed project are subtracted from its
        counter, even though `XForm.objects` leaves the project out. Otherwise,
        a deletion that stops halfway and is then restored would count files
        that are gone.
        """
        someuser = User.objects.get(username='someuser')
        asset, xform, instance, *_ = self._create_test_asset_and_submission(
            user=someuser
        )
        assert xform.attachment_storage_bytes > 0
        objects_list = [
            {'pk': asset.pk, 'asset_uid': asset.uid, 'asset_name': asset.name}
        ]

        move_to_trash(
            request_author=someuser,
            objects_list=objects_list,
            grace_period=1,
            trash_type='asset',
        )
        # The deletion removes the submissions, then stops before the project
        asset.deployment.delete_submissions(
            {'submission_ids': [instance.pk], 'query': ''}, someuser
        )
        put_back(request_author=someuser, objects_list=objects_list, trash_type='asset')

        xform.refresh_from_db()
        assert xform.attachment_storage_bytes == 0
        assert self._get_user_storage(someuser) == 0

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    def test_status_on_error_when_killed(self):
        someuser = get_user_model().objects.get(username='someuser')
        asset = someuser.assets.first()
        move_to_trash(
            request_author=asset.owner,
            objects_list=[
                {
                    'pk': asset.pk,
                    'asset_uid': asset.uid,
                    'asset_name': asset.name,
                }
            ],
            grace_period=1,
            trash_type='asset',
        )
        project_trash = ProjectTrash.objects.get(asset=asset)
        assert project_trash.status == TrashStatus.PENDING
        trash_bin_task_failure(
            ProjectTrash,
            args=[project_trash.pk],
            exception='Worker exited prematurely',
        )
        project_trash.refresh_from_db()
        # The failure is transient: the object is left in progress, so that
        # `task_restarter` picks it up
        assert project_trash.status == TrashStatus.IN_PROGRESS
        assert project_trash.metadata['retryable_failure_count'] == 1
        trash_bin_task_failure(
            ProjectTrash, args=[project_trash.pk], exception='Random error'
        )
        project_trash.refresh_from_db()
        assert project_trash.status == TrashStatus.FAILED
        # A non-transient failure does not extend the automatic restart budget
        assert project_trash.metadata['retryable_failure_count'] == 1

    @override_config(TRASH_BIN_PURGER_SLOTS=1)
    def _purge(self, project_trash: ProjectTrash):
        """
        Make `project_trash` due now, and run a purger until nothing is left to
        claim.
        """

        ProjectTrash.objects.filter(pk=project_trash.pk).update(empty_now=True)
        run_purger(slot_index=0)


@ddt
class AttachmentTrashTestCase(TestCase, AssetSubmissionTestMixin):
    def setUp(self):
        self.user = User.objects.create(username='user', password='password')
        self.asset, self.xform, self.instance, _, self.attachment = (
            self._create_test_asset_and_submission(user=self.user)
        )

    def test_move_to_trash(self):
        assert self.xform.attachment_storage_bytes > 0
        assert self._get_user_storage(self.user) > 0
        assert not self.attachment.delete_status
        assert not AttachmentTrash.objects.filter(
            attachment_id=self.attachment.id
        ).exists()

        self._move_attachment_to_trash(self.asset, self.attachment, self.user)

        assert self.xform.attachment_storage_bytes == 0
        assert self._get_user_storage(self.user) == 0
        assert self.attachment.delete_status == AttachmentDeleteStatus.PENDING_DELETE
        assert AttachmentTrash.objects.filter(
            attachment_id=self.attachment.id
        ).exists()

        assert ProjectHistoryLog.objects.filter(
            app_label='kpi',
            model_name='asset',
            object_id=self.asset.pk,
            user=self.user,
            action=AuditAction.IN_TRASH,
            log_type=AuditType.PROJECT_HISTORY,
        ).exists()

    def test_put_back(self):
        self._move_attachment_to_trash(self.asset, self.attachment, self.user)
        self._put_back_attachment_from_trash(self.attachment, self.user)

        assert not self.attachment.delete_status
        assert self.xform.attachment_storage_bytes > 0
        assert self._get_user_storage(self.user) > 0
        assert not AttachmentTrash.objects.filter(
            attachment_id=self.attachment.id
        ).exists()

        assert AuditLog.objects.filter(
            app_label='logger',
            model_name='attachment',
            object_id=self.attachment.pk,
            user=self.user,
            action=AuditAction.PUT_BACK,
            log_type=AuditType.ATTACHMENT_MANAGEMENT,
        ).exists()

    def test_failed_move_to_trash_leaves_attachment_and_storage_untouched(self):
        """
        The attachment is trashed on the KoboCAT database, which commits on its
        own, so it must only happen once every KPI write succeeded. Here, the
        KPI part fails: the attachment must not even be toggled.

        Tests share one database, so a rollback would undo the toggle anyway:
        checking that it is never called is what proves the order.
        """

        storage = self.xform.attachment_storage_bytes
        assert storage > 0

        with patch.object(
            AttachmentTrash, 'toggle_statuses', wraps=AttachmentTrash.toggle_statuses
        ) as toggle_statuses, patch.object(
            AttachmentTrash.objects, 'bulk_create', side_effect=IntegrityError
        ):
            with pytest.raises(TrashIntegrityError):
                self._move_attachment_to_trash(self.asset, self.attachment, self.user)

        toggle_statuses.assert_not_called()
        self._refresh_all()
        assert self.attachment.delete_status is None
        assert self.xform.attachment_storage_bytes == storage
        assert not AttachmentTrash.objects.filter(
            attachment_id=self.attachment.pk
        ).exists()

    def test_put_back_of_attachment_being_deleted_leaves_it_trashed(self):
        """
        `put_back()` refuses an attachment whose deletion has started. It must
        refuse before restoring it on the KoboCAT database: otherwise the
        attachment would be restored, with its storage added back, while its
        trash entry stays and still gets it deleted.
        """
        trash_obj = self._move_attachment_to_trash(
            self.asset, self.attachment, self.user
        )
        assert self.xform.attachment_storage_bytes == 0
        AttachmentTrash.objects.filter(pk=trash_obj.pk).update(
            status=TrashStatus.IN_PROGRESS
        )

        with patch.object(
            AttachmentTrash, 'toggle_statuses', wraps=AttachmentTrash.toggle_statuses
        ) as toggle_statuses:
            with pytest.raises(TrashTaskInProgressError):
                self._put_back_attachment_from_trash(self.attachment, self.user)

        toggle_statuses.assert_not_called()
        self._refresh_all()
        assert self.attachment.delete_status == AttachmentDeleteStatus.PENDING_DELETE
        assert self.xform.attachment_storage_bytes == 0
        assert AttachmentTrash.objects.filter(pk=trash_obj.pk).exists()

    @override_config(TRASH_BIN_PURGER_SLOTS=1)
    def test_trashing_attachment_deletes_file_but_preserves_db_object(self):
        """
        Test that a purger removes the file of a trashed attachment from
        storage but not the attachment object itself
        """
        media_file = self.attachment.media_file
        assert self.attachment.media_file.storage.exists(str(media_file))

        trash_obj = self._move_attachment_to_trash(
            self.asset, self.attachment, self.user
        )
        AttachmentTrash.objects.filter(pk=trash_obj.pk).update(empty_now=True)
        # The first chunk marks the record as started, the second one deletes
        # the attachment
        run_purger(slot_index=0)

        assert Attachment.all_objects.filter(pk=self.attachment.pk).exists()
        assert not self.attachment.media_file.storage.exists(str(media_file))
        assert not AttachmentTrash.objects.filter(
            attachment_id=self.attachment.pk
        ).exists()

        assert AuditLog.objects.filter(
            app_label='logger',
            model_name='attachment',
            object_id=self.attachment.pk,
            user=self.user,
            action=AuditAction.DELETE,
            log_type=AuditType.ATTACHMENT_MANAGEMENT,
            metadata={
                'attachment_uid': self.attachment.uid,
                'attachment_name': self.attachment.media_file_basename,
                'instance__root_uuid': self.attachment.instance.root_uuid,
            },
        ).exists()

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    @data(
        # Format: (task status, is time frozen, is stuck, expected restart count)
        # `is_time_frozen=True` simulates a past time (grace period expired)
        # `is_time_frozen=False` uses current time (still within grace period)

        # Trivial case: Task is pending and still within the grace period
        (TrashStatus.PENDING, False, False, 0),
        # Task is pending but the grace period has expired — it should be restarted
        (TrashStatus.PENDING, True, False, 1),
        # Task has started and is still running normally
        (TrashStatus.IN_PROGRESS, True, False, 0),
        # Task has started but is now stuck — it should be restarted
        (TrashStatus.IN_PROGRESS, True, True, 1),
        # Task failed but is not considered stuck — no restart needed
        (TrashStatus.FAILED, True, False, 0),
        # Task failed and is considered stuck — still no restart (handled differently)
        (TrashStatus.FAILED, True, True, 0),
    )
    @unpack
    def test_task_restarter(self, status, is_time_frozen, is_stuck, restart_count):
        """
        A freshly created task should not be restarted if it is in grace period.
        """
        if is_time_frozen:
            # Freeze time to simulate that the grace period has passed.
            # This allows us to test behavior after grace period expiration.
            frozen_time = '2024-12-10'
        else:
            # Use the current time, meaning the task is still within its grace period.
            frozen_time = str(timezone.now())

        with freeze_time(frozen_time):
            self._move_attachment_to_trash(
                self.asset, self.attachment, self.user
            )

        if status != TrashStatus.PENDING:
            # Only tasks that are not pending can be considered as stuck
            if is_stuck:
                # Simulate a stuck task by setting its last run time far beyond
                # the allowed execution window: Add a buffer of 5 mins + 10 secs
                # to the CELERY time limit to ensure it's well overdue.
                last_run = timezone.now() - timedelta(
                    seconds=settings.CELERY_LONG_RUNNING_TASK_TIME_LIMIT + 60 * 5 + 10
                )
            else:
                last_run = timezone.now()

            AttachmentTrash.objects.filter(attachment_id=self.attachment.id).update(
                status=status,
                date_modified=last_run,
            )

        with patch('kobo.apps.trash_bin.tasks.empty_attachment', return_value=True):
            with patch(
                'kobo.apps.trash_bin.tasks.empty_attachment.delay'
            ) as patched_spawned_task:
                task_restarter()

                assert patched_spawned_task.call_count == restart_count

    def test_deleting_submission_deletes_attachment_trash(self):
        """
        Test that if a submission is deleted, the attachment trash entry is
        deleted too
        """
        # Move the attachment to trash
        self._move_attachment_to_trash(self.asset, self.attachment, self.user)

        # Delete the submission
        self.instance.delete()

        # Verify that the attachment trash entry is deleted
        assert not AttachmentTrash.objects.filter(
            attachment_id=self.attachment.id
        ).exists()

    def test_management_command_cleans_up_orphaned_attachment_trash(self):
        """
        Test that the management command `cleanup_orphan_attachment_trash`
        cleans up orphaned (whose Attachment object is already deleted)
        AttachmentTrash entries.
        """
        # Move the attachment to trash
        trash_obj = self._move_attachment_to_trash(
            self.asset, self.attachment, self.user
        )

        # Temporarily disconnect the pre_delete signal handler so it does not run
        pre_delete.disconnect(receiver=pre_delete_attachment, sender=Attachment)
        try:
            # Delete the attachment
            self.attachment.delete()

            # Verify that the Attachment object is deleted but the AttachmentTrash
            # entry still exists
            self.assertFalse(Attachment.all_objects.filter(pk=self.attachment.pk).exists())
            self.assertTrue(AttachmentTrash.objects.filter(pk=trash_obj.pk).exists())

            call_command('cleanup_orphan_attachment_trash')
        finally:
            pre_delete.connect(pre_delete_attachment, sender=Attachment)

        # Verify that the orphaned AttachmentTrash entry is deleted
        self.assertFalse(
            AttachmentTrash.objects.filter(attachment_id=self.attachment.id).exists()
        )

    def test_deleting_attachment_directly_without_attachment_trash_does_not_fail(self):
        """
        Ensure that deleting an Attachment that was never moved to trash does
        not raise any exception and cleans up properly.
        """
        # Ensure no trash exists
        self.assertFalse(
            AttachmentTrash.objects.filter(attachment_id=self.attachment.pk).exists()
        )

        self.attachment.delete()

        # Attachment must be gone
        self.assertFalse(Attachment.all_objects.filter(pk=self.attachment.pk).exists())

    def _move_attachment_to_trash(self, asset, attachment, user):
        move_to_trash(
            request_author=user,
            objects_list=[{
                'pk': attachment.pk,
                'asset_id': asset.pk,
                'asset_uid': asset.uid,
                'attachment_uid': attachment.uid,
                'attachment_basename': attachment.media_file_basename,
            }],
            grace_period=config.ATTACHMENT_TRASH_RETENTION,
            trash_type='attachment',
            retain_placeholder=False,
        )
        self._refresh_all()
        return AttachmentTrash.objects.get(attachment_id=attachment.pk)

    def _put_back_attachment_from_trash(self, attachment, user):
        put_back(
            request_author=user,
            objects_list=[{
                'pk': attachment.pk,
                'attachment_uid': attachment.uid,
                'attachment_basename': attachment.media_file_basename,
            }],
            trash_type='attachment',
        )
        self._refresh_all()

    def _refresh_all(self):
        """
        Refresh all test objects from the database to get updated values
        """
        self.asset.refresh_from_db()
        self.xform.refresh_from_db()
        self.attachment.refresh_from_db()


@ddt
class TaskRestarterTestCase(TestCase):
    """
    Test the automatic restart of trash bin tasks which failed on a transient
    (infrastructure) error and only those
    """

    fixtures = ['test_data']

    def setUp(self):
        self.someuser = get_user_model().objects.get(username='someuser')
        self.admin = get_user_model().objects.get(username='adminuser')

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    @data(
        # Format: (error message, is it transient?)
        ('Worker exited prematurely: signal 9 (SIGKILL)', True),
        (
            'No replica set members match selector, Timeout: 20.0s, '
            'connectTimeoutMS: 20000.0ms',
            True,
        ),
        ('deadlock detected DETAIL: Process 1234 waits for ShareLock', True),
        ('TimeLimitExceeded(4260.0,)', True),
        ('SoftTimeLimitExceeded()', True),
        ('Asset matching query does not exist.', False),
    )
    @unpack
    def test_only_transient_failures_stay_in_progress(self, error, retryable):
        """
        A task which failed on a transient error is left in progress, so that
        `task_restarter` grabs it like any other task whose worker died. Any
        other failure is flagged as failed and left for a human
        """
        account_trash = self._move_account_to_trash()
        self._fail(account_trash, error)

        expected_status = TrashStatus.IN_PROGRESS if retryable else TrashStatus.FAILED
        assert account_trash.status == expected_status
        assert account_trash.metadata['failure_error'] == error
        assert self._run_restarter() == (1 if retryable else 0)

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    def test_no_restart_before_the_task_looks_stuck(self):
        """
        A task which has just failed may still be retried by Celery itself, so
        it is only restarted once it has gone quiet longer than the hard time
        limit
        """
        account_trash = self._move_account_to_trash()
        # Do not backdate `date_modified`: the task has just failed
        trash_bin_task_failure(
            AccountTrash, args=[account_trash.pk], exception='deadlock detected'
        )
        assert self._run_restarter() == 0

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    def test_restart_is_not_delayed_by_the_retention(self):
        """
        A deletion which has already started has passed its scheduled time,
        so its restart must not wait for the retention again
        """
        account_trash = self._move_account_to_trash(freeze=False)
        assert account_trash.scheduled_time > timezone.now()

        self._fail(account_trash, 'deadlock detected')
        assert account_trash.status == TrashStatus.IN_PROGRESS
        assert self._run_restarter() == 1

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    def test_no_restart_when_pending_object_is_not_due_yet(self):
        """
        An object which never started must still wait for its scheduled time
        """
        account_trash = self._move_account_to_trash(freeze=False)
        self._make_stuck(account_trash, TrashStatus.PENDING)
        assert account_trash.scheduled_time > timezone.now()

        assert self._run_restarter() == 0

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    def test_no_double_restart_while_one_is_queued(self):
        """
        Nothing updates the object until its restart actually starts, so
        `task_restarter` must not enqueue it again on its next run - both tasks
        force the deletion and would run the destructive workflow at once
        """
        account_trash = self._move_account_to_trash()
        self._fail(account_trash, 'deadlock detected')

        assert self._run_restarter() == 1
        # The restart is still sitting in the queue, i.e.: nothing else has
        # touched the object since it was dispatched
        assert self._run_restarter() == 0

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    def test_restart_is_dispatched_again_when_it_fails_anew(self):
        """
        Claiming an object must not strand it: once its restart has run and
        failed again, it becomes eligible for another one
        """
        account_trash = self._move_account_to_trash()
        self._fail(account_trash, 'deadlock detected')
        assert self._run_restarter() == 1
        assert self._run_restarter() == 0

        self._fail(account_trash, 'deadlock detected')
        assert account_trash.metadata['retryable_failure_count'] == 2
        assert self._run_restarter() == 1

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    @override_settings(TRASH_BIN_MAX_AUTO_RESTARTS=2)
    def test_object_is_flagged_failed_when_budget_is_exhausted(self):
        """
        An object which cannot be deleted must stop restarting itself and be
        left for a human
        """
        account_trash = self._move_account_to_trash()

        for expected_restart_count in (1, 1, 0):
            self._fail(account_trash, 'deadlock detected')
            assert self._run_restarter() == expected_restart_count

        assert account_trash.status == TrashStatus.FAILED
        assert account_trash.metadata['retryable_failure_count'] == 3

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3377')
    @override_settings(TRASH_BIN_MAX_AUTO_RESTARTS=1)
    def test_manual_run_resets_restart_budget(self):
        """
        Automatic restarts consume the budget. A run requested by a superuser or
        by Celery beat is a deliberate decision, so it starts over
        """
        account_trash = self._move_account_to_trash()
        self._fail(account_trash, 'deadlock detected')
        assert account_trash.metadata['retryable_failure_count'] == 1

        # `task_restarter` forces the deletion: the counter must survive
        process_deletion(
            AccountTrash,
            account_trash.pk,
            deletion_callback=lambda trash_object: None,
            force=True,
        )
        account_trash.refresh_from_db()
        assert account_trash.metadata['retryable_failure_count'] == 1

        # Failing once more exhausts the budget and leaves it for a human
        self._fail(account_trash, 'deadlock detected')
        assert account_trash.status == TrashStatus.FAILED
        assert account_trash.metadata['retryable_failure_count'] == 2
        assert self._run_restarter() == 0

        # A superuser empties it from the admin interface: brand new budget
        process_deletion(
            AccountTrash,
            account_trash.pk,
            deletion_callback=lambda trash_object: None,
        )
        account_trash.refresh_from_db()
        assert 'retryable_failure_count' not in account_trash.metadata

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3377')
    def test_admin_does_not_start_a_deletion_being_retried(self):
        """
        An object waiting for an automatic restart is flagged as in progress, so
        emptying it from the admin interface is a no-op until it gives up. This
        is what stops a superuser starting a second, concurrent deletion
        """
        account_trash = self._move_account_to_trash()
        self._fail(account_trash, 'deadlock detected')
        assert account_trash.status == TrashStatus.IN_PROGRESS

        _, success = process_deletion(
            AccountTrash,
            account_trash.pk,
            deletion_callback=lambda trash_object: None,
        )
        assert not success

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    @override_config(AUTO_EMPTY_TRASH_BIN=False)
    def test_no_restart_when_trash_must_be_emptied_manually(self):
        """
        Objects waiting for a superuser to empty them manually must never be
        started automatically
        """
        account_trash = self._move_account_to_trash(freeze=False)
        assert account_trash.scheduled_time is None
        self._make_stuck(account_trash, TrashStatus.PENDING)

        assert self._run_restarter() == 0

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    @override_config(AUTO_EMPTY_TRASH_BIN=False, ACCOUNT_TRASH_RETENTION=0)
    def test_no_restart_when_retention_has_passed_and_auto_empty_is_off(self):
        """
        An object whose retention has passed must never be started
        automatically while `AUTO_EMPTY_TRASH_BIN` is off
        """
        account_trash = self._move_account_to_trash(freeze=False)
        self._make_stuck(account_trash, TrashStatus.PENDING)

        assert self._run_restarter() == 0

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3372')
    @override_config(AUTO_EMPTY_TRASH_BIN=False)
    def test_restart_when_manually_emptied_trash_is_stuck(self):
        """
        Once a superuser has started the deletion, it is a stuck task like any
        other and must be restarted, even when `AUTO_EMPTY_TRASH_BIN` is off
        """
        account_trash = self._move_account_to_trash(freeze=False)
        self._make_stuck(account_trash, TrashStatus.IN_PROGRESS)

        assert self._run_restarter() == 1

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    @override_config(AUTO_EMPTY_TRASH_BIN=False)
    def test_restart_when_manually_emptied_trash_failed(self):
        """
        A superuser started the deletion and it failed on a transient error:
        `AUTO_EMPTY_TRASH_BIN` off must not prevent it from being restarted
        """
        account_trash = self._move_account_to_trash(freeze=False)
        self._fail(account_trash, 'deadlock detected')

        assert self._run_restarter() == 1

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    def test_failure_error_is_never_empty(self):
        """
        Argless exceptions stringify to '', which stranded FAILED objects with
        no error and matched no transient pattern. `failure_error` must always
        record something
        """
        account_trash = self._move_account_to_trash()

        trash_bin_task_failure(
            AccountTrash,
            args=[account_trash.pk],
            exception=TrashTaskInProgressError(),
        )
        account_trash.refresh_from_db()
        assert account_trash.status == TrashStatus.FAILED
        assert account_trash.metadata['failure_error'] == 'TrashTaskInProgressError()'

        trash_bin_task_failure(
            AccountTrash,
            args=[account_trash.pk],
            exception=MissingXFormException(),
        )
        account_trash.refresh_from_db()
        assert account_trash.metadata['failure_error']
        assert account_trash.metadata['failure_error'] == str(MissingXFormException())

    @pytest.mark.skip(reason='The old deletion tasks do nothing, see DEV-3376')
    def test_retry_error_is_never_empty(self):
        """
        The retry path suffers the same argless-exception bug and must also
        record a real error
        """
        account_trash = self._move_account_to_trash()

        trash_bin_task_retry(
            AccountTrash,
            request={'args': [account_trash.pk]},
            reason=TrashTaskInProgressError(),
        )
        account_trash.refresh_from_db()
        assert account_trash.status == TrashStatus.RETRY
        assert account_trash.metadata['failure_error'] == 'TrashTaskInProgressError()'

    def _fail(self, account_trash, error):
        """
        Simulate a failed task which has since gone quiet long enough to be
        considered stuck
        """
        trash_bin_task_failure(AccountTrash, args=[account_trash.pk], exception=error)
        AccountTrash.objects.filter(pk=account_trash.pk).update(
            date_modified=self._stale_timestamp()
        )
        account_trash.refresh_from_db()

    def _stale_timestamp(self):
        return timezone.now() - timedelta(
            seconds=settings.CELERY_LONG_RUNNING_TASK_TIME_LIMIT + 60 * 5 + 10
        )

    def _make_stuck(self, account_trash, status):
        AccountTrash.objects.filter(pk=account_trash.pk).update(
            status=status, date_modified=self._stale_timestamp()
        )
        account_trash.refresh_from_db()

    def _move_account_to_trash(self, grace_period=None, freeze=True):
        if grace_period is None:
            grace_period = config.ACCOUNT_TRASH_RETENTION

        def _move():
            move_to_trash(
                request_author=self.admin,
                objects_list=[
                    {'pk': self.someuser.pk, 'username': self.someuser.username}
                ],
                grace_period=grace_period,
                trash_type='user',
                retain_placeholder=True,
            )

        if freeze:
            # Simulate an expired grace period
            with freeze_time('2023-12-10'):
                _move()
        else:
            _move()

        return AccountTrash.objects.get(user=self.someuser)

    def _run_restarter(self):
        with patch('kobo.apps.trash_bin.tasks.empty_account.delay') as patched_task:
            task_restarter()

        return patched_task.call_count

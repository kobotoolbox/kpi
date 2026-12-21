from contextlib import contextmanager
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from kobo.apps.openrosa.apps.logger.models import XForm
from kpi.deployment_backends.openrosa_backend import OpenRosaDeploymentBackend
from kpi.exceptions import InvalidXFormException, MissingXFormException
from kpi.models import Asset
from kpi.tests.utils.transaction import immediate_on_commit
from ..exceptions import TransferAlreadyProcessedException
from ..models import (
    Invite,
    InviteStatusChoices,
    Transfer,
    TransferStatus,
    TransferStatusChoices,
    TransferStatusTypeChoices,
)
from ..models.transfer import TransferStatusError


class ProjectOwnershipTransferStatusTestCase(TestCase):

    fixtures = ['test_data']

    def setUp(self):

        User = get_user_model()  # noqa
        someuser = User.objects.get(username='someuser')
        anotheruser = User.objects.get(username='anotheruser')
        asset = Asset.objects.get(pk=1)
        self.invite = Invite.objects.create(sender=someuser, recipient=anotheruser)
        self.transfer = Transfer.objects.create(invite=self.invite, asset=asset)

        assert self.invite.status == InviteStatusChoices.PENDING
        assert self.transfer.status == TransferStatusChoices.PENDING
        for transfer_sub_status in self.transfer.statuses.all():
            assert (
                transfer_sub_status.status
                == TransferStatusChoices.PENDING
            )

    def test_calculated_in_progress_invite_status(self):

        self.transfer.status = TransferStatusChoices.IN_PROGRESS
        self.invite.refresh_from_db()
        assert self.invite.status == InviteStatusChoices.IN_PROGRESS

    def test_calculated_in_success_invite_status(self):

        self.transfer.status = TransferStatusChoices.SUCCESS
        self.invite.refresh_from_db()
        assert self.invite.status == InviteStatusChoices.COMPLETE

    def test_calculated_failed_invite_status(self):

        self.transfer.status = TransferStatusChoices.FAILED
        self.invite.refresh_from_db()
        assert self.invite.status == InviteStatusChoices.FAILED

    def test_calculated_success_transfer_status(self):

        # Simulate transfer beginning
        self.transfer.status = TransferStatusChoices.IN_PROGRESS

        # Mark media files task as success
        media_files_async_task = self.transfer.statuses.get(
            status_type=TransferStatusTypeChoices.MEDIA_FILES
        )
        media_files_async_task.status = TransferStatusChoices.SUCCESS
        media_files_async_task.save(update_fields=['status'])
        media_files_async_task.update_transfer_status()

        # Transfer is still in progress
        self.transfer.refresh_from_db()
        assert self.transfer.status == TransferStatusChoices.IN_PROGRESS

        # Mark all async tasks as success
        for transfer_sub_status in self.transfer.statuses.exclude(
            status_type=TransferStatusTypeChoices.GLOBAL
        ):
            transfer_sub_status.status = TransferStatusChoices.SUCCESS
            transfer_sub_status.save(update_fields=['status'])
            transfer_sub_status.update_transfer_status()

        # Transfer should be marked as success too now…
        self.transfer.refresh_from_db()
        assert self.transfer.status == TransferStatusChoices.SUCCESS

        # … and invite should be marked as completed.
        self.invite.refresh_from_db()
        assert self.invite.status == InviteStatusChoices.COMPLETE

    def test_calculated_failed_transfer_status(self):

        # Simulate transfer beginning
        self.transfer.status = TransferStatusChoices.IN_PROGRESS

        # Update status of media files task
        media_files_async_task = self.transfer.statuses.get(
            status_type=TransferStatusTypeChoices.MEDIA_FILES
        )
        media_files_async_task.status = TransferStatusChoices.FAILED
        media_files_async_task.save(update_fields=['status'])
        media_files_async_task.update_transfer_status()

        # Transfer should be marked as failed right away
        self.transfer.refresh_from_db()
        assert self.transfer.status == TransferStatusChoices.FAILED

        # Same as the invite
        self.invite.refresh_from_db()
        assert self.invite.status == InviteStatusChoices.FAILED

    def test_draft_project_transfer(self):
        # When a project is a draft, there are no celery tasks called to move
        # submissions (and related attachments).
        with immediate_on_commit():
            self.transfer.transfer_project()

        assert self.transfer.status == TransferStatusChoices.SUCCESS

        # However, the status of each async task should still be updated to
        # 'success'.
        for transfer_status in self.transfer.statuses.all():
            assert transfer_status.status == TransferStatusChoices.SUCCESS

    def test_update_status_of_previously_succeeded_transfer_is_noop(self):
        # `success` is terminal: a later update must not downgrade the row or
        # write an error.
        submissions_status = self.transfer.statuses.get(
            status_type=TransferStatusTypeChoices.SUBMISSIONS
        )
        TransferStatus.update_status(
            transfer_id=self.transfer.id,
            status_type=TransferStatusTypeChoices.SUBMISSIONS,
            status=TransferStatusChoices.SUCCESS,
        )
        TransferStatus.update_status(
            transfer_id=self.transfer.id,
            status_type=TransferStatusTypeChoices.SUBMISSIONS,
            status=TransferStatusChoices.FAILED,
            error='late failure signal',
        )
        submissions_status.refresh_from_db()
        assert submissions_status.status == TransferStatusChoices.SUCCESS
        assert submissions_status.errors.count() == 0

    def test_terminal_success_does_not_flip_completed_invite(self):
        # Bring every sub-task to success so the invite is complete.
        self.transfer.status = TransferStatusChoices.IN_PROGRESS
        for status_type, _ in TransferStatusTypeChoices.choices:
            if status_type == TransferStatusTypeChoices.GLOBAL:
                continue
            TransferStatus.update_status(
                self.transfer.id, TransferStatusChoices.SUCCESS, status_type
            )
        self.invite.refresh_from_db()
        assert self.invite.status == InviteStatusChoices.COMPLETE

        # A late FAILED signal on an already-successful sub-task is ignored.
        TransferStatus.update_status(
            self.transfer.id,
            TransferStatusChoices.FAILED,
            TransferStatusTypeChoices.ATTACHMENTS,
            error='late failure signal',
        )
        self.transfer.refresh_from_db()
        self.invite.refresh_from_db()
        assert self.transfer.status == TransferStatusChoices.SUCCESS
        assert self.invite.status == InviteStatusChoices.COMPLETE

    def test_transfer_does_not_produce_new_version(self):
        asset = self.transfer.asset
        # save to create an initial version
        asset.save()
        initial_version_count = asset.asset_versions.count()
        with immediate_on_commit():
            self.transfer.transfer_project()
        asset.refresh_from_db()
        assert asset.asset_versions.count() == initial_version_count

    def test_transfer_project_marks_in_progress_atomically_with_reassignment(self):
        depth = 0
        top_level_atomics = 0
        original_atomic = transaction.atomic

        @contextmanager
        def counting_atomic(*args, **kwargs):
            nonlocal depth, top_level_atomics
            if depth == 0:
                top_level_atomics += 1
            depth += 1
            try:
                with original_atomic(*args, **kwargs):
                    yield
            finally:
                depth -= 1

        with (
            patch(
                'kobo.apps.project_ownership.models.transfer.transaction.atomic',
                side_effect=counting_atomic,
            ),
            patch.object(Transfer, '_start_async_jobs'),
        ):
            self.transfer.transfer_project()

        self.transfer.asset.refresh_from_db()
        assert top_level_atomics == 1
        assert self.transfer.status == TransferStatusChoices.IN_PROGRESS
        assert self.transfer.asset.owner == self.invite.recipient

    def test_transfer_project_already_processed_preserves_status(self):
        self.transfer.status = TransferStatusChoices.IN_PROGRESS

        with (
            patch.object(Transfer, '_start_async_jobs') as patched_async_jobs,
            pytest.raises(TransferAlreadyProcessedException),
        ):
            self.transfer.transfer_project()

        global_status = self.transfer.statuses.get(
            status_type=TransferStatusTypeChoices.GLOBAL
        )
        assert global_status.status == TransferStatusChoices.IN_PROGRESS
        assert global_status.errors.count() == 0
        patched_async_jobs.assert_not_called()

    def test_transfer_project_rolls_back_owner_on_error(self):
        with (
            patch.object(
                Transfer,
                '_update_project_exclusion_flag',
                side_effect=RuntimeError('boom'),
            ),
            patch.object(Transfer, '_start_async_jobs') as patched_async_jobs,
            pytest.raises(RuntimeError, match='boom'),
        ):
            self.transfer.transfer_project()

        self.transfer.asset.refresh_from_db()
        assert self.transfer.asset.owner == self.invite.sender
        assert self.transfer.status == TransferStatusChoices.FAILED
        patched_async_jobs.assert_not_called()

    def test_transfer_project_missing_xform_records_single_error(self):
        mock_deployment = MagicMock()
        type(mock_deployment).xform = PropertyMock(side_effect=MissingXFormException)
        mock_deployment.xform_id_string = 'missing_xform'

        with (
            patch.object(
                Asset, 'has_deployment', new_callable=PropertyMock, return_value=True
            ),
            patch.object(
                Asset,
                'deployment',
                new_callable=PropertyMock,
                return_value=mock_deployment,
            ),
            patch.object(Transfer, '_start_async_jobs') as patched_async_jobs,
        ):
            self.transfer.transfer_project()

        self.transfer.asset.refresh_from_db()
        global_status = self.transfer.statuses.get(
            status_type=TransferStatusTypeChoices.GLOBAL
        )
        assert self.transfer.asset.owner == self.invite.sender
        assert global_status.status == TransferStatusChoices.FAILED
        errors = list(global_status.errors.all())
        assert len(errors) == 1
        assert 'missing_xform' in errors[0].error
        patched_async_jobs.assert_not_called()

    def test_transfer_project_keeps_in_progress_when_async_dispatch_fails(self):
        with (
            immediate_on_commit(),
            patch.object(
                Transfer,
                '_start_async_jobs',
                side_effect=RuntimeError('broker down'),
            ),
            pytest.raises(RuntimeError, match='broker down'),
        ):
            self.transfer.transfer_project()

        self.transfer.asset.refresh_from_db()
        global_status = self.transfer.statuses.get(
            status_type=TransferStatusTypeChoices.GLOBAL
        )
        assert self.transfer.asset.owner == self.invite.recipient
        assert global_status.status == TransferStatusChoices.IN_PROGRESS
        assert global_status.errors.count() == 0


class ProjectOwnershipSeparateDbCommitBoundaryTestCase(TransactionTestCase):
    """
    Exercise the two-database commit boundary between KoboCAT (`kobocat`) and
    KPI (`default`) when `kc_transaction_atomic()` commits and the outer KPI
    transaction rolls back before committing.
    """

    databases = '__all__'
    fixtures = ['test_data']

    @classmethod
    def setUpClass(cls):
        # Register `kobocat` as a mirror of `default` before `super().setUpClass()`
        # so Django allows queries on the separate `kobocat` connection while
        # still loading/flushing fixtures only once on `default`.
        kobocat_conf = dict(connections.databases['default'])
        kobocat_conf['TEST'] = {
            **kobocat_conf.get('TEST', {}),
            'MIRROR': 'default',
        }
        connections.databases['kobocat'] = kobocat_conf
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        try:
            if 'kobocat' in connections:
                connections['kobocat'].close()
            super().tearDownClass()
        finally:
            if 'kobocat' in connections:
                connections['kobocat'].close()
                del connections['kobocat']
            connections.databases.pop('kobocat', None)

    def setUp(self):
        User = get_user_model()  # noqa
        self.someuser = User.objects.get(username='someuser')
        self.anotheruser = User.objects.get(username='anotheruser')
        self.asset = Asset.objects.create(
            content={
                'survey': [
                    {
                        'type': 'text',
                        'label': 'q1',
                        'required': 'false',
                        '$kuid': 'abcd',
                    },
                ]
            },
            owner=self.someuser,
            asset_type='survey',
        )
        self.asset.deploy(backend='mock', active=True)
        self.xform_pk = self.asset.deployment.xform.pk
        self.invite = Invite.objects.create(
            sender=self.someuser,
            recipient=self.anotheruser,
            status=InviteStatusChoices.ACCEPTED,
        )
        self.transfer = Transfer.objects.create(invite=self.invite, asset=self.asset)

    def tearDown(self):
        if 'kobocat' in connections:
            connections['kobocat'].close()
        super().tearDown()

    @contextmanager
    def _separate_kobocat_connection(self):
        with (
            override_settings(
                OPENROSA_DB_ALIAS='kobocat',
                DATABASE_ROUTERS=['kpi.db_routers.DefaultDatabaseRouter'],
            ),
            patch(
                'kobo.apps.project_ownership.models.transfer.' 'kc_transaction_atomic',
                side_effect=lambda *a, **kw: transaction.atomic(using='kobocat'),
            ),
        ):
            yield

    def test_recovers_after_kobocat_commit_and_kpi_rollback(self):
        with (
            self._separate_kobocat_connection(),
            patch.object(OpenRosaDeploymentBackend, 'transfer_enketo_links'),
            patch.object(Transfer, '_start_async_jobs') as patched_async_jobs,
        ):
            # Fail after `kc_transaction_atomic()` commits on `kobocat` and
            # before the outer KPI transaction commits on `default`.
            with (
                patch.object(
                    Transfer,
                    '_update_project_exclusion_flag',
                    side_effect=RuntimeError('worker died before KPI commit'),
                ),
                pytest.raises(RuntimeError, match='worker died before KPI commit'),
            ):
                self.transfer.transfer_project()

            # KoboCAT committed the new owner; KPI rolled back `asset.owner`.
            fresh_asset = Asset.objects.get(pk=self.asset.pk)
            assert fresh_asset.owner == self.someuser
            assert (
                XForm.all_objects.get(pk=self.xform_pk).user_id == self.anotheruser.pk
            )
            with pytest.raises(InvalidXFormException):
                _ = fresh_asset.deployment.xform

            # Simulate a hard worker kill (`SIGKILL`) where `GLOBAL` rolled
            # back to `PENDING` without running `except`/`finally`.
            TransferStatus.objects.filter(
                transfer=self.transfer,
                status_type=TransferStatusTypeChoices.GLOBAL,
            ).update(status=TransferStatusChoices.PENDING)
            TransferStatusError.objects.filter(
                transfer_status__transfer=self.transfer
            ).delete()

            # Retry from a fresh Transfer instance (uncached deployment/xform).
            retried_transfer = Transfer.objects.get(pk=self.transfer.pk)
            retried_transfer.transfer_project()

            reloaded_asset = Asset.objects.get(pk=self.asset.pk)
            assert retried_transfer.status == TransferStatusChoices.IN_PROGRESS
            assert reloaded_asset.owner == self.anotheruser
            assert (
                XForm.all_objects.get(pk=self.xform_pk).user_id == self.anotheruser.pk
            )
            assert reloaded_asset.deployment.xform.pk == self.xform_pk
            assert (
                retried_transfer.statuses.get(
                    status_type=TransferStatusTypeChoices.GLOBAL
                ).errors.count()
                == 0
            )
            patched_async_jobs.assert_called_once_with(True)

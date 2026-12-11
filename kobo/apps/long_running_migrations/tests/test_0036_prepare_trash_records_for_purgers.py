import importlib

from django.contrib.auth import get_user_model
from django.test import TestCase

from kobo.apps.trash_bin.models.account import AccountTrash
from kobo.apps.trash_bin.models.base import TrashStatus
from kobo.apps.trash_bin.models.project import ProjectTrash
from kobo.apps.trash_bin.utils import move_to_trash

job_0036 = importlib.import_module(
    'kobo.apps.long_running_migrations.jobs.0036_prepare_trash_records_for_purgers'
)


class PrepareTrashRecordsForPurgersTestCase(TestCase):
    """
    The job must mark unfinished deletions as `started` and copy the error of
    failed records into `last_error`, without touching anything else
    """

    fixtures = ['test_data']

    def setUp(self):
        self.admin = get_user_model().objects.get(username='adminuser')
        self.someuser = get_user_model().objects.get(username='someuser')
        self.anotheruser = get_user_model().objects.get(username='anotheruser')

    def test_run_marks_unfinished_deletions_as_started(self):
        in_progress = self._move_account_to_trash(self.someuser)
        AccountTrash.objects.filter(pk=in_progress.pk).update(
            status=TrashStatus.IN_PROGRESS
        )
        first_asset, second_asset = self.someuser.assets.order_by('pk')[:2]
        retry = self._move_asset_to_trash(first_asset)
        ProjectTrash.objects.filter(pk=retry.pk).update(status=TrashStatus.RETRY)
        pending = self._move_asset_to_trash(second_asset)

        job_0036.run()

        for trash in (in_progress, retry, pending):
            trash.refresh_from_db()
        assert in_progress.status == TrashStatus.STARTED
        assert retry.status == TrashStatus.STARTED
        assert pending.status == TrashStatus.PENDING

    def test_run_copies_the_error_of_failed_records(self):
        failed = self._move_account_to_trash(self.someuser)
        AccountTrash.objects.filter(pk=failed.pk).update(
            status=TrashStatus.FAILED,
            metadata={'failure_error': 'deadlock detected'},
        )
        already_copied = self._move_account_to_trash(self.anotheruser)
        AccountTrash.objects.filter(pk=already_copied.pk).update(
            status=TrashStatus.FAILED,
            metadata={'failure_error': 'deadlock detected'},
            last_error='a newer error',
        )
        first_asset, second_asset = self.someuser.assets.order_by('pk')[:2]
        empty_error = self._move_asset_to_trash(first_asset)
        ProjectTrash.objects.filter(pk=empty_error.pk).update(
            status=TrashStatus.FAILED, metadata={'failure_error': ''}
        )
        missing_error = self._move_asset_to_trash(second_asset)
        ProjectTrash.objects.filter(pk=missing_error.pk).update(
            status=TrashStatus.FAILED, metadata={}
        )

        job_0036.run()

        for trash in (failed, already_copied, empty_error, missing_error):
            trash.refresh_from_db()
        assert failed.status == TrashStatus.FAILED
        assert failed.last_error == 'deadlock detected'
        assert already_copied.last_error == 'a newer error'
        assert empty_error.last_error is None
        assert missing_error.last_error is None

    def _move_account_to_trash(self, user):
        move_to_trash(
            request_author=self.admin,
            objects_list=[{'pk': user.pk, 'username': user.username}],
            grace_period=1,
            trash_type='user',
        )
        return AccountTrash.objects.get(user=user)

    def _move_asset_to_trash(self, asset):
        move_to_trash(
            request_author=asset.owner,
            objects_list=[
                {'pk': asset.pk, 'asset_uid': asset.uid, 'asset_name': asset.name}
            ],
            grace_period=1,
            trash_type='asset',
        )
        return ProjectTrash.objects.get(asset=asset)

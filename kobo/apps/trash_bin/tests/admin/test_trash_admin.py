from ddt import data, ddt, unpack
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.trash_bin.models.account import AccountTrash
from kobo.apps.trash_bin.models.attachment import AttachmentTrash
from kobo.apps.trash_bin.models.base import TrashStatus
from kobo.apps.trash_bin.models.project import ProjectTrash
from kpi.tests.mixins.create_asset_and_submission_mixin import AssetSubmissionTestMixin


@ddt
class TrashAdminChangelistTestCase(TestCase, AssetSubmissionTestMixin):
    """
    Test that the trash admin lists show the purge state of each record
    """

    fixtures = ['test_data']

    def setUp(self):
        adminuser = User.objects.get(username='adminuser')
        someuser = User.objects.get(username='someuser')
        anotheruser = User.objects.get(username='anotheruser')
        asset, _, _, _, attachment = self._create_test_asset_and_submission(
            user=someuser
        )
        failure = {
            'request_author': someuser,
            'status': TrashStatus.FAILED,
            'attempts': 10,
            'next_attempt_at': timezone.now(),
        }
        AccountTrash.objects.create(
            user=anotheruser, last_error='AccountError: boom', **failure
        )
        ProjectTrash.objects.create(
            asset=asset,
            metadata={'uid': asset.uid, 'name': asset.name},
            last_error='ProjectError: boom',
            **failure,
        )
        AttachmentTrash.objects.create(
            attachment_id=attachment.pk,
            metadata={
                'attachment_uid': attachment.uid,
                'attachment_basename': attachment.media_file_basename,
            },
            last_error='AttachmentError: boom',
            **failure,
        )
        self.client.force_login(adminuser)

    @data(
        ('accounttrash', 'AccountError: boom'),
        ('projecttrash', 'ProjectError: boom'),
        ('attachmenttrash', 'AttachmentError: boom'),
    )
    @unpack
    def test_changelist_shows_the_purge_state(self, model_name, last_error):
        response = self.client.get(reverse(f'admin:trash_bin_{model_name}_changelist'))

        assert response.status_code == 200
        content = response.content.decode()
        for column in ('Priority', 'Empty now', 'Attempts', 'Next attempt at'):
            assert column in content
        assert last_error in content

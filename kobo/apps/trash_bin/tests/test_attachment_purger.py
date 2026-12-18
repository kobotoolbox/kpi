import os
import shutil
import tempfile
from unittest.mock import patch

from constance import config
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.test import SimpleTestCase, TestCase

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import AuditLog, AuditType
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.models import Attachment
from kobo.apps.openrosa.apps.logger.models.attachment import AttachmentDeleteStatus
from kpi.deployment_backends.kc_access.storage import default_kobocat_storage
from kpi.exceptions import S3DeleteError
from kpi.tests.mixins.create_asset_and_submission_mixin import AssetSubmissionTestMixin
from kpi.utils.storage import bulk_delete_files
from ..models.attachment import AttachmentTrash
from ..models.base import TrashStatus
from ..purgers.attachment import AttachmentPurger
from ..purgers.base import ChunkResult
from ..utils import move_to_trash


class AttachmentPurgerTestCase(TestCase, AssetSubmissionTestMixin):
    """
    Test how the trash purgers delete attachments
    """

    def setUp(self):
        self.user = User.objects.create(username='user', password='password')
        self.asset, self.xform, self.instance, _, self.attachment = (
            self._create_test_asset_and_submission(user=self.user)
        )
        # The attachment is a video: its MP3 conversion is made on demand
        default_kobocat_storage.save(
            self.attachment.mp3_storage_path, ContentFile(b'mp3')
        )
        self.storage_paths = self.attachment.storage_paths
        assert len(self.storage_paths) == 2
        assert self._existing_files() == self.storage_paths

    def test_first_chunk_only_marks_the_records_as_started(self):
        trash = self._move_to_trash()

        assert AttachmentTrash.purge_chunk([trash]) == ChunkResult.MORE_TO_DO

        trash.refresh_from_db()
        assert trash.status == TrashStatus.STARTED
        self.attachment.refresh_from_db()
        assert self.attachment.delete_status == AttachmentDeleteStatus.PENDING_DELETE
        assert self._existing_files() == self.storage_paths

    def test_files_are_deleted_and_the_attachment_is_kept_as_deleted(self):
        trash = self._move_to_trash(status=TrashStatus.STARTED)

        assert AttachmentTrash.purge_chunk([trash]) == ChunkResult.DONE

        self.attachment.refresh_from_db()
        assert self.attachment.delete_status == AttachmentDeleteStatus.DELETED
        assert self._existing_files() == []
        assert not AttachmentTrash.objects.filter(pk=trash.pk).exists()
        assert AuditLog.objects.filter(
            app_label='logger',
            model_name='attachment',
            object_id=self.attachment.pk,
            user=self.user,
            user_uid=self.user.extra_details.uid,
            action=AuditAction.DELETE,
            log_type=AuditType.ATTACHMENT_MANAGEMENT,
            metadata={
                'attachment_uid': self.attachment.uid,
                'attachment_name': self.attachment.media_file_basename,
                'instance__root_uuid': self.instance.root_uuid,
            },
        ).exists()
        # The attachment stopped counting when it was trashed
        self.xform.refresh_from_db()
        assert self.xform.attachment_storage_bytes == 0

    def test_deletion_of_an_attachment_that_is_gone_is_not_logged(self):
        trash = self._move_to_trash(status=TrashStatus.STARTED)
        Attachment.all_objects.filter(pk=self.attachment.pk).delete_returning(
            fields=['id']
        )

        assert AttachmentTrash.purge_chunk([trash]) == ChunkResult.DONE

        assert not AttachmentTrash.objects.filter(pk=trash.pk).exists()
        assert not AuditLog.objects.filter(
            model_name='attachment', action=AuditAction.DELETE
        ).exists()

    def test_files_of_a_deleted_attachment_are_not_deleted_again(self):
        Attachment.all_objects.filter(pk=self.attachment.pk).update(
            delete_status=AttachmentDeleteStatus.DELETED
        )

        with patch(
            'kobo.apps.trash_bin.purgers.attachment.bulk_delete_files'
        ) as bulk_delete_files_mock:
            result = AttachmentPurger(
                Attachment.all_objects.filter(pk=self.attachment.pk)
            ).process_chunk()

        assert result == ChunkResult.DONE
        assert bulk_delete_files_mock.call_args.args[0] == []

    def test_rows_and_trash_records_are_deleted_without_keep_db_row(self):
        trash = self._move_to_trash()

        result = AttachmentPurger(
            Attachment.all_objects.filter(xform=self.xform), keep_db_row=False
        ).process_chunk()

        assert result == ChunkResult.DONE
        assert not Attachment.all_objects.filter(pk=self.attachment.pk).exists()
        assert not AttachmentTrash.objects.filter(pk=trash.pk).exists()
        assert self._existing_files() == []

    def test_counters_are_not_updated_without_keep_db_row(self):
        storage_bytes = self.xform.attachment_storage_bytes
        assert storage_bytes > 0

        AttachmentPurger(
            Attachment.all_objects.filter(xform=self.xform), keep_db_row=False
        ).process_chunk()

        self.xform.refresh_from_db()
        assert self.xform.attachment_storage_bytes == storage_bytes

    def test_only_the_records_whose_files_s3_failed_to_delete_failed(self):
        *_, other_attachment = self._create_test_asset_and_submission(user=self.user)
        records = [
            AttachmentTrash(attachment_id=self.attachment.pk),
            AttachmentTrash(attachment_id=other_attachment.pk),
        ]
        # S3 failed to delete the MP3 conversion of the first attachment only
        error = S3DeleteError(
            [{'Key': self.attachment.mp3_storage_path, 'Code': 'AccessDenied'}],
            [self.attachment.mp3_storage_path],
        )

        assert AttachmentTrash.get_failed_records(records, error) == [records[0]]

    def test_all_the_records_failed_when_no_file_of_theirs_is_in_error(self):
        records = [AttachmentTrash(attachment_id=self.attachment.pk)]
        error = S3DeleteError(
            [{'Key': 'other/file.jpg', 'Code': 'AccessDenied'}], ['other/file.jpg']
        )

        assert AttachmentTrash.get_failed_records(records, error) == records
        assert (
            AttachmentTrash.get_failed_records(records, RuntimeError('S3 is down'))
            == records
        )

    def test_str_of_a_record_whose_attachment_is_gone(self):
        trash = self._move_to_trash()
        Attachment.all_objects.filter(pk=self.attachment.pk).delete_returning(
            fields=['id']
        )

        assert str(trash).startswith(f'Attachment object ({self.attachment.pk}) - ')

    def _existing_files(self) -> list[str]:
        return [
            path for path in self.storage_paths if default_kobocat_storage.exists(path)
        ]

    def _move_to_trash(self, status: TrashStatus | None = None) -> AttachmentTrash:
        move_to_trash(
            request_author=self.user,
            objects_list=[
                {
                    'pk': self.attachment.pk,
                    'asset_id': self.asset.pk,
                    'asset_uid': self.asset.uid,
                    'attachment_uid': self.attachment.uid,
                    'attachment_basename': self.attachment.media_file_basename,
                }
            ],
            grace_period=config.ATTACHMENT_TRASH_RETENTION,
            trash_type='attachment',
            retain_placeholder=False,
        )
        if status:
            AttachmentTrash.objects.filter(attachment_id=self.attachment.pk).update(
                status=status
            )
        return AttachmentTrash.objects.get(attachment_id=self.attachment.pk)


class AttachmentStoragePathsTestCase(SimpleTestCase):
    """
    Test which files of an attachment the purgers delete
    """

    def test_image_has_resized_copies(self):
        attachment = Attachment(media_file='u/a/photo.jpg', mimetype='image/jpeg')

        assert attachment.storage_paths == [
            'u/a/photo.jpg',
            'u/a/photo-large.jpg',
            'u/a/photo-medium.jpg',
            'u/a/photo-small.jpg',
        ]

    def test_audio_has_an_mp3_conversion(self):
        attachment = Attachment(media_file='u/a/clip.m4a', mimetype='audio/mp4')

        assert attachment.storage_paths == ['u/a/clip.m4a', 'u/a/clip.m4a.mp3']

    def test_other_files_have_no_copies(self):
        attachment = Attachment(media_file='u/a/form.pdf', mimetype='application/pdf')

        assert attachment.storage_paths == ['u/a/form.pdf']

    def test_attachment_without_file_has_no_paths(self):
        assert Attachment(mimetype='image/jpeg').storage_paths == []


class BulkDeleteFilesTestCase(SimpleTestCase):
    """
    Test the deletion of exact files on a file system storage
    """

    def setUp(self):
        self.storage = FileSystemStorage(location=tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.storage.location)

    def test_folder_left_empty_is_deleted(self):
        self.storage.save('a/photo.jpg', ContentFile(b'photo'))

        bulk_delete_files(
            ['a/photo.jpg', 'a/photo-small.jpg'], self.storage, whole_folders=False
        )

        assert not os.path.exists(self.storage.path('a'))

    def test_folder_with_other_files_is_kept(self):
        self.storage.save('a/photo.jpg', ContentFile(b'photo'))
        self.storage.save('a/other.jpg', ContentFile(b'other'))

        bulk_delete_files(['a/photo.jpg'], self.storage, whole_folders=False)

        assert not self.storage.exists('a/photo.jpg')
        assert self.storage.exists('a/other.jpg')

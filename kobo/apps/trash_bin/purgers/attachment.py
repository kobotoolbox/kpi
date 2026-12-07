from django.db import models, transaction
from django.utils import timezone

from kobo.apps.openrosa.apps.logger.models.attachment import (
    Attachment,
    AttachmentDeleteStatus,
)
from kpi.deployment_backends.kc_access.storage import default_kobocat_storage
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from kpi.utils.storage import bulk_delete_files
from .base import BasePurger, ChunkResult


class AttachmentPurger(BasePurger):
    """
    Delete the files of attachments from storage, then mark the attachments as
    deleted, or with `keep_db_row=False`, delete their rows and their trash
    records.

    The attachment trash keeps the rows, so that the submissions still show
    their attachments as deleted. The project and submission purgers delete
    them, with their submissions.

    The storage counters are never updated: trashed attachments stopped
    counting when they were trashed, and the counters of a purged project go
    with it.
    """

    def __init__(self, objects: models.QuerySet, keep_db_row: bool = True):
        super().__init__(objects)
        self.keep_db_row = keep_db_row

    def process_chunk(self) -> ChunkResult:
        """
        Delete all the attachments of `objects` at once, and return `DONE`.

        Attachments that no longer exist are skipped, and so are the files of
        attachments that are already deleted.
        """

        # `objects` may be sliced, so it cannot be ordered for the lock below
        attachment_ids = list(self.objects.values_list('pk', flat=True))
        if not attachment_ids:
            return ChunkResult.DONE

        with kc_transaction_atomic():
            # Locked in `pk` order, so that two purgers that delete the same
            # attachments, e.g. the purgers of a project and of the attachment
            # trash, wait for each other instead of deadlocking
            attachments = list(
                Attachment.all_objects.filter(pk__in=attachment_ids)
                .order_by('pk')
                .select_for_update()
                .only('pk', 'media_file', 'mimetype', 'delete_status')
            )
            purged_attachments = [
                attachment
                for attachment in attachments
                if attachment.delete_status != AttachmentDeleteStatus.DELETED
            ]
            # `bulk_delete_files()` picks the API of the storage class, which
            # the proxy hides
            bulk_delete_files(
                [
                    path
                    for attachment in purged_attachments
                    for path in attachment.storage_paths
                ],
                default_kobocat_storage.backend,
                whole_folders=False,
            )

            if self.keep_db_row:
                Attachment.all_objects.filter(
                    pk__in=[attachment.pk for attachment in purged_attachments]
                ).update(
                    delete_status=AttachmentDeleteStatus.DELETED,
                    date_modified=timezone.now(),
                )
            else:
                # One `DELETE`, which sends no signal: `pre_delete_attachment()`
                # would update the counters and delete the files one by one
                Attachment.all_objects.filter(pk__in=attachment_ids).delete_returning(
                    fields=['id']
                )

        if not self.keep_db_row:
            self._delete_trash_records(attachment_ids)

        return ChunkResult.DONE

    def _delete_trash_records(self, attachment_ids: list[int]):
        """
        Delete the trash records of the deleted attachments `attachment_ids`.

        The records that another transaction holds are skipped, not waited for:
        e.g. an attachment purger that waits for the lock on the attachments
        above. They find no attachment anymore, and go when they are claimed
        again.
        """

        # Imported here because the trash models import the purgers
        from ..models.attachment import AttachmentTrash

        with transaction.atomic():
            trash_ids = list(
                AttachmentTrash.objects.filter(attachment_id__in=attachment_ids)
                .select_for_update(skip_locked=True)
                .values_list('pk', flat=True)
            )
            AttachmentTrash.objects.filter(pk__in=trash_ids).delete()

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models.fields.json import KeyTransform
from django.db.utils import IntegrityError

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.models.attachment import (
    Attachment,
    AttachmentDeleteStatus,
)
from kobo.apps.openrosa.apps.logger.utils.attachment import update_delete_status
from kobo.apps.openrosa.apps.logger.utils.counters import update_storage_counters
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from kpi.exceptions import BulkDeleteError
from kpi.fields import KpiUidField
from ..type_aliases import ClaimedTrashRecords, UpdatedQuerySetAndCount
from .base import BaseTrash


class AttachmentTrash(BaseTrash):

    uid = KpiUidField(uid_prefix='attt')
    # Cannot use foreign key on Attachment, because it belongs to Kobocat
    # database. Use property @attachment to simulate the FK.
    # TODO use FK when databases are merged
    attachment_id = models.IntegerField(db_index=True, unique=True, default=0)

    class Meta(BaseTrash.Meta):
        verbose_name = 'attachment'
        indexes = [
            *BaseTrash.Meta.indexes,
            # Serves the admin order and `task_restarter`, which reads the due
            # records oldest first
            models.Index(fields=['date_created'], name='attachmenttrash_created_idx'),
            # Serves the admin searches on a project (`metadata__asset_uid`),
            # newest first, and their count. Without it, Postgres walks the
            # index on `date_created` and filters the JSON key row by row
            models.Index(
                KeyTransform('asset_uid', 'metadata'),
                'date_created',
                name='attachmenttrash_asset_idx',
            ),
        ]

    retention_setting = 'ATTACHMENT_TRASH_RETENTION'
    purger_batch_size = settings.ATTACHMENT_DELETION_BATCH_SIZE

    def __str__(self) -> str:
        try:
            attachment = self.attachment
        except Attachment.DoesNotExist:
            # The purger of its project may have just deleted it
            attachment = f'Attachment object ({self.attachment_id})'
        return f'{attachment} - {self.scheduled_time}'

    @property
    def attachment(self):
        if not (_attachment := getattr(self, '_cached_attachment', None)):
            # Attachment should always exist. Do not try/except
            _attachment = Attachment.all_objects.get(pk=self.attachment_id)
            setattr(self, '_cached_attachment', _attachment)
        return _attachment

    def save(self, *args, **kwargs):
        try:
            self.attachment
        except Attachment.DoesNotExist:
            message = (
                'insert or update on table "trashbin_attachmentrash" violates foreign '
                'key constraint "trashbin_attachmentrash_attachment_id__fk"\n'
                f'DETAIL:  Key (attachment_id)=({self.attachment_id}) is not present '
                f'in table "logger_attachment".'
            )
            raise IntegrityError(message)

        super().save(*args, **kwargs)

    @classmethod
    def get_failed_records(
        cls, records: ClaimedTrashRecords, error: Exception
    ) -> ClaimedTrashRecords:
        """
        Return the records whose files the storage failed to delete, when
        `error` is a `BulkDeleteError`, so that one file in error does not
        count a failure on the other attachments of the chunk. Return all
        `records` otherwise, or when none of their files is in error.
        """

        if not isinstance(error, BulkDeleteError):
            return records

        failed_paths = set(error.paths)
        failed_attachment_ids = {
            attachment.pk
            for attachment in Attachment.all_objects.filter(
                pk__in=[record.attachment_id for record in records]
            ).only('pk', 'media_file', 'mimetype')
            if failed_paths.intersection(attachment.storage_paths)
        }
        failed_records = [
            record
            for record in records
            if record.attachment_id in failed_attachment_ids
        ]

        return failed_records or records

    @classmethod
    def toggle_statuses(
        cls,
        object_identifiers: list[str],
        active: bool = False,
        **kwargs
    ) -> UpdatedQuerySetAndCount:
        """
        Toggle statuses of attachments based on their `uid`, and update the
        storage counters of their projects.

        See `update_delete_status()` for why only the attachments changed by
        this call are counted.
        """
        if active:
            from_status, to_status = AttachmentDeleteStatus.PENDING_DELETE, None
        else:
            from_status, to_status = None, AttachmentDeleteStatus.PENDING_DELETE

        queryset = Attachment.all_objects.filter(
            uid__in=object_identifiers, delete_status=from_status
        )
        with kc_transaction_atomic():
            updated, storage_bytes_by_xform_id = update_delete_status(
                object_identifiers, from_status=from_status, to_status=to_status
            )
            update_storage_counters(storage_bytes_by_xform_id)

        return queryset, updated

    @classmethod
    def _get_purged_objects(cls, records: ClaimedTrashRecords) -> models.QuerySet:
        return Attachment.all_objects.filter(
            pk__in=[record.attachment_id for record in records]
        )

    @classmethod
    def _on_purged(cls, records: ClaimedTrashRecords):
        """
        Log the deletion of the attachments of `records` that still exist, then
        delete `records`.

        An attachment may be gone already, e.g. deleted with its submission:
        its deletion is not logged.
        """

        # Avoid circular imports: kpi.models -> logger.utils -> trash_bin.models
        # -> audit_log.models -> kpi.models
        from kobo.apps.audit_log.models import AuditLog, AuditType

        attachments_by_id = {
            attachment['pk']: attachment
            for attachment in Attachment.all_objects.filter(
                pk__in=[record.attachment_id for record in records]
            ).values('pk', 'uid', 'media_file_basename', 'instance__root_uuid')
        }
        user_uids_by_id = dict(
            User.objects.filter(
                pk__in={record.request_author_id for record in records}
            ).values_list('pk', 'extra_details__uid')
        )
        AuditLog.objects.bulk_create(
            [
                AuditLog(
                    app_label=Attachment._meta.app_label,
                    model_name=Attachment._meta.model_name,
                    object_id=attachment['pk'],
                    user_id=record.request_author_id,
                    user_uid=user_uids_by_id[record.request_author_id] or '',
                    action=AuditAction.DELETE,
                    metadata={
                        'attachment_uid': attachment['uid'],
                        'attachment_name': attachment['media_file_basename'],
                        'instance__root_uuid': attachment['instance__root_uuid'],
                    },
                    log_type=AuditType.ATTACHMENT_MANAGEMENT,
                )
                for record in records
                if (attachment := attachments_by_id.get(record.attachment_id))
            ]
        )
        cls.objects.filter(pk__in=[record.pk for record in records]).delete()

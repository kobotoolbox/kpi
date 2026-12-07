from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models, transaction

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.openrosa.apps.logger.models import Attachment, Instance, XForm
from kpi.exceptions import InvalidXFormException, MissingXFormException
from kpi.utils.log import logging
from kpi.utils.mongo_helper import MongoHelper
from .attachment import AttachmentPurger
from .base import BasePurger, ChunkResult
from .submission import SubmissionPurger

if TYPE_CHECKING:
    from kpi.models import Asset


class ProjectPurger(BasePurger):
    """
    Delete a project, one step per call of `process_chunk()`.

    Each call finds the first step that has something left to delete from the
    data, with no stored progress. Every query reads the rows of the project
    in any order: with only single-column indexes on `xform_id`, `ORDER BY id`
    walks the primary key of the whole table.

    The counters are never updated: the counters of a purged project go with
    it.
    """

    def __init__(
        self, objects: models.QuerySet, request_author: settings.AUTH_USER_MODEL
    ):
        super().__init__(objects)
        # Author of the audit logs, e.g. the user who emptied the trash
        self.request_author = request_author

    def process_chunk(self) -> ChunkResult:
        """
        Delete the next piece of the project, and return what is left to
        delete.
        """

        asset = self.objects.get()
        xform = self._get_xform(asset)

        if (
            self._delete_attachments(xform)
            or self._delete_attachment_trash_records(asset)
            or self._delete_submissions(asset, xform)
            or self._delete_mongo_submissions(asset, xform)
        ):
            return ChunkResult.MORE_TO_DO

        return ChunkResult.DONE

    def _create_submission_audit_logs(self, asset: Asset, submissions: list[dict]):
        """
        Write one audit log per deleted submission of `submissions`, which
        holds dicts of `_id` and `_uuid`.
        """

        # Imported here because the audit log models import `kpi.models`,
        # which import the trash models, which import the purgers
        from kobo.apps.audit_log.models import AuditLog, AuditType

        AuditLog.objects.bulk_create(
            [
                AuditLog(
                    app_label='logger',
                    model_name='instance',
                    object_id=submission['_id'],
                    user=self.request_author,
                    user_uid=self.request_author.extra_details.uid,
                    metadata={
                        'asset_uid': asset.uid,
                        'uuid': submission['_uuid'],
                    },
                    action=AuditAction.DELETE,
                    log_type=AuditType.SUBMISSION_MANAGEMENT,
                )
                for submission in submissions
            ]
        )

    def _delete_attachment_trash_records(self, asset: Asset) -> bool:
        """
        Delete the next batch of attachment trash records of the project, and
        return whether any was found.

        They are left when a purger dies between the KoboCAT commit and the
        KPI commit. An attachment purger would delete them only once they are
        due, and the trash admin breaks on them meanwhile. Records that
        another transaction holds are skipped: their purger deletes them.
        """

        # Imported here because the trash models import the purgers
        from ..models.attachment import AttachmentTrash

        with transaction.atomic():
            trash_ids = list(
                AttachmentTrash.objects.filter(metadata__asset_uid=asset.uid)
                .order_by()
                .select_for_update(skip_locked=True)
                .values_list('pk', flat=True)[: settings.DEFAULT_BATCH_SIZE]
            )
            # One `DELETE` by pk: Django ignores `select_for_update()` on
            # `delete()`
            AttachmentTrash.objects.filter(pk__in=trash_ids).delete()

        return bool(trash_ids)

    def _delete_attachments(self, xform: XForm | None) -> bool:
        """
        Delete the next batch of attachments of the project, with their files,
        and return whether any was found.
        """

        if xform is None:
            return False

        attachment_ids = list(
            Attachment.all_objects.filter(xform_id=xform.pk)
            .order_by()
            .values_list('pk', flat=True)[: settings.ATTACHMENT_DELETION_BATCH_SIZE]
        )
        if not attachment_ids:
            return False

        AttachmentPurger(
            Attachment.all_objects.filter(pk__in=attachment_ids),
            keep_db_row=False,
        ).process_chunk()
        return True

    def _delete_mongo_submissions(self, asset: Asset, xform: XForm | None) -> bool:
        """
        Delete the next batch of submissions that are left in Mongo only, and
        return whether any was found.

        They are left when a deletion failed between the two stores.
        """

        if xform is None:
            return False

        submissions = list(
            settings.MONGO_DB.instances.find(
                {MongoHelper.USERFORM_ID: asset.deployment.mongo_userform_id},
                {'_id': 1, '_uuid': 1},
                max_time_ms=MongoHelper.get_max_time_ms(),
            ).limit(settings.SUBMISSION_DELETION_BATCH_SIZE)
        )
        if not submissions:
            return False

        SubmissionPurger(
            [submission['_id'] for submission in submissions]
        ).process_chunk()
        self._create_submission_audit_logs(
            asset,
            [
                {'_id': submission['_id'], '_uuid': submission.get('_uuid')}
                for submission in submissions
            ],
        )
        return True

    def _delete_submissions(self, asset: Asset, xform: XForm | None) -> bool:
        """
        Delete the next batch of submissions of the project from Postgres and
        Mongo, and return whether any was found.

        All the attachments of the project are already deleted at this step.
        """

        if xform is None:
            return False

        submissions = list(
            Instance.objects.filter(xform_id=xform.pk)
            .order_by()
            .values('pk', 'uuid')[: settings.SUBMISSION_DELETION_BATCH_SIZE]
        )
        if not submissions:
            return False

        SubmissionPurger(
            [submission['pk'] for submission in submissions]
        ).process_chunk()
        self._create_submission_audit_logs(
            asset,
            [
                {'_id': submission['pk'], '_uuid': submission['uuid']}
                for submission in submissions
            ],
        )
        return True

    def _get_xform(self, asset: Asset) -> XForm | None:
        """
        Return the XForm of `asset`, or `None` when the project was never
        deployed or its XForm is missing.

        A missing XForm is logged, not raised, and the purge goes on with the
        rest of the project. The Mongo documents of that XForm are left behind:
        no index serves a query on `_xform_id_string`. An XForm that belongs to
        another project (`InvalidXFormException`) is never touched.
        """

        if not asset.has_deployment:
            return None

        try:
            return asset.deployment.xform
        except (MissingXFormException, InvalidXFormException):
            logging.warning(
                f'TrashBin: the XForm of project {asset.uid} is missing, its'
                ' submissions and attachments are not purged'
            )
            return None

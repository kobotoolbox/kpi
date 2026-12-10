from __future__ import annotations

import posixpath
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.data_collectors.models import DataCollector
from kobo.apps.data_collectors.utils import remove_data_collector_enketo_links
from kobo.apps.openrosa.apps.logger.models import Attachment, Instance, XForm
from kobo.apps.openrosa.apps.logger.xform_instance_parser import remove_uuid_prefix
from kobo.apps.openrosa.apps.viewer.models import ParsedInstance
from kobo.apps.openrosa.libs.utils.viewer_tools import get_mongo_userform_id
from kobo.apps.storage_backends.base import default_kpi_storage
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from kpi.exceptions import InvalidXFormException, MissingXFormException
from kpi.utils.log import logging
from kpi.utils.mongo_helper import MongoHelper
from kpi.utils.storage import bulk_delete_files, delete_files_page, rmdir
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
        self,
        objects: models.QuerySet,
        request_author: settings.AUTH_USER_MODEL | None = None,
    ):
        super().__init__(objects)
        # Author of the audit logs. `None`: the user who trashed the project,
        # read from its trash record. A child of a collection has no record of
        # its own, and gets the author of its collection
        self.request_author = request_author

    def process_chunk(self) -> ChunkResult:
        """
        Delete the next piece of the project, and return what is left to
        delete.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kobo.apps.hook.models.hook_log import HookLog
        from kobo.apps.subsequences.models import (
            SubmissionSupplement,
            SubsequenceBulkActionItem,
            TranscriptionChunk,
        )
        from kpi.models.asset_snapshot import AssetSnapshot
        from kpi.models.asset_version import AssetVersion

        # One project per chunk: `ProjectTrash` claims one record at a time,
        # and a child is purged alone. Only the fields that the purge reads,
        # never `content` and the other large JSON fields. The `post_delete`
        # signal of the project reads `parent` once its row is gone
        asset = (
            self.objects.only(
                'uid',
                'name',
                'parent',
                'data_collector_group',
                '_deployment_data',
                'owner__username',
            )
            .select_related('owner')
            .get()
        )
        if self.request_author is None:
            self.request_author = asset.trash.request_author
        xform = self._get_xform(asset)

        if (
            # Step 1: attachments
            self._delete_attachments(xform)
            or self._delete_attachment_trash_records(asset)
            # Step 2: submissions
            or self._delete_submissions(asset, xform)
            or self._delete_mongo_submissions(asset, xform)
            # Step 3: versions. Their snapshots go first, so that the cascade
            # of the versions finds almost nothing left
            or self._delete_page(AssetSnapshot.objects.filter(asset_id=asset.pk))
            or self._delete_page(AssetVersion.objects.filter(asset_id=asset.pk))
            # Step 4: files
            or self._delete_asset_files(asset)
            or self._delete_exports(asset)
            or self._delete_form_files(asset, xform)
            # Step 5: the other large tables that point to the project
            or self._delete_page(HookLog.objects.filter(hook__asset_id=asset.pk))
            or self._delete_page(SubmissionSupplement.objects.filter(asset_id=asset.pk))
            or self._delete_page(TranscriptionChunk.objects.filter(asset_id=asset.pk))
            or self._delete_page(
                SubsequenceBulkActionItem.objects.filter(parent__asset_id=asset.pk)
            )
        ):
            return ChunkResult.MORE_TO_DO

        # Step 6: the children, when the project is a collection
        if (result := self._delete_children(asset)) is not None:
            return result

        # Step 7: the husk
        self._delete_husk(asset, xform)
        return ChunkResult.DONE

    def _create_submission_audit_logs(self, asset: Asset, submissions: list[dict]):
        """
        Write one audit log per deleted submission of `submissions`, which
        holds dicts of `pk` and `root_uuid`.
        """

        # Avoid circular imports: audit_log.models -> kpi.models -> trash_bin.models
        # -> trash_bin.purgers
        from kobo.apps.audit_log.models import AuditLog, AuditType

        AuditLog.objects.bulk_create(
            [
                AuditLog(
                    app_label='logger',
                    model_name='instance',
                    object_id=submission['pk'],
                    user=self.request_author,
                    user_uid=self.request_author.extra_details.uid,
                    metadata={
                        'asset_uid': asset.uid,
                        'root_uuid': submission['root_uuid'],
                    },
                    action=AuditAction.DELETE,
                    log_type=AuditType.SUBMISSION_MANAGEMENT,
                )
                for submission in submissions
            ]
        )

    def _delete_asset_files(self, asset: Asset) -> bool:
        """
        Delete the next batch of files of the project, e.g. form media, with
        their content on storage, and return whether any was found.

        The husk removes the folder of the project afterwards, with the files
        that no row points to.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kpi.models.asset_file import AssetFile

        asset_files = list(
            AssetFile.objects.filter(asset_id=asset.pk)
            .order_by()
            .values_list('pk', 'content')[: settings.DEFAULT_BATCH_SIZE]
        )
        if not asset_files:
            return False

        self._delete_files(
            [content for _, content in asset_files],
            AssetFile._meta.get_field('content').storage,
        )
        AssetFile.objects.filter(pk__in=[pk for pk, _ in asset_files]).delete()
        return True

    def _delete_attachment_trash_records(self, asset: Asset) -> bool:
        """
        Delete the next batch of attachment trash records of the project, and
        return whether any was found.

        They are left when a purger dies between the KoboCAT commit and the
        KPI commit. An attachment purger would delete them only once they are
        due, and the trash admin breaks on them meanwhile. Records that
        another transaction holds are skipped: their purger deletes them.
        """

        # Avoid circular imports: trash_bin.models -> trash_bin.purgers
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

    def _delete_children(self, asset: Asset) -> ChunkResult | None:
        """
        Delete the next chunk of the children of a collection, and return the
        result of the collection, or `None` when no child is left.

        `Asset.parent` is CASCADE: without this step, the husk of a collection
        would delete all its children at once, and leave their submissions and
        files behind. Children that have their own trash record are purged by
        their own purgers, which are made due right away. The other children
        are purged here, one chunk at a time.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kpi.models import Asset
        from ..models import TrashStatus
        from ..models.project import ProjectTrash

        with transaction.atomic():
            # `of=('self',)` locks the trash records only, not the children.
            # Records that a purger holds are already due, and skipped
            trash_ids = list(
                ProjectTrash.objects.filter(asset__parent_id=asset.pk, empty_now=False)
                .order_by()
                .select_for_update(skip_locked=True, of=('self',))
                .values_list('pk', flat=True)
            )
            ProjectTrash.objects.filter(pk__in=trash_ids).update(
                empty_now=True, date_modified=timezone.now()
            )

        children = Asset.all_objects.filter(parent_id=asset.pk).order_by()
        child_ids = list(
            children.filter(trash__isnull=True).values_list('pk', flat=True)[:1]
        )
        if child_ids:
            result = ProjectPurger(
                Asset.all_objects.filter(pk=child_ids[0]), self.request_author
            ).process_chunk()
            # The child is purged, not the collection
            if result == ChunkResult.DONE:
                return ChunkResult.MORE_TO_DO
            # `WAITING_FOR_CHILDREN` and `CHILD_FAILED` of a sub-collection are
            # passed on: as `MORE_TO_DO`, the collection would be claimed again
            # at once, and the purger would loop on it until its budget is spent
            return result

        # Without SKIP LOCKED: a child that a purger holds is not purged yet
        if not children.exists():
            return None

        if ProjectTrash.objects.filter(
            asset__parent_id=asset.pk, status=TrashStatus.FAILED
        ).exists():
            return ChunkResult.CHILD_FAILED

        return ChunkResult.WAITING_FOR_CHILDREN

    def _delete_export_page(self, queryset: models.QuerySet) -> bool:
        """
        Delete the next batch of the exports of `queryset`, with their files on
        storage, and return whether any was found.
        """

        exports = list(
            queryset.order_by().values_list('pk', 'result')[
                : settings.DEFAULT_BATCH_SIZE
            ]
        )
        if not exports:
            return False

        self._delete_files(
            [result for _, result in exports],
            queryset.model._meta.get_field('result').storage,
        )
        queryset.model.objects.filter(pk__in=[pk for pk, _ in exports]).delete()
        return True

    def _delete_exports(self, asset: Asset) -> bool:
        """
        Delete the next batch of exports of the project, with their files on
        storage, and return whether any was found.

        The synchronous exports would go with their export settings when the
        project is deleted, but not their files.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kpi.models.import_export_task import (
            SubmissionExportTask,
            SubmissionSynchronousExport,
        )

        host = settings.KOBOFORM_URL
        return self._delete_export_page(
            SubmissionExportTask.objects.filter(
                models.Q(data__source=f'{host}/api/v2/assets/{asset.uid}/')
                | models.Q(data__source=f'{host}/assets/{asset.uid}/')
            )
        ) or self._delete_export_page(
            SubmissionSynchronousExport.objects.filter(
                asset_export_settings__asset_id=asset.pk
            )
        )

    def _delete_files(self, paths: list[str | None], storage):
        """
        Delete the files `paths` from `storage` at once, skipping empty paths.
        """

        bulk_delete_files(
            [path for path in paths if path],
            storage,
            whole_folders=False,
        )

    def _delete_form_files(self, asset: Asset, xform: XForm | None) -> bool:
        """
        Delete the next page of the form files of the XForm, and return
        whether any was found.

        A deployment names its form file after the project, and each
        redeployment adds a copy with a random suffix next to it, e.g.
        `<uid>.xlsx` and `<uid>_AbC1234.xlsx`. A uid holds neither `.` nor
        `_`, so these prefixes match no file of another project. A form file
        with another name, e.g. one uploaded to KoboCAT, goes with the husk.
        """

        if xform is None or not xform.xls.name:
            return False

        prefix = f'{posixpath.dirname(xform.xls.name)}/{asset.uid}'
        return delete_files_page(f'{prefix}.', xform.xls.storage) or delete_files_page(
            f'{prefix}_', xform.xls.storage
        )

    def _delete_husk(self, asset: Asset, xform: XForm | None):
        """
        Delete what is left of the project: its folder on storage, the files
        of its XForm, its XForm, its imports, then the project itself, with
        its trash record.

        The steps before have emptied the large tables, so the cascades of the
        XForm and of the project delete only a few rows. Both go through
        Django, so that their signals run, e.g. the one that removes the
        submissions of the XForm from the counter of its owner.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kobo.apps.audit_log.models import AuditLog, AuditType
        from kobo.apps.openrosa.apps.main.models import MetaData
        from kpi.models.import_export_task import ImportTask

        # Before the rows: a purger that dies in between removes the files
        # again on its next claim, instead of leaving them behind
        if asset.owner_id:
            rmdir(
                f'{asset.owner.username}/asset_files/{asset.uid}',
                default_kpi_storage,
            )
        # Deleting the XForm deletes neither its form file nor the copies of
        # the form media that KoboCAT keeps
        if xform is not None:
            self._delete_files([xform.xls.name], xform.xls.storage)
            metadata_storage = MetaData._meta.get_field('data_file').storage
            self._delete_files(
                list(
                    MetaData.objects.filter(xform_id=xform.pk).values_list(
                        'data_file', flat=True
                    )
                ),
                metadata_storage,
            )
            # The copies of the form media that were replaced are left in the
            # folder of the XForm, with no row that points to them. Same
            # folder as `upload_to()` of `MetaData`, never empty
            xform_folder = xform.uuid or xform.id_string or f'__pk-{xform.pk}'
            rmdir(
                f'{xform.user.username}/form-media/{xform_folder}',
                metadata_storage,
            )

        host = settings.KOBOFORM_URL
        with transaction.atomic():
            # The XForm that `_get_xform()` returned, not the one of the
            # deployment: the deployment refuses the XForm of a failed transfer
            if xform is not None:
                with kc_transaction_atomic():
                    xform.delete()

            ImportTask.objects.filter(
                models.Q(data__destination=f'{host}/api/v2/assets/{asset.uid}/')
                | models.Q(data__destination=f'{host}/assets/{asset.uid}/')
            ).delete()
            self._detach_from_data_collector_group(asset)
            asset_id = asset.pk
            asset.delete()
            AuditLog.objects.create(
                app_label=asset._meta.app_label,
                model_name=asset._meta.model_name,
                object_id=asset_id,
                user=self.request_author,
                action=AuditAction.DELETE,
                metadata={
                    'asset_uid': asset.uid,
                    'asset_name': asset.name,
                },
                log_type=AuditType.ASSET_MANAGEMENT,
            )

    def _delete_mongo_submissions(self, asset: Asset, xform: XForm | None) -> bool:
        """
        Delete the next batch of submissions that are left in Mongo only, and
        return whether any was found.

        They are left when a deletion failed between the two stores. They are
        found by `_userform_id`, which is read from the XForm: without it, they
        are left behind. Postgres has no row for them, so they are deleted
        from Mongo directly, not with `SubmissionPurger`.
        """

        if xform is None:
            return False

        # `start=0`: PyMongo refuses `skip(None)`
        cursor, _ = MongoHelper.get_instances(
            # With the owner of the project, as the deployment does: a failed
            # transfer leaves its Mongo documents with that owner
            get_mongo_userform_id(xform, asset.owner.username),
            start=0,
            limit=settings.SUBMISSION_DELETION_BATCH_SIZE,
            fields={
                '_id': 1,
                MongoHelper.SUBMISSION_ROOT_UUID: 1,
                MongoHelper.SUBMISSION_UUID: 1,
            },
            skip_count=True,
        )
        submissions = list(cursor)
        if not submissions:
            return False

        ParsedInstance.bulk_delete(
            {'_id': {'$in': [submission['_id'] for submission in submissions]}}
        )
        audit_log_submissions = []
        for submission in submissions:
            # Older documents have no `meta/rootUuid`: their `_uuid` is their
            # root UUID
            root_uuid = submission.get(
                MongoHelper.SUBMISSION_ROOT_UUID
            ) or submission.get(MongoHelper.SUBMISSION_UUID)
            audit_log_submissions.append(
                {
                    'pk': submission['_id'],
                    'root_uuid': remove_uuid_prefix(root_uuid) if root_uuid else None,
                }
            )
        self._create_submission_audit_logs(asset, audit_log_submissions)
        return True

    def _delete_page(self, queryset: models.QuerySet) -> bool:
        """
        Delete the next `DEFAULT_BATCH_SIZE` rows of `queryset`, and return
        whether any was found.
        """

        ids = list(
            queryset.order_by().values_list('pk', flat=True)[
                : settings.DEFAULT_BATCH_SIZE
            ]
        )
        if not ids:
            return False

        # `only('pk')`: when a model has a CASCADE child, e.g. `AssetVersion`
        # and its snapshots, Django loads the rows before it deletes them.
        # Without it, every field is loaded, e.g. the whole form in the JSON
        # `version_content` of each version, which can run the worker out of
        # memory
        queryset.model.objects.filter(pk__in=ids).only('pk').delete()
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
            .values('pk', 'root_uuid', 'uuid')[
                : settings.SUBMISSION_DELETION_BATCH_SIZE
            ]
        )
        if not submissions:
            return False

        SubmissionPurger(
            Instance.objects.filter(
                pk__in=[submission['pk'] for submission in submissions]
            )
        ).process_chunk()
        self._create_submission_audit_logs(
            asset,
            [
                # `root_uuid` is not backfilled on older submissions: their
                # `uuid` is their root UUID, as in `ParsedInstance`
                {
                    'pk': submission['pk'],
                    'root_uuid': submission['root_uuid'] or submission['uuid'],
                }
                for submission in submissions
            ],
        )
        return True

    def _detach_from_data_collector_group(self, asset: Asset):
        """
        Remove the Enketo links of the data collectors of the group of the
        project, then take the project out of the group.

        Without a save: deleting the permissions of the project would take it
        out of its group with a save of the project, which reads its XForm,
        deleted by then.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kpi.models import Asset

        if not asset.data_collector_group_id:
            return

        if asset.has_deployment:
            xform_id_string = asset.deployment.xform_id_string
            for token in DataCollector.objects.filter(
                group_id=asset.data_collector_group_id
            ).values_list('token', flat=True):
                remove_data_collector_enketo_links(token, [xform_id_string])
        Asset.all_objects.filter(pk=asset.pk).update(data_collector_group=None)

    def _get_xform(self, asset: Asset) -> XForm | None:
        """
        Return the XForm of `asset`, or `None` when the project was never
        deployed, or its XForm is missing or belongs to another project.

        The deployment refuses an XForm whose owner is not the owner of the
        project. A transfer that failed between the KoboCAT commit and the KPI
        commit leaves such an XForm: `kpi_asset_uid` tells it apart from the
        XForm of another project, which is never touched.

        A missing XForm is logged, not raised, and the purge goes on with the
        rest of the project. The Mongo documents of that XForm are left behind:
        no index serves a query on `_xform_id_string`.
        """

        if not asset.has_deployment:
            return None

        deployment = asset.deployment
        try:
            return deployment.xform
        except MissingXFormException:
            logging.warning(
                f'TrashBin: the XForm of project {asset.uid} is missing, its'
                ' submissions and attachments are not purged'
            )
            return None
        except InvalidXFormException:
            pass

        # The fields of the XForm of the deployment, without the large ones,
        # e.g. `xml` and `json`. The delete signals of the XForm read
        # `num_of_submissions` once its row is gone: it must be loaded
        xform = (
            XForm.all_objects.filter(
                pk=deployment.backend_response['formid'], kpi_asset_uid=asset.uid
            )
            .only(
                'user__username',
                'id_string',
                'num_of_submissions',
                'attachment_storage_bytes',
                'require_auth',
                'uuid',
                'mongo_uuid',
                'encrypted',
                'last_submission_time',
            )
            .select_related('user')
            .first()
        )
        if xform is None:
            logging.warning(
                f'TrashBin: the XForm of project {asset.uid} belongs to another'
                ' project, its submissions and attachments are not purged'
            )
        return xform

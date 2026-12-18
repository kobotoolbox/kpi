import hashlib
import logging
import time
from contextlib import contextmanager
from uuid import uuid4

from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models.signals import post_delete, pre_delete
from django.utils import timezone
from django_celery_beat.models import PeriodicTask
from django_userforeignkey.request import get_current_request

from kobo.apps.audit_log.utils import SubmissionUpdate
from kobo.apps.openrosa.apps.logger.models import Attachment, Note
from kobo.apps.openrosa.apps.logger.signals import (
    nullify_exports_time_of_last_submission,
    pre_delete_attachment,
    update_xform_submission_count_delete,
)
from kobo.apps.openrosa.apps.logger.utils.counters import (
    decrement_counters_after_deletion,
)
from kobo.apps.openrosa.apps.viewer.models import InstanceModification, ParsedInstance
from kobo.apps.openrosa.apps.viewer.signals import remove_from_mongo
from kobo.apps.openrosa.libs.utils.viewer_tools import get_optimized_image_path
from kobo.apps.trash_bin.models.attachment import AttachmentTrash
from kpi.deployment_backends.kc_access.storage import default_kobocat_storage
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from kpi.utils.storage import bulk_delete_files
from ..exceptions import (
    InvalidSubmissionIdsError,
    MissingValidationStatusPayloadError,
)
from ..models.instance import Instance
from ..models.xform import XForm
from ..xform_instance_parser import add_uuid_prefix, set_meta
from .database_query import build_db_queries


def add_validation_status_to_instance(
    username: str, validation_status_uid: str, instance: Instance
) -> bool:
    """
    Save instance validation status if it is valid.
    To be valid, it has to belong to XForm validation statuses
    """
    success = False

    # Payload must contain validation_status property.
    if validation_status_uid:

        validation_status = get_validation_status(validation_status_uid, username)
        if validation_status:
            instance.validation_status = validation_status
            instance.save(update_fields=['validation_status', 'date_modified'])
            success = instance.parsed_instance.update_mongo(asynchronous=False)

    return success


def delete_instances(xform: XForm, request_data: dict) -> int:
    """
    Bulk-delete submissions matching ``request_data`` from both PostgreSQL and
    MongoDB, then update storage counters and submission counts once for the
    whole batch.

    To avoid OOM kills on large projects, related rows are deleted bottom-up
    with explicit SQL DELETEs before Django's Collector runs, so the Collector
    never loads the full object graph into memory. Per-row signals are
    disconnected for the duration and their side-effects replayed once per
    batch. File deletion is deferred outside the DB transaction to avoid
    holding it open during slow storage I/O.
    """

    deleted_records_count = 0
    postgres_query, mongo_query = build_db_queries(xform, request_data)

    with submission_delete_signals_disconnected():
        requested_ids = postgres_query.get('id__in')
        instance_ids = list(
            Instance.objects.filter(**postgres_query).values_list('id', flat=True)
        )
        # Validate all submissions passed for deletion belong to the project.
        if requested_ids is not None and len(instance_ids) != len(set(requested_ids)):
            # Otherwise, reject the whole batch without revealing whether those ids
            # exist elsewhere.
            raise InvalidSubmissionIdsError

        total_storage_bytes = 0
        files_to_delete = set()

        with kc_transaction_atomic(), transaction.atomic():
            # Bulk cleanup AttachmentTrash (cross-DB: KPI default DB, no FK
            # constraint), before deleting the attachments. `put_back()` locks
            # the trash rows on the KPI database, then the attachments on the
            # KoboCAT one: this must lock in the same order. The other way
            # round, each could hold a row the other waits for, and since the
            # two locks are on different connections, PostgreSQL would not see
            # the deadlock and both would wait until a timeout.
            attachment_ids = list(
                Attachment.all_objects.filter(instance_id__in=instance_ids).values_list(
                    'pk', flat=True
                )
            )
            if attachment_ids:
                att_trash_qs = AttachmentTrash.objects.using(DEFAULT_DB_ALIAS).filter(
                    attachment_id__in=attachment_ids
                )
                periodic_task_ids = list(
                    att_trash_qs.exclude(periodic_task_id__isnull=True).values_list(
                        'periodic_task_id', flat=True
                    )
                )
                att_trash_qs.delete()
                if periodic_task_ids:
                    PeriodicTask.objects.using(DEFAULT_DB_ALIAS).filter(
                        pk__in=periodic_task_ids
                    ).delete()

            # Delete the attachments and get them back in the same query, so
            # storage is counted from the rows as they were when deleted. Counting
            # from the ids read above would count, a second time, an attachment
            # trashed in between. `all_objects` includes the soft-deleted
            # attachments that the default manager leaves out.
            attachment_rows = Attachment.all_objects.filter(
                instance_id__in=instance_ids
            ).delete_returning(
                fields=[
                    'media_file',
                    'media_file_size',
                    'delete_status',
                    'mimetype',
                ]
            )
            for attachment_row in attachment_rows:
                # Only non-trashed attachments had their storage counted; trashed
                # ones were already decremented when moved to the trash bin.
                if attachment_row['delete_status'] is None:
                    total_storage_bytes += attachment_row['media_file_size'] or 0

                if media_file := attachment_row['media_file']:
                    files_to_delete.add(media_file)
                    if attachment_row['mimetype'].startswith('image/'):
                        for suffix in settings.THUMB_CONF:
                            files_to_delete.add(
                                get_optimized_image_path(media_file, suffix)
                            )

            Note.objects.filter(instance_id__in=instance_ids).delete()
            InstanceModification.objects.filter(instance_id__in=instance_ids).delete()
            ParsedInstance.objects.filter(instance_id__in=instance_ids).delete()

            # Restrict Instance.delete() to PKs only so Django's Collector does
            # not fetch heavy xml/json fields from the instance rows themselves.
            all_count, results = (
                Instance.objects.filter(**postgres_query).only('pk').delete()
            )

            identifier = f'{Instance._meta.app_label}.Instance'
            try:
                deleted_records_count = results[identifier]
            except KeyError:
                # PostgreSQL did not delete any Instance objects. Keep going in
                # case they are still present in MongoDB.
                logging.warning('Instance objects cannot be found')

            # MongoDB is not transactional, but a failure here will propagate to the
            # caller's transaction and roll back the PostgreSQL deletions.
            ParsedInstance.bulk_delete(mongo_query)

            # Always perform updates at the end of the transaction to defer
            # the lock on XForm and UserProfile as late as possible.
            nullify_exports_time_of_last_submission(sender=Instance, instance=xform)
            decrement_counters_after_deletion(
                xform.pk, xform.user_id, deleted_records_count, total_storage_bytes
            )

        # File deletion is outside the transaction to avoid locking tables for
        # too long. The submissions are already deleted and committed by now:
        # a storage failure must not report the deletion as failed, since it
        # cannot be retried, so it is logged instead, like
        # `pre_delete_attachment()` does. The files are left orphaned on storage.
        try:
            # Not whole folders: old attachments sit right under
            # `{username}/attachments/`, a folder that their submissions share
            bulk_delete_files(
                files_to_delete, default_kobocat_storage, whole_folders=False
            )
        except Exception as e:
            logging.error(
                f'Failed to delete {len(files_to_delete)} attachment file(s) of'
                f' deleted submissions: {e}',
                exc_info=True,
            )

    return deleted_records_count


def get_validation_status(validation_status_uid: str, username: str) -> dict:
    try:
        label = settings.DEFAULT_VALIDATION_STATUSES[validation_status_uid]
    except KeyError:
        return {}

    return {
        'timestamp': int(time.time()),
        'uid': validation_status_uid,
        'by_whom': username,
        'label': label,
    }


def remove_validation_status_from_instance(instance: Instance) -> bool:
    instance.validation_status = {}
    instance.save(update_fields=['validation_status', 'date_modified'])
    return instance.parsed_instance.update_mongo(asynchronous=False)


def resolve_root_uuid_conflict(instance: Instance, xform_id_string: str) -> str:
    """
    Give `instance` a unique `CONFLICT-` `root_uuid` when its intended one is
    already used by another submission in the same xform, keeping Postgres, the
    XML and Mongo in sync. Returns the new `root_uuid`.
    """

    # A uuid4 guarantees uniqueness per xform. Keep the value within the
    # `root_uuid` CharField max_length: when the descriptive form is too long,
    # fall back to a hash of it (not the sequential pk) so it still fits.
    max_length = Instance._meta.get_field('root_uuid').max_length
    conflict_root_uuid = (
        f'CONFLICT-{uuid4().hex}-{xform_id_string}-{instance.uuid}'
    )
    if len(conflict_root_uuid) > max_length:
        conflict_root_uuid = (
            f'CONFLICT-{hashlib.sha256(conflict_root_uuid.encode()).hexdigest()}'
        )
    fields = {'root_uuid': conflict_root_uuid}
    try:
        instance.xml = set_meta(
            instance.xml, 'rootUuid', add_uuid_prefix(conflict_root_uuid)
        )
    except ValueError:
        # Legacy submission without a rootUuid node; the DB field alone enforces
        # uniqueness.
        pass
    else:
        fields['xml'] = instance.xml
        fields['xml_hash'] = instance.get_hash(instance.xml)

    Instance.objects.filter(pk=instance.pk).update(**fields)

    # Targeted `$set` (not read-modify-write with replace_one) so a concurrent
    # update to another field of the document is not clobbered. If this Mongo
    # write is missed, LRM 0028 syncs `meta/rootUuid` from the DB afterwards.
    settings.MONGO_DB.instances.update_one(
        {'_id': instance.pk},
        {'$set': {'meta/rootUuid': add_uuid_prefix(conflict_root_uuid)}},
    )

    return conflict_root_uuid


def set_instance_validation_statuses(
    xform: XForm, request_data: dict, request_username: str
) -> int:

    try:
        new_validation_status_uid = request_data['validation_status.uid']
    except KeyError:
        raise MissingValidationStatusPayloadError

    # Create new validation_status object
    new_validation_status = get_validation_status(
        new_validation_status_uid, request_username
    )
    postgres_query, mongo_query = build_db_queries(xform, request_data)

    # Update Postgres & Mongo
    records_queryset = Instance.objects.filter(**postgres_query)

    requested_ids = postgres_query.get('id__in')
    if requested_ids is not None and (
        records_queryset.count() != len(set(requested_ids))
    ):
        # At least one requested id does not belong to this XForm. Reject the
        # whole batch without revealing whether those ids exist elsewhere.
        raise InvalidSubmissionIdsError

    validation_status = new_validation_status.get('label', 'None')
    if get_current_request() is not None:
        get_current_request().instances = {
            record['id']: SubmissionUpdate(
                username=record['json'].get('_submitted_by'),
                action='modify',
                status=validation_status,
                id=record['id'],
                root_uuid=record['root_uuid'],
            )
            for record in records_queryset.values('id', 'root_uuid', 'json')
        }
    # A queryset update bypasses `AbstractTimeStampedModel.save()`, so
    # `date_modified` must be refreshed explicitly to keep the bulk path
    # consistent with `add_validation_status_to_instance()`
    date_modified = timezone.now()
    updated_records_count = records_queryset.update(
        validation_status=new_validation_status,
        date_modified=date_modified,
    )
    ParsedInstance.bulk_update_validation_statuses(
        mongo_query, new_validation_status, date_modified=date_modified
    )
    return updated_records_count


@contextmanager
def submission_delete_signals_disconnected():
    """
    Disconnect the per-row delete signals of submissions and their
    attachments, and connect them again on exit.

    The callers delete submissions in bulk, and replay the side effects of
    these signals once for the whole batch, if any.

    Signals are shared by the whole process, not by the thread: another
    deletion running in a thread of the same process would reconnect them, on
    its exit, while this one still runs. That never happens in production,
    where uWSGI and Celery (prefork) workers are single-threaded processes.
    Only tests that run two deletions in threads must guard against it (see
    `test_attachment_trash_storage.py`).
    """

    # Lazy import to avoid a circular dependency:
    # audit_log.signals → openrosa.logger.models → (back here)
    from kobo.apps.audit_log.signals import add_instance_to_request_post_delete

    pre_delete.disconnect(pre_delete_attachment, sender=Attachment)
    pre_delete.disconnect(remove_from_mongo, sender=ParsedInstance)
    post_delete.disconnect(
        nullify_exports_time_of_last_submission,
        sender=Instance,
        dispatch_uid='nullify_exports_time_of_last_submission',
    )
    post_delete.disconnect(
        update_xform_submission_count_delete,
        sender=Instance,
        dispatch_uid='update_xform_submission_count_delete',
    )
    # The callers write the audit logs of the deleted submissions themselves.
    # With `.only('pk')`, this signal would also raise `Instance.DoesNotExist`
    # when it reads the deferred fields of deleted rows
    post_delete.disconnect(add_instance_to_request_post_delete, sender=Instance)

    try:
        yield
    finally:
        pre_delete.connect(pre_delete_attachment, sender=Attachment)
        pre_delete.connect(remove_from_mongo, sender=ParsedInstance)
        post_delete.connect(
            nullify_exports_time_of_last_submission,
            sender=Instance,
            dispatch_uid='nullify_exports_time_of_last_submission',
        )
        post_delete.connect(
            update_xform_submission_count_delete,
            sender=Instance,
            dispatch_uid='update_xform_submission_count_delete',
        )
        post_delete.connect(add_instance_to_request_post_delete, sender=Instance)

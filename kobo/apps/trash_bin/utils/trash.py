from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from typing import Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models.query import QuerySet
from django_celery_beat.models import PeriodicTask

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import AuditLog, AuditType, ProjectHistoryLog
from kobo.apps.openrosa.apps.logger.models import Attachment
from kobo.apps.trash_bin.constants import (
    RETRYABLE_FAILURE_PATTERNS,
    TIME_LIMIT_FAILURE_PATTERNS,
)
from kobo.apps.trash_bin.exceptions import (
    TrashIntegrityError,
    TrashNotImplementedError,
    TrashTaskInProgressError,
)
from kobo.apps.trash_bin.models.account import AccountTrash
from kobo.apps.trash_bin.models.attachment import AttachmentTrash
from kobo.apps.trash_bin.models.base import TrashPriority, TrashStatus
from kobo.apps.trash_bin.models.project import ProjectTrash
from kpi.models import Asset
from ..type_aliases import (
    DeletionCallback,
    TrashModel,
    TrashObject,
    TrashRecord,
)
from ..utils import temporarily_disconnect_signals


def get_log_type(related_model):
    log_type_map = {
        'user': AuditType.USER_MANAGEMENT,
        'attachment': AuditType.ATTACHMENT_MANAGEMENT,
    }

    return log_type_map.get(
        related_model._meta.model_name, AuditType.ASSET_MANAGEMENT
    )


@transaction.atomic
def move_to_trash(
    request_author: settings.AUTH_USER_MODEL,
    objects_list: list[TrashObject],
    grace_period: int,
    trash_type: str,
    retain_placeholder: bool = True,
    priority: TrashPriority = TrashPriority.USER,
    empty_now: bool = False,
) -> tuple[QuerySet, int]:
    """
    Move the objects listed in `objects_list` to trash.

    Each entry in `objects_list` must be a dictionary containing at least a `'pk'` key,
    along with any other keys that will be stored as attributes in `AuditLog.metadata`.

    The expected keys depend on the `trash_type`:
    - If `trash_type` is `'asset'`, each dictionary must include:
        - `'pk'`
        - `'asset_uid'`
        - `'asset_name'`
    - If `trash_type` is `'user'`, each dictionary must include:
        - `'pk'`
        - `'username'`
    - If `trash_type` is `'attachment'`, each dictionary must include:
        - `'pk'`
        - `'attachment_basename'`

    Projects, accounts, and attachments remain in trash for the retention set
    in Constance for their type (see `BaseTrash.scheduled_time`). After this
    period, the purgers delete them, unless `AUTO_EMPTY_TRASH_BIN` is off.
    `grace_period` is ignored: the purgers read the retention from Constance.
    With `empty_now`, the objects are due right away instead.

    `priority` is `SYSTEM` for objects that the system trashes on its own, such
    as attachments over a storage limit: the purgers delete them after the
    objects that people trashed.

    If `retain_placeholder` is True, a `kobo_auth.User` instance with the same
    primary key and username is retained while all other associated data is deleted.
    """

    trash_model, fk_field_name, related_model, unique_identifier = _get_settings(
        trash_type
    )

    if not retain_placeholder:
        # Total deletion, without retaining any placeholder, supersedes
        # existing requests to retain placeholders. Delete those requests
        obj_ids = [obj_dict['pk'] for obj_dict in objects_list]
        allowed_statuses = [TrashStatus.PENDING, TrashStatus.FAILED]
        trash_model.objects.filter(
            status__in=allowed_statuses,
            retain_placeholder=True,
            **{f'{fk_field_name:}__in': obj_ids},
        ).delete()

    trash_objects = []

    for obj_dict in objects_list:
        trash_objects.append(
            trash_model(
                request_author=request_author,
                metadata=_remove_keys_from_dict(obj_dict),
                retain_placeholder=retain_placeholder,
                priority=priority,
                empty_now=empty_now,
                **{fk_field_name: obj_dict['pk']},
            )
        )

    try:
        trash_model.objects.bulk_create(trash_objects)
    except IntegrityError:
        raise TrashIntegrityError

    _build_log_entries(objects_list, request_author, related_model, trash_type)

    # Last, after every write on the KPI database. Attachments and projects are
    # toggled in their own transaction on the KoboCAT database, which commits
    # on its own, before this one: if anything above failed after it, the
    # objects would stay trashed, with their storage subtracted, but without
    # trash entries. Here, a KoboCAT failure rolls back the KPI writes too.
    updated_items, update_count = trash_model.toggle_statuses(
        [obj_dict[unique_identifier] for obj_dict in objects_list], active=False
    )
    return updated_items, update_count


def process_deletion(
    model: TrashModel,
    object_id: int,
    deletion_callback: DeletionCallback,
    force: bool = False,
    pre_deletion_callback: Optional[DeletionCallback] = None,
) -> tuple[TrashRecord, bool]:
    """
    Executes the generic deletion workflow for a trashed object.

    This function retrieves the trashed object from the specified model and applies a
    standard deletion process, including optional pre-deletion validation and a final
    deletion callback. It also handles status updates and prevents concurrent deletions
    unless forced.

    Returns a tuple containing the deleted trash object instance and a boolean
    indicating whether the deletion was successful.
    """

    # Restarts force the deletion, so only this lock stops two workers running
    # it at once
    lock_key = f'trash_bin_deletion:{model._meta.model_name}:{object_id}'
    if not cache.add(lock_key, True, timeout=settings.TRASH_BIN_DELETION_LOCK_TTL):
        return model.objects.get(pk=object_id), False

    try:
        with transaction.atomic():
            object_trash = model.objects.select_for_update().get(pk=object_id)
            if not force and object_trash.status == TrashStatus.IN_PROGRESS:
                return object_trash, False

            if pre_deletion_callback:
                pre_deletion_callback(object_trash)

            object_trash.status = TrashStatus.IN_PROGRESS
            object_trash.metadata['failure_error'] = ''
            if not force:
                # `task_restarter` always forces the deletion, therefore this run
                # has been requested by Celery beat or by a superuser from the
                # admin interface: give the object a brand new restart budget
                object_trash.metadata.pop('retryable_failure_count', None)
            object_trash.save(update_fields=['metadata', 'status', 'date_modified'])

        deletion_callback(object_trash)
    finally:
        cache.delete(lock_key)

    # A legacy `PeriodicTask` that is still attached to the object is left in
    # place: deleting it would make Celery Beat reload its whole schedule. The
    # long-running migration that removes trash `PeriodicTask`s deletes it.
    return object_trash, True


@transaction.atomic()
def put_back(
    request_author: settings.AUTH_USER_MODEL,
    objects_list: list[TrashObject],
    trash_type: str
) -> tuple[QuerySet, int]:
    """
    Remove related objects from trash.

    `objects_list` must be a list of dictionaries, each containing at least a 'pk' key,
    along with any other keys that will be stored as attributes in `AuditLog.metadata`.

    The expected keys depend on the `trash_type`:
    - If `trash_type` is `'asset'`, each dictionary must include:
        - `'pk'`
        - `'asset_uid'`
        - `'asset_name'`
    - If `trash_type` is `'user'`, each dictionary must include:
        - `'pk'`
        - `'username'`
    - If `trash_type` is `'attachment'`, each dictionary must include:
        - `'pk'`
        - `'attachment_basename'`
        - `'attachment_uid'`

    Raise `TrashTaskInProgressError`, and put nothing back, when any of the
    objects is not in trash anymore, or when its purge has started or failed.
    """

    trash_model, fk_field_name, related_model, unique_identifier = _get_settings(
        trash_type
    )

    obj_ids = [obj_dict['pk'] for obj_dict in objects_list]
    with transaction.atomic():
        # Waits for a purger that holds some of the records until its chunk
        # commits or rolls back. A record that is not pending anymore is started
        # or failed: some of its data may be gone already
        records = list(
            trash_model.objects.select_for_update()
            .filter(**{f'{fk_field_name}__in': obj_ids})
            .only('pk', 'status', 'periodic_task_id')
        )
        if len(records) != len(obj_ids) or any(
            record.status != TrashStatus.PENDING for record in records
        ):
            raise TrashTaskInProgressError

        trash_model.objects.filter(pk__in=[record.pk for record in records]).delete()

        log_type = get_log_type(related_model)

        AuditLog.objects.bulk_create(
            [
                AuditLog(
                    app_label=related_model._meta.app_label,
                    model_name=related_model._meta.model_name,
                    object_id=obj_dict['pk'],
                    user=request_author,
                    user_uid=request_author.extra_details.uid,
                    action=AuditAction.PUT_BACK,
                    metadata=_remove_keys_from_dict(obj_dict),
                    log_type=log_type,
                )
                for obj_dict in objects_list
            ]
        )

        with temporarily_disconnect_signals(delete=True):
            PeriodicTask.objects.only('pk').filter(
                pk__in=[record.periodic_task_id for record in records]
            ).delete()

        # Last, for the same reason as in `move_to_trash()`. In particular,
        # `TrashTaskInProgressError` above must be raised before the objects are
        # restored on the KoboCAT database: otherwise they would be restored,
        # with their storage added back, while their trash entries stay and
        # still get them deleted.
        updated_items, update_count = trash_model.toggle_statuses(
            [obj_dict[unique_identifier] for obj_dict in objects_list], active=True
        )
    return updated_items, update_count


def is_retryable_failure(error: str) -> bool:
    """
    Return True if `error` was caused by the infrastructure and not by the data
    being deleted which makes the failed task worth restarting automatically

    Kept case-insensitive to mirror the query run by `task_restarter`
    """
    error = error.lower()
    return any(pattern.lower() in error for pattern in RETRYABLE_FAILURE_PATTERNS)


def is_time_limit_failure(error: str) -> bool:
    """
    Return True if `error` means the object was too big to be deleted within the
    time Celery gives a task, which is worth restarting without counting it
    """
    error = error.lower()
    return any(pattern.lower() in error for pattern in TIME_LIMIT_FAILURE_PATTERNS)


def trash_bin_task_failure(model: TrashModel, **kwargs):
    exception = kwargs['exception']
    obj_trash_id = kwargs['args'][0]
    with transaction.atomic():
        obj_trash = model.objects.select_for_update().get(pk=obj_trash_id)

        error = _format_failure_error(exception)
        obj_trash.metadata['failure_error'] = error

        # Transient failures (OOM kill, MongoDB unreachable, deadlock, Celery
        # time limits) are left in progress, so that `task_restarter` grabs them
        # like any other task whose worker died
        obj_trash.status = TrashStatus.FAILED
        if is_time_limit_failure(error):
            obj_trash.status = TrashStatus.IN_PROGRESS
        elif is_retryable_failure(error):
            restart_count = (obj_trash.metadata.get('retryable_failure_count') or 0) + 1
            obj_trash.metadata['retryable_failure_count'] = restart_count
            if restart_count <= settings.TRASH_BIN_MAX_AUTO_RESTARTS:
                obj_trash.status = TrashStatus.IN_PROGRESS

        obj_trash.save(update_fields=['status', 'metadata', 'date_modified'])


def trash_bin_task_retry(model: TrashModel, **kwargs):
    obj_trash_id = kwargs['request'].get('args')[0]
    with transaction.atomic():
        obj_trash = model.objects.select_for_update().get(pk=obj_trash_id)
        error = _format_failure_error(kwargs['reason'])
        obj_trash.metadata['failure_error'] = error
        obj_trash.status = TrashStatus.RETRY
        obj_trash.save(update_fields=['status', 'metadata', 'date_modified'])


def _build_log_entries(obj_dicts, request_author, related_model, trash_type):
    audit_logs = []
    project_history_logs = []

    for obj_dict in obj_dicts:
        if trash_type == 'attachment':
            project_history_logs.append(
                ProjectHistoryLog(
                    object_id=obj_dict['asset_id'],
                    user=request_author,
                    user_uid=request_author.extra_details.uid,
                    action=AuditAction.IN_TRASH,
                    metadata=_remove_keys_from_dict(obj_dict, keys=('pk', 'asset_id')),
                )
            )
        else:
            audit_logs.append(
                AuditLog(
                    app_label=related_model._meta.app_label,
                    model_name=related_model._meta.model_name,
                    object_id=obj_dict['pk'],
                    user=request_author,
                    user_uid=request_author.extra_details.uid,
                    action=AuditAction.IN_TRASH,
                    metadata=_remove_keys_from_dict(obj_dict),
                    log_type=get_log_type(related_model),
                )
            )

    if audit_logs:
        AuditLog.objects.bulk_create(audit_logs)
    if project_history_logs:
        ProjectHistoryLog.objects.bulk_create(project_history_logs)


def _format_failure_error(exception: Exception | str) -> str:
    """
    Argless exceptions (e.g. a bare `TrashTaskInProgressError`) stringify to
    an empty string; fall back to `repr()` so `failure_error` is never empty
    """
    return str(exception) or repr(exception)


def _get_settings(trash_type: str) -> tuple:
    if trash_type == 'asset':
        return ProjectTrash, 'asset_id', Asset, 'asset_uid'

    if trash_type == 'user':
        return AccountTrash, 'user_id', get_user_model(), 'pk'

    if trash_type == 'attachment':
        return AttachmentTrash, 'attachment_id', Attachment, 'attachment_uid'

    raise TrashNotImplementedError


def _remove_keys_from_dict(trashed_object: dict, keys: Iterable[str] = ('pk',)) -> dict:
    """
    Remove `pk` key from `trash_object`
    """
    dict_copy = deepcopy(trashed_object)
    for key in keys:
        dict_copy.pop(key, None)
    return dict_copy

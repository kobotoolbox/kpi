from django.conf import settings
from django.db.models import Q
from django.db.models.fields.json import KeyTextTransform

from kobo.apps.trash_bin.models.account import AccountTrash
from kobo.apps.trash_bin.models.attachment import AttachmentTrash
from kobo.apps.trash_bin.models.base import TrashStatus
from kobo.apps.trash_bin.models.project import ProjectTrash
from kpi.utils.log import logging

CHUNK_SIZE = settings.LONG_RUNNING_MIGRATION_BATCH_SIZE


def run():
    """
    Prepare the trash records that existed before the purgers.

    Deletions that are in progress or waiting for a retry become `started`, so
    that the purgers pick them up. Failed records keep their error in
    `metadata['failure_error']`, which the admin shows, and get a copy of it in
    `last_error`.

    Every query filters on the status, which is indexed, so that the large
    attachment trash table is not read in full.
    """

    unfinished = Q(status__in=[TrashStatus.IN_PROGRESS, TrashStatus.RETRY])
    failed_with_error = Q(
        status=TrashStatus.FAILED,
        metadata__has_key='failure_error',
        last_error__isnull=True,
    ) & ~Q(metadata__failure_error='')

    for model in (AccountTrash, ProjectTrash, AttachmentTrash):
        started = _update_in_batches(model, unfinished, status=TrashStatus.STARTED)
        copied = _update_in_batches(
            model,
            failed_with_error,
            last_error=KeyTextTransform('failure_error', 'metadata'),
        )
        logging.info(
            f'[LRM 0036] {model.__name__}: {started} records started, '
            f'{copied} errors copied'
        )


def _update_in_batches(model, condition: Q, **values) -> int:
    """
    Update the records of `model` that match `condition` with `values`, in
    batches by primary key, and return how many were updated.
    """

    updated = 0
    last_pk = 0
    while True:
        batch = list(
            model.objects.filter(condition, pk__gt=last_pk)
            .order_by('pk')
            .values_list('pk', flat=True)[:CHUNK_SIZE]
        )
        if not batch:
            break

        last_pk = batch[-1]
        # Checked again, so that a record that a purger or a superuser changed
        # in the meantime keeps its newer state
        updated += model.objects.filter(condition, pk__in=batch).update(**values)

    return updated

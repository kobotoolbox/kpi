from django.conf import settings

from kobo.celery import celery_app
from ..utils.purger import count_free_purger_slots, purger_slot, run_purger


@celery_app.task(
    queue='kpi_low_priority_queue',
    soft_time_limit=settings.TRASH_BIN_PURGER_SOFT_TIME_LIMIT,
    time_limit=settings.TRASH_BIN_PURGER_TIME_LIMIT,
)
def purge_trash():
    """
    Take a free purger slot, then empty the trash bin one chunk at a time
    within the time budget of a purger.

    Do nothing when all purger slots are taken.
    """

    with purger_slot() as slot_index:
        if slot_index is not None:
            run_purger(slot_index)


@celery_app.task
def start_purgers():
    """
    Send one purger per free purger slot.

    Each message expires before the next run of this task, so that messages
    cannot pile up when no worker is free.
    """

    for _ in range(count_free_purger_slots()):
        purge_trash.apply_async(expires=settings.TRASH_BIN_PURGER_MESSAGE_EXPIRY)

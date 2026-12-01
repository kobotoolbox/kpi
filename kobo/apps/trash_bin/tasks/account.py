from kobo.celery import celery_app


@celery_app.task(queue='kpi_low_priority_queue')
def empty_account(account_trash_id: int, force: bool = False):
    """
    Do nothing.

    Kept for one release, so that the messages that are still in the queues
    do not fail. The purgers delete the trashed accounts.
    """

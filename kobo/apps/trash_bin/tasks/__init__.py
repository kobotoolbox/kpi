from kobo.celery import celery_app

# Celery only imports this package, so it registers the tasks of the modules
# that are imported here. The trash admin imports them from here too
from .account import empty_account  # noqa: F401
from .attachment import empty_attachment  # noqa: F401
from .project import empty_project  # noqa: F401
from .purger import purge_trash, start_purgers  # noqa: F401


@celery_app.task
def garbage_collector():
    """
    Do nothing.

    Kept for one release, so that the messages that are still in the queues
    do not fail. The purgers delete trashed objects, and the long-running
    migration that removes trash `PeriodicTask`s deletes the remaining ones.
    """


@celery_app.task
def task_restarter():
    """
    Do nothing.

    Kept for one release, so that the messages that are still in the queues
    do not fail. The purgers delete trashed objects, and pick up the ones that
    a stopped purge has left behind.
    """

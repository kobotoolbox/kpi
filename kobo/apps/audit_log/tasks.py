from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from more_itertools import chunked

from kobo.apps.audit_log.models import (
    AuditLog,
)
from kobo.celery import celery_app
from kpi.models.import_export_task import (
    AccessLogExportTask,
    ProjectHistoryLogExportTask,
)
from kpi.utils.export_cleanup import delete_expired_exports
from kpi.utils.log import logging


@celery_app.task()
def batch_delete_audit_logs_by_id(ids):
    logs = AuditLog.objects.filter(id__in=ids)
    count, _ = logs.delete()
    logging.info(f'Deleted {count} audit logs from database')


@celery_app.task()
def enqueue_logs_for_deletion():
    """
    Delete all audit logs older than the configured retention window

    Ids are batched into multiple tasks.
    """
    log_lifespan = settings.AUDIT_LOG_LIFESPAN
    expiration_date = timezone.now() - timedelta(
        days=log_lifespan
    )

    expired_logs = (
        AuditLog.objects.filter(date_created__lt=expiration_date)
        .values_list('id', flat=True)
        .iterator()
    )
    for id_batch in chunked(
        expired_logs, settings.LOG_DELETION_BATCH_SIZE
    ):
        # queue up a new task for each batch of expired ids
        batch_delete_audit_logs_by_id.delay(ids=id_batch)


@celery_app.task
def cleanup_access_log_exports(**kwargs):
    """
    Task to clean up export tasks created by access logs that are older
    than `EXPORT_RETENTION`, excluding those that are still processing
    """
    delete_expired_exports(AccessLogExportTask)


@celery_app.task
def cleanup_project_history_log_exports(**kwargs):
    """
    Task to clean up export tasks created by project history logs that are older
    than `EXPORT_RETENTION`, excluding those that are still processing
    """
    delete_expired_exports(ProjectHistoryLogExportTask)

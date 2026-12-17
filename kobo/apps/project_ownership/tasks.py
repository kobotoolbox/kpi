import itertools
from collections import defaultdict
from datetime import timedelta

from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from celery.signals import task_failure, task_retry
from constance import config
from django.apps import apps
from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as t

from kobo.apps.project_ownership.models.invite import InviteType
from kobo.celery import celery_app
from kpi.exceptions import MailerError
from kpi.utils.log import logging
from kpi.utils.mailer import EmailMessage, Mailer
from .exceptions import AsyncTaskException, TransferStillPendingException
from .models.choices import (
    InviteStatusChoices,
    TransferStatusChoices,
    TransferStatusErrorLevelChoices,
    TransferStatusTypeChoices,
)
from .utils import move_attachments, move_media_files, rewrite_mongo_userform_id


@celery_app.task(
    autoretry_for=(
        SoftTimeLimitExceeded,
        TimeLimitExceeded,
        TransferStillPendingException,
    ),
    max_retries=5,
    retry_backoff=60,
    retry_jitter=False,
    queue='kpi_low_priority_queue',
    soft_time_limit=settings.CELERY_LONG_RUNNING_TASK_SOFT_TIME_LIMIT,
    time_limit=settings.CELERY_LONG_RUNNING_TASK_TIME_LIMIT,
)
def async_task(transfer_id: int, async_task_type: str):
    # Avoid circular import
    Transfer = apps.get_model('project_ownership', 'Transfer')  # noqa
    TransferStatus = apps.get_model('project_ownership', 'TransferStatus')  # noqa

    transfer = Transfer.objects.get(pk=transfer_id)

    if transfer.status == TransferStatusChoices.PENDING:
        # Sometimes, a race condition occurs: the Celery task starts, but
        # `transfer.status` has not been updated fast enough.
        # Raise an exception which allows retry.
        raise TransferStillPendingException

    if transfer.status != TransferStatusChoices.IN_PROGRESS:
        raise AsyncTaskException(f'`{transfer}` is not in progress: {transfer.status}')

    TransferStatus.update_status(
        transfer_id=transfer_id,
        status=TransferStatusChoices.IN_PROGRESS,
        status_type=async_task_type,
    )
    if async_task_type == TransferStatusTypeChoices.ATTACHMENTS:
        move_attachments(transfer)
    elif async_task_type == TransferStatusTypeChoices.MEDIA_FILES:
        move_media_files(transfer)
    elif async_task_type == TransferStatusTypeChoices.SUBMISSIONS:
        rewrite_mongo_userform_id(transfer)
        # Attachments cannot be moved before `_userform_id` is updated for
        # each submission
        async_task.delay(transfer_id, TransferStatusTypeChoices.ATTACHMENTS)
    else:
        raise NotImplementedError(f'`{async_task_type}` is not supported')


@task_failure.connect(sender=async_task)
def async_task_failure(sender=None, **kwargs):
    # Avoid circular import
    TransferStatus = apps.get_model('project_ownership', 'TransferStatus')  # noqa

    async_task_type = kwargs['args'][1]
    error = str(kwargs['exception'])
    transfer_id = kwargs['args'][0]

    if 'SIGKILL' in error:
        # We want the process to recover if it is killed
        TransferStatus.update_status(
            transfer_id=transfer_id,
            status=TransferStatusChoices.IN_PROGRESS,
            status_type=async_task_type,
            error=error,
        )
    else:
        TransferStatus.update_status(
            transfer_id=transfer_id,
            status=TransferStatusChoices.FAILED,
            status_type=async_task_type,
            error=error,
        )


@task_retry.connect(sender=async_task)
def async_task_retry(sender=None, **kwargs):
    # Log the retry reason without marking the status FAILED; flipping status
    # to FAILED cascades to `transfer.status = FAILED` and causes the retry
    # itself to abort in `async_task`.

    # Avoid circular import
    TransferStatus = apps.get_model('project_ownership', 'TransferStatus')  # noqa

    async_task_type = kwargs['request'].get('args')[1]
    error = str(kwargs['reason'])
    transfer_id = kwargs['request'].get('args')[0]

    transfer_status = TransferStatus.objects.filter(
        transfer_id=transfer_id, status_type=async_task_type
    ).first()
    if transfer_status and transfer_status.status != TransferStatusChoices.SUCCESS:
        TransferStatus._add_error(
            transfer_status,
            error,
            level=TransferStatusErrorLevelChoices.WARNING,
        )


@celery_app.task
def garbage_collector():
    """
    Delete obsolete invites (except failed one)
    """
    # Avoid circular import
    Invite = apps.get_model('project_ownership', 'Invite')  # noqa

    # Keep failed invites forever for debugging purpose.
    deletion_threshold = timezone.now() - timedelta(
        days=config.PROJECT_OWNERSHIP_INVITE_HISTORY_RETENTION
    )
    Invite.objects.filter(date_created__lte=deletion_threshold).exclude(
        status=InviteStatusChoices.FAILED
    ).delete()


@celery_app.task
def mark_as_expired():
    """
    Mark as expired any invites that were not accepted or declined after X days
    (X is configurable in Constance)
    """
    # Avoid circular import
    Invite = apps.get_model('project_ownership', 'Invite')  # noqa
    TransferStatus = apps.get_model('project_ownership', 'TransferStatus')  # noqa

    expiry_threshold = timezone.now() - timedelta(
        days=config.OWNERSHIP_TRANSFER_INVITE_EXPIRY
    )

    invites_to_update = []
    transfer_statuses_to_update = []
    for invite in Invite.objects.filter(
        date_created__lte=expiry_threshold,
        status=InviteStatusChoices.PENDING,
    ):
        invite.status = InviteStatusChoices.EXPIRED
        invites_to_update.append(invite)
        # Mark transfers as cancelled
        for transfer in invite.transfers.all():
            for transfer_status in transfer.statuses.all():
                transfer_status.status = TransferStatusChoices.CANCELLED
                transfer_statuses_to_update.append(transfer_status)

    if not invites_to_update:
        return

    # Notify senders
    TransferStatus.objects.bulk_update(transfer_statuses_to_update, fields=['status'])
    Invite.objects.bulk_update(invites_to_update, fields=['status'])
    email_messages = []

    for invite in invites_to_update:
        template_variables = {
            'username': invite.sender.username,
            'recipient': invite.recipient.username,
            'transfers': [
                {
                    'asset_uid': transfer.asset.uid,
                    'asset_name': transfer.asset.name,
                }
                for transfer in invite.transfers.all()
            ],
            'base_url': settings.KOBOFORM_URL,
        }
        email_messages.append(
            EmailMessage(
                to=invite.sender.email,
                subject=t('Invite has expired'),
                plain_text_content_or_template='emails/expired_invite.txt',
                template_variables=template_variables,
                html_content_or_template='emails/expired_invite.html',
                language=invite.sender.extra_details.data.get('last_ui_language')
            )
        )

    try:
        Mailer.send(email_messages)
    except MailerError as e:
        logging.warning(f'Failed to send expired invite emails: {e}')


@celery_app.task
def mark_as_failed():
    """
    Mark tasks as failed if they have been pending for too long.
    The threshold period is configurable in Constance (`PROJECT_OWNERSHIP_STUCK_THRESHOLD`).  # noqa: E501
    """

    # Avoid circular import
    TransferStatus = apps.get_model('project_ownership', 'TransferStatus')  # noqa
    stuck_threshold = timezone.now() - timedelta(
        minutes=config.PROJECT_OWNERSHIP_STUCK_THRESHOLD
    )

    for transfer_status in TransferStatus.objects.filter(
        date_created__lte=stuck_threshold,
        status=TransferStatusChoices.IN_PROGRESS,
    ).exclude(status_type=TransferStatusTypeChoices.GLOBAL):
        TransferStatus.update_status(
            transfer_id=transfer_status.transfer.pk,
            status=TransferStatusChoices.FAILED,
            status_type=transfer_status.status_type,
            error=(
                f'Task has been stuck for more than {stuck_threshold} minutes',
            )
        )


@celery_app.task
def send_email_to_admins(invite_uid: str):
    """
    Send failure reports to admins
    """
    admin_emails = config.PROJECT_OWNERSHIP_ADMIN_EMAIL.strip()
    if not admin_emails:
        return

    invite_url = settings.KOBOFORM_URL + reverse(
        'api_v2:project-ownership-invite-detail', args=(invite_uid,)
    )

    email_message = EmailMessage(
        to=admin_emails.split('\n'),
        subject=config.PROJECT_OWNERSHIP_ADMIN_EMAIL_SUBJECT.strip(),
        plain_text_content_or_template=(
            config.PROJECT_OWNERSHIP_ADMIN_EMAIL_BODY.replace(
                '##invite_url##', invite_url
            )
        ),
    )

    try:
        Mailer.send(email_message)
    except MailerError as e:
        logging.warning(f'Failed to send admin failure report email: {e}')


@celery_app.task
def task_restarter():
    """
    This task restarts previous tasks which have been stopped accidentally,
    e.g.: docker container/k8s pod restart or OOM killed.

    FIXME `ack_late=True` would have been a better (more reliable) option, i.e.:
        delegate to celery internal mechanism to restart tasks itself.
        Unfortunately, it does not seem to work as a parameter of @celery_app.task
        decorator (it is ignored), but as a global setting - which would have
        affected all celery tasks across the app.
    """
    # Avoid circular import
    TransferStatus = apps.get_model('project_ownership', 'TransferStatus')  # noqa
    Transfer = apps.get_model('project_ownership', 'Transfer')  # noqa

    resume_threshold = timezone.now() - timedelta(
        minutes=config.PROJECT_OWNERSHIP_RESUME_THRESHOLD
    )
    stuck_threshold = timezone.now() - timedelta(
        minutes=config.PROJECT_OWNERSHIP_STUCK_THRESHOLD
    )

    tasks_by_transfer = defaultdict(list)
    full_transfer_pks = set()
    # Restart tasks that were stopped unintentionally after the transfer started
    # PENDING tasks were never started so don't consider them "stuck" even if they are
    # very old

    stopped_in_progress_tasks = Q(
        date_modified__lte=resume_threshold,
        date_created__gt=stuck_threshold,
        status=TransferStatusChoices.IN_PROGRESS,
    ) & ~Q(status_type=TransferStatusTypeChoices.GLOBAL)

    excluded_pending_user_ownership_invites = Q(
        transfer__invite__invite_type=InviteType.USER_OWNERSHIP_TRANSFER,
        transfer__invite__status=InviteStatusChoices.PENDING,
    )

    completed_submissions = TransferStatus.objects.filter(
        transfer_id=OuterRef('transfer_id'),
        status_type=TransferStatusTypeChoices.SUBMISSIONS,
        status=TransferStatusChoices.SUCCESS,
        date_modified__lte=resume_threshold,
    )
    in_progress_global = TransferStatus.objects.filter(
        transfer_id=OuterRef('transfer_id'),
        status_type=TransferStatusTypeChoices.GLOBAL,
        status=TransferStatusChoices.IN_PROGRESS,
    )

    # Don't start pending attachment tasks while submissions are still running;
    # once submissions has succeeded (and past `resume_threshold` so we don't
    # double-queue a freshly handed-off task), restart dropped attachment tasks.
    still_pending_tasks = (
        Q(
            status=TransferStatusChoices.PENDING,
            date_modified__lte=resume_threshold,
        )
        & ~Q(status_type=TransferStatusTypeChoices.ATTACHMENTS)  # noqa
        & ~excluded_pending_user_ownership_invites  # noqa
    )
    still_pending_attachments = (
        Q(
            status=TransferStatusChoices.PENDING,
            status_type=TransferStatusTypeChoices.ATTACHMENTS,
        )
        & Q(Exists(completed_submissions))
        & Q(Exists(in_progress_global))
        & ~excluded_pending_user_ownership_invites
    )

    queryset = TransferStatus.objects.filter(
        stopped_in_progress_tasks | still_pending_tasks | still_pending_attachments
    ).order_by('date_modified')

    for transfer_status in queryset:
        transfer_id = transfer_status.transfer_id
        if transfer_status.status_type == TransferStatusTypeChoices.GLOBAL:
            full_transfer_pks.add(transfer_id)
            # remove individual task restarts, if any
            tasks_by_transfer.pop(transfer_id, None)
        else:
            # if we know we'll need to transfer the whole project
            # don't bother adding individual task restarts
            if transfer_id in full_transfer_pks:
                continue
            tasks_by_transfer[transfer_id].append(transfer_status.status_type)

    full_transfer_pks = list(full_transfer_pks)
    transfers_to_restart = (
        Transfer.objects.defer('asset__content')
        .filter(pk__in=full_transfer_pks[:settings.MAX_RESTARTED_TRANSFERS])
        .select_related('invite', 'invite__sender', 'invite__recipient', 'asset')
    )

    # transform {'transfer_pk': ['attachments', 'media_files']...}
    # to [(pk, 'attachments'), (pk, 'media_files')]
    all_tasks_to_restart = [
        [(pk, status_type) for status_type in tasks_by_transfer[pk]]
        for pk in tasks_by_transfer
    ]
    all_tasks_to_restart = list(
        itertools.chain(*all_tasks_to_restart)
    )[:settings.MAX_RESTARTED_TASKS]

    if all_tasks_to_restart:
        logging.info(
            'Restarting %d project ownership async task(s): %s',
            len(all_tasks_to_restart),
            all_tasks_to_restart,
        )
    for transfer_id, status_type in all_tasks_to_restart:
        async_task.delay(transfer_id, status_type)
    if full_transfer_pks:
        restarted_pks = full_transfer_pks[: settings.MAX_RESTARTED_TRANSFERS]
        logging.info(
            'Restarting %d pending project ownership transfer(s): %s',
            len(restarted_pks),
            restarted_pks,
        )
    for transfer in transfers_to_restart:
        transfer.transfer_project()

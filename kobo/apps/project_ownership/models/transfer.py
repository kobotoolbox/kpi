from __future__ import annotations

from datetime import timedelta
from typing import Optional, Union

from constance import config
from django.conf import settings
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop as t

from kobo.apps.help.models import InAppMessage, InAppMessageUsers, MessageType
from kobo.apps.openrosa.apps.logger.models import XForm
from kobo.apps.organizations.utils import get_real_owner
from kobo.celery import celery_app
from kpi.constants import PERM_MANAGE_ASSET
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from kpi.exceptions import InvalidXFormException, MissingXFormException
from kpi.fields import KpiUidField
from kpi.models import Asset, AssetUserPartialPermission, ObjectPermission
from kpi.models.abstract_models import AbstractTimeStampedModel
from kpi.utils.log import logging
from ..exceptions import TransferAlreadyProcessedException
from ..tasks import async_task, send_email_to_admins
from ..utils import _recover_moved_file, get_target_folder
from .choices import (
    InviteStatusChoices,
    TransferStatusChoices,
    TransferStatusErrorLevelChoices,
    TransferStatusTypeChoices,
)
from .invite import Invite, InviteType, OrgMembershipAutoInvite


class Transfer(AbstractTimeStampedModel):

    uid = KpiUidField(uid_prefix='pot')
    asset = models.ForeignKey(
        'kpi.Asset',
        related_name='transfers',
        on_delete=models.CASCADE,
    )
    invite = models.ForeignKey(
        Invite,
        related_name='transfers',
        on_delete=models.CASCADE,
    )
    # The `invite_type` field is **always** copied from the `Invite` model during the
    # save process to eliminate the need to load the related `Invite` model solely to
    # determine its type.
    # This optimization allows directly resolving the appropriate model with
    # `get_invite_model()`.
    invite_type = models.CharField(
        choices=InviteType.choices,
        default=InviteType.USER_OWNERSHIP_TRANSFER,
        max_length=30,
    )

    class Meta:
        verbose_name = 'transfer'

    def __str__(self) -> str:
        return (
            f'{self.asset}: '
            f'{self.invite.sender.username} -> '
            f'{self.invite.recipient.username}'
        )

    def get_invite_model(self) -> Invite | OrgMembershipAutoInvite:
        if self.invite_type == InviteType.USER_OWNERSHIP_TRANSFER:
            return Invite
        if self.invite_type == InviteType.ORG_MEMBERSHIP:
            return OrgMembershipAutoInvite

        raise NotImplementedError

    def save(self, *args, **kwargs):

        is_new = self.pk is None
        self.invite_type = self.invite.invite_type
        super().save(*args, **kwargs)

        if is_new:
            self._init_statuses()

    @property
    def status(self):
        return self.statuses.get(
            status_type=TransferStatusTypeChoices.GLOBAL
        ).status

    @status.setter
    def status(self, value: Union[str, tuple[str]]):
        with transaction.atomic():
            global_status = self.statuses.select_for_update().get(
                status_type=TransferStatusTypeChoices.GLOBAL
            )
            if isinstance(value, tuple):
                global_status.status = value[0]
                TransferStatus._add_error(global_status, error=value[1])
            else:
                global_status.status = value

            global_status.save()

            self.save(update_fields=['date_modified'])
            self._update_invite_status()

    def transfer_project(self):
        new_owner = get_real_owner(self.invite.recipient)
        # Keep the GLOBAL `PENDING -> IN_PROGRESS` transition inside the same
        # transaction as ownership reassignment so a hard worker kill rolls
        # back both instead of leaving `asset.owner` unchanged with `GLOBAL`
        # stuck in `IN_PROGRESS`.
        success = False
        already_processed = False
        failed_recorded = False
        missing_xform_error = None
        try:
            with transaction.atomic():
                global_status = self.statuses.select_for_update().get(
                    status_type=TransferStatusTypeChoices.GLOBAL
                )
                if global_status.status != TransferStatusChoices.PENDING:
                    already_processed = True
                    raise TransferAlreadyProcessedException()

                self.status = TransferStatusChoices.IN_PROGRESS

                if not self.asset.has_deployment:
                    _rewrite_mongo = False
                    self._reassign_project_permissions(update_deployment=False)
                    self._sent_in_app_messages()
                    # Draft projects do not have submissions or attachments to
                    # sync, set them to success right away
                    status_types = [
                        TransferStatusTypeChoices.SUBMISSIONS,
                        TransferStatusTypeChoices.ATTACHMENTS,
                    ]
                    self.statuses.filter(status_type__in=status_types).update(
                        status=TransferStatusChoices.SUCCESS
                    )
                    # Update `is_excluded_from_projects_list` flag
                    self._update_project_exclusion_flag()
                else:
                    _rewrite_mongo = True
                    with kc_transaction_atomic():
                        deployment = self.asset.deployment
                        try:
                            xform = deployment.xform
                        except InvalidXFormException:
                            xform = self._recover_reassigned_xform(
                                deployment, new_owner
                            )
                        except MissingXFormException:
                            xform = None

                        if xform is None:
                            id_string = deployment.xform_id_string
                            missing_xform_error = (
                                f'Project `{self.asset.uid}` could not be '
                                f'transferred because XForm `{id_string}` '
                                'does not exist.'
                            )
                        else:
                            with deployment.suspend_submissions():
                                old_id_string = None
                                if xform.id_string != deployment.xform_id_string:
                                    # KoboCAT already reset `id_string` before
                                    # KPI rolled back; re-sync KPI's metadata.
                                    old_id_string = deployment.xform_id_string
                                    backend_response = deployment.backend_response
                                    backend_response['previous_id_string'] = (
                                        old_id_string
                                    )
                                    backend_response['id_string'] = xform.id_string
                                    deployment.store_data(
                                        {'backend_response': backend_response}
                                    )
                                elif (
                                    XForm.objects.filter(
                                        id_string=xform.id_string,
                                        user_id=new_owner.pk,
                                    )
                                    .exclude(pk=xform.pk)
                                    .exists()
                                ):
                                    old_id_string = xform.id_string
                                    deployment.reset_backend_response_id_string()

                                # Update counters
                                deployment.transfer_counters_ownership(new_owner)
                                previous_owner_username = self.asset.owner.username
                                self._reassign_project_permissions(
                                    update_deployment=True
                                )

                            self._sent_in_app_messages()
                            # Redis is not transactional: keep this last in the
                            # KoboCAT transaction (committed first) so that a Redis
                            # failure rolls back both databases.
                            deployment.transfer_enketo_links(
                                previous_owner_username, old_id_string
                            )

                    if missing_xform_error:
                        self.status = (
                            TransferStatusChoices.FAILED,
                            missing_xform_error,
                        )
                        success = True
                        return

                    # Update `is_excluded_from_projects_list` flag
                    self._update_project_exclusion_flag()

                success = True
        except TransferAlreadyProcessedException:
            already_processed = True
            raise
        except Exception as e:
            logging.exception(
                f'Error occurred while processing transfer {self.pk} '
                f'(asset {self.asset.uid}): {e}'
            )
            self.status = (
                TransferStatusChoices.FAILED,
                f'Error occurred while processing transfer: '
                f'{type(e).__name__}: {e}',
            )
            failed_recorded = True
            raise
        finally:
            if not success and not already_processed and not failed_recorded:
                self.status = (
                    TransferStatusChoices.FAILED,
                    'Error occurred while processing transfer',
                )

        # Registered outside `try/except` so a broker error while publishing
        # async jobs does not mark an already-committed transfer `FAILED`,
        # allowing `task_restarter` to pick up any unpublished `PENDING` jobs.
        transaction.on_commit(lambda: self._start_async_jobs(_rewrite_mongo))

    def _init_statuses(self):
        TransferStatus.objects.bulk_create(
            [
                TransferStatus(transfer=self, status_type=type_)
                for type_ in TransferStatusTypeChoices.values
            ],
            ignore_conflicts=True,
        )

    def _reassign_project_permissions(self, update_deployment: bool = False):
        new_owner = get_real_owner(self.invite.recipient)

        # Delete existing new owner's permissions on the project if any
        self.asset.permissions.filter(user=new_owner).delete()
        # Delete every partial permission related to new owner just in case
        AssetUserPartialPermission.objects.filter(
            user=new_owner, asset=self.asset
        ).delete()
        old_owner = self.asset.owner
        self.asset.owner = new_owner

        if update_deployment:
            owner_perms = [
                p.permission.codename
                for p in self.asset.permissions.filter(user=old_owner)
            ]
            # Add calculated permissions in case some of them match KC owner's
            # permissions
            owner_perms += list(Asset.CALCULATED_PERMISSIONS)
            xform = self.asset.deployment.xform
            xform.user_id = new_owner.pk
            if not (xform.xls.name or '').startswith(f'{new_owner.username}/') and (
                target_folder := get_target_folder(
                    old_owner.username, new_owner.username, xform.xls.name
                )
            ):
                old_xls_path = xform.xls.name
                if not xform.xls.move(target_folder):
                    _recover_moved_file(xform.xls, target_folder, old_xls_path)

            xform.save(update_fields=['user_id', 'xls'])
            backend_response = self.asset.deployment.backend_response
            backend_response['owner'] = new_owner.username
            self.asset.deployment.store_data(
               {'backend_response': backend_response}
            )

        self.asset.update_search_field(
            owner_username=new_owner.username,
            organization_name=new_owner.organization.name,
        )

        self.asset.save(
            update_fields=['owner', '_deployment_data', 'search_field'],
            adjust_content=False,
        )
        self.asset.assign_perm(
            self.invite.sender, PERM_MANAGE_ASSET
        )
        # If the new owner differs from the user who accepted the invite,
        # let's give them 'manage_asset' permission as well.
        if new_owner != self.invite.recipient:
            self.asset.assign_perm(
                self.invite.recipient, PERM_MANAGE_ASSET
            )

    def _recover_reassigned_xform(self, deployment, new_owner):
        """
        Return the KoboCAT XForm if a previous attempt committed the KoboCAT
        transaction before the outer KPI transaction rolled back.
        """

        form_id = deployment.backend_response.get('formid')
        if not form_id:
            return None

        xform = (
            XForm.all_objects.filter(pk=form_id, user_id=new_owner.pk)
            .defer('xml', 'json')
            .select_related('user')
            .first()
        )
        if not xform:
            return None

        if xform.id_string not in (deployment.xform_id_string, self.asset.uid):
            return None

        deployment._xform = xform
        logging.info(
            f'Recovered already-reassigned KoboCAT XForm {xform.pk} '
            f'for transfer {self.pk} (asset {self.asset.uid}).'
        )
        return xform

    def _sent_in_app_messages(self):

        # Use translatable strings here to let Transifex detect them but …
        title = t('Project ownership transferred')
        snippet = t(
            'Please note that the ownership of the project **##project_name##** '
            'has been transferred from **##previous_owner##** to **##new_owner##**.'
        )
        body = t(
            'Dear ##username##,\n\n'
            'Please note that the ownership of the project **##project_name##** '
            'has been transferred from **##previous_owner##** to **##new_owner##**.\n\n'
            'Note: You will continue to have the same project permissions until '
            'they are changed.'
        )

        exclusions = [
            settings.ANONYMOUS_USER_ID,
            self.invite.sender.pk,
            self.invite.recipient.pk,
        ]

        message_recipient_ids = (
            ObjectPermission.objects.filter(asset_id=self.asset_id)
            .exclude(user_id__in=exclusions)
            .values_list('user_id', flat=True)
        )

        if len(message_recipient_ids):
            transfer_identifier = (
                f'{Transfer._meta.app_label}.{Transfer._meta.model_name}'
            )
            in_app_message = InAppMessage.objects.create(
                #  … save raw strings into DB to let them be translated in
                # the users' language in the API response, i.e. when front end
                # exposes the message in the UI.
                title=title,
                snippet=snippet,
                body=body,
                published=True,
                valid_from=timezone.now(),
                valid_until=timezone.now()
                + timedelta(days=config.PROJECT_OWNERSHIP_IN_APP_MESSAGES_EXPIRY),
                last_editor=self.invite.sender,
                generic_related_objects={transfer_identifier: self.pk},
                message_type=MessageType.TRANSFER,
            )

            InAppMessageUsers.objects.bulk_create(
                [
                    InAppMessageUsers(user_id=user_id, in_app_message=in_app_message)
                    for user_id in message_recipient_ids
                ]
            )

    def _start_async_jobs(self, rewrite_mongo: bool = True):
        # Move submissions, media files and attachments in background
        # tasks because it can take a while to complete on big projects
        if rewrite_mongo:
            # 1) Rewrite `_userform_id` in MongoDB
            async_task.delay(self.pk, TransferStatusTypeChoices.SUBMISSIONS)

        # 2) Move media files to new owner's home directory
        async_task.delay(self.pk, TransferStatusTypeChoices.MEDIA_FILES)

    def _update_invite_status(self):
        """
        Update the status of the invite based on the status of each transfer

        This method must be called within a transaction because of the lock
        acquired the object row (with `select_for_update`)
        """
        invite = (
            self.get_invite_model().objects.select_for_update().get(pk=self.invite_id)
        )
        previous_status = invite.status
        is_complete = True
        has_active_transfers = False
        has_failed = False

        # One of the transfers has begun, mark the invite as `in_progress`
        if invite.status == InviteStatusChoices.PENDING:
            invite.status = InviteStatusChoices.IN_PROGRESS

        for transfer in invite.transfers.all():
            transfer_status = transfer.status
            if transfer_status == TransferStatusChoices.FAILED:
                has_failed = True
                is_complete = False
            elif transfer_status != TransferStatusChoices.SUCCESS:
                is_complete = False
                if transfer_status in (
                    TransferStatusChoices.PENDING,
                    TransferStatusChoices.IN_PROGRESS,
                ):
                    has_active_transfers = True

        if has_failed:
            invite.status = InviteStatusChoices.FAILED
        elif is_complete:
            invite.status = InviteStatusChoices.COMPLETE

        should_finalize_org_transfer = (
            invite.invite_type == InviteType.ORG_MEMBERSHIP
            and not has_active_transfers
            and invite.status
            in (
                InviteStatusChoices.COMPLETE,
                InviteStatusChoices.FAILED,
            )
        )

        if previous_status != invite.status:
            invite.save(update_fields=['status', 'date_modified'])
            if invite.status == InviteStatusChoices.FAILED:
                send_email_to_admins.delay(invite.uid)

            self.invite.status = invite.status
            self.invite.date_modified = invite.date_modified

        if should_finalize_org_transfer and (
            previous_status != invite.status
            or invite.status == InviteStatusChoices.FAILED
        ):
            sender_id = invite.sender_id
            recipient_id = invite.recipient_id
            transaction.on_commit(
                lambda: celery_app.send_task(
                    'kobo.apps.organizations.tasks.finalize_org_ownership_transfer',
                    args=(sender_id, recipient_id),
                    queue='kpi_queue',
                )
            )

    def _update_project_exclusion_flag(self):
        """
        Update `is_excluded_from_projects_list` based on asset ownership

        If the invite is of `OrgMembershipAutoInvite`, set the flag to `True`
        for assets owned by the sender or invitee joining the organization.
        These assets should be excluded from the org owner's `My Projects` list.

        If a project is explicitly transferred, it should remain in the
        `My Projects` list of both the sender and recipient.
        """
        is_excluded = (
            self.invite.invite_type == InviteType.ORG_MEMBERSHIP
            and get_real_owner(self.invite.sender) != self.invite.sender
        )

        if self.asset.is_excluded_from_projects_list != is_excluded:
            self.asset.is_excluded_from_projects_list = is_excluded
            self.asset.save(
                update_fields=['is_excluded_from_projects_list'], adjust_content=False
            )


class TransferStatus(AbstractTimeStampedModel):

    transfer = models.ForeignKey(
        Transfer, related_name='statuses', on_delete=models.CASCADE
    )
    status = models.CharField(
        max_length=11,
        choices=TransferStatusChoices.choices,
        default=TransferStatusChoices.PENDING,
        db_index=True
    )
    status_type = models.CharField(
        max_length=11,
        choices=TransferStatusTypeChoices.choices,
        default=TransferStatusTypeChoices.GLOBAL,
        db_index=True
    )
    # deprecated in favor of TransferStatusError
    error = models.TextField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['transfer', 'status_type'],
                name='uniq_transfer_status_type',
            )
        ]

    def __str__(self):
        return (
            f'Transfer #{self.transfer_id} '
            f'[{TransferStatusTypeChoices(self.status_type).label}]: '
            f'{TransferStatusChoices(self.status).label}'
        )

    @classmethod
    def update_status(
        cls,
        transfer_id: int,
        status: str,
        status_type: str,
        error: Optional[str] = None,
    ):
        with transaction.atomic():
            # Lock row to ensure status and errors are logged properly
            transfer_status = cls.objects.select_for_update().get(
                transfer_id=transfer_id, status_type=status_type
            )
            # `success` is terminal: a late or duplicate retry must not
            # downgrade it, nor flip the invite to `failed`.
            if transfer_status.status == TransferStatusChoices.SUCCESS:
                logging.warning(
                    f'Ignored update of successful {status_type} status to '
                    f'{status} for transfer #{transfer_id}'
                )
                return
            transfer_status.status = status
            transfer_status.date_modified = timezone.now()
            if error:
                cls._add_error(transfer_status, error)
            transfer_status.save(update_fields=['status', 'date_modified'])

            # No need to update parent if `status` is still 'in_progress'
            if status != TransferStatusChoices.IN_PROGRESS:
                transfer_status.update_transfer_status()

    def update_transfer_status(self):
        success = True
        for status_ in self.transfer.statuses.exclude(
            status_type=TransferStatusTypeChoices.GLOBAL
        ):
            if status_.status == TransferStatusChoices.FAILED:
                self.transfer.status = (status_.status, status_.error)
                return
            elif status_.status != TransferStatusChoices.SUCCESS:
                success = False
                continue

        if success:
            self.transfer.status = TransferStatusChoices.SUCCESS

    @classmethod
    def _add_error(
        cls,
        transfer_status,
        error,
        level=TransferStatusErrorLevelChoices.ERROR,
    ):
        if error:
            TransferStatusError.objects.create(
                transfer_status=transfer_status, error=error, level=level
            )


class TransferStatusError(AbstractTimeStampedModel):
    transfer_status = models.ForeignKey(
        TransferStatus, related_name='errors', on_delete=models.CASCADE
    )
    error = models.CharField(null=True, blank=True)
    # Skips vastly outnumber errors, so filtering on `error` is selective.
    # Index is created concurrently, see migration 0008.
    level = models.CharField(
        max_length=7,
        choices=TransferStatusErrorLevelChoices.choices,
        default=TransferStatusErrorLevelChoices.ERROR,
        db_index=True,
    )

    class Meta:
        verbose_name = 'log'

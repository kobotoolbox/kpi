from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models, transaction
from django.db.models.fields.json import KeyTextTransform
from django.db.models.signals import post_delete
from django.utils import timezone

from hub.models import ExtraUserDetail
from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.models import Attachment, Instance, XForm
from kobo.apps.openrosa.apps.viewer.models import ParsedInstance
from kobo.apps.storage_backends.base import default_kpi_storage
from kobo.apps.trackers.models import NLPUsageCounter
from kpi.deployment_backends.kc_access.storage import default_kobocat_storage
from kpi.deployment_backends.kc_access.utils import (
    delete_kc_user,
    kc_transaction_atomic,
)
from kpi.utils.django_orm_helper import UpdateJSONFieldAttributes
from kpi.utils.log import logging
from kpi.utils.storage import delete_folder_page
from .base import BasePurger, ChunkResult
from .project import ProjectPurger

if TYPE_CHECKING:
    from ..models.account import AccountTrash


class AccountPurger(BasePurger):
    """
    Delete an account, one step per call of `process_chunk()`: its projects,
    then what other tables keep of it, then its files, then the account
    itself.

    Like `ProjectPurger`, each call finds the first step that has something
    left to delete, with no stored progress.
    """

    def process_chunk(self) -> ChunkResult:
        """
        Delete the next piece of the account, and return what is left to
        delete.
        """

        # One account per chunk: `AccountTrash` claims one record at a time
        user = self.objects.select_related('trash__request_author__extra_details').get()
        account_trash = user.trash

        # Step 1: the projects
        self._make_project_trash_records_due(user)
        if (result := self._delete_projects(user, account_trash)) is not None:
            return result

        if (
            # Step 2: what other tables keep of the account
            self._detach_audit_logs(user)
            or self._detach_submissions(user)
            or self._reassign_attachments(user)
            or self._reassign_trash_records(user, account_trash)
        ):
            return ChunkResult.MORE_TO_DO

        # Step 3: the files. Last, because each chunk checks the steps before
        # again: those checks are indexed queries, while a check of the files
        # lists both storages
        unfinished_moves = self._get_unfinished_moves(user)
        if unfinished_moves.exists():
            if not self._has_failed_transfer(unfinished_moves):
                # Moves in progress that get stuck are marked as failed after
                # `PROJECT_OWNERSHIP_STUCK_THRESHOLD`
                return ChunkResult.WAITING_FOR_CHILDREN

            # Kept for good: a failed transfer is not retried
            logging.warning(
                f'TrashBin: the files of {user.username} are kept: files of'
                f' projects that it transferred could not be moved out of them'
            )
        elif self._delete_files(user):
            return ChunkResult.MORE_TO_DO

        # Step 4: the husk
        self._delete_husk(user, account_trash)
        return ChunkResult.DONE

    def _delete_files(self, user: User) -> bool:
        """
        Delete the next page of the files that are left in the folder of the
        account, on the storage of KPI, then on the storage of KoboCAT, and
        return whether any was found.

        The purges of the projects have deleted their files. What is left,
        e.g. the files of the exports of the account, either has no row that
        points to it, or a row that the husk deletes.
        """

        if not user.username:
            return False

        return any(
            delete_folder_page(user.username, storage)
            for storage in (default_kpi_storage, default_kobocat_storage)
        )

    def _delete_husk(self, user: User, account_trash: AccountTrash):
        """
        Delete what is left of the account: its user on KoboCAT, and its user,
        or an inactive placeholder in its place, with its trash record. Then
        log the deletion.

        The steps before have emptied the large tables, so the cascades of the
        users delete only a few rows.
        """

        # Avoid circular imports: audit_log.models -> kpi.models -> trash_bin.models
        # -> trash_bin.purgers
        from kobo.apps.audit_log.models import AuditLog, AuditType

        username = user.username
        request_author = account_trash.request_author
        extra_details = self._get_extra_details(user, account_trash)
        # An account can be its own author, e.g. once the purge of the account
        # that trashed it gives it its trash record
        is_own_author = request_author.pk == user.pk
        metadata = {'username': username}
        if original_request_author := account_trash.metadata.get(
            'original_request_author'
        ):
            metadata['original_request_author'] = original_request_author

        audit_log = AuditLog(
            app_label=User._meta.app_label,
            model_name=User._meta.model_name,
            object_id=user.pk,
            # Without a placeholder, no user is left for the audit log to
            # point to: `user_uid` keeps it
            user=(
                None
                if is_own_author and not account_trash.retain_placeholder
                else request_author
            ),
            # `request_author` is another instance of `user` when the account
            # is its own author: its extra details may be missing
            user_uid=(
                extra_details.uid if is_own_author else request_author.extra_details.uid
            ),
            metadata=metadata,
            log_type=AuditType.USER_MANAGEMENT,
        )

        try:
            # This signal runs on the cascade of the user, before its row is
            # deleted, and inserts a row that points to it: the transaction
            # would fail with an `IntegrityError` on commit
            post_delete.disconnect(
                NLPUsageCounter.update_catch_all_counters_on_delete,
                sender=NLPUsageCounter,
                dispatch_uid='update_catch_all_monthly_xform_submission_counters',
            )
            # The cascade of the user deletes its trash record
            with transaction.atomic(), kc_transaction_atomic():
                if account_trash.retain_placeholder:
                    audit_log.action = AuditAction.REMOVE
                    self._replace_with_placeholder(user, extra_details)
                else:
                    audit_log.action = AuditAction.DELETE
                    user.delete()

                audit_log.save()
                delete_kc_user(username)
        finally:
            post_delete.connect(
                NLPUsageCounter.update_catch_all_counters_on_delete,
                sender=NLPUsageCounter,
                dispatch_uid='update_catch_all_monthly_xform_submission_counters',
            )

    def _delete_projects(
        self, user: User, account_trash: AccountTrash
    ) -> ChunkResult | None:
        """
        Delete the next chunk of the projects of the account, and return the
        result of the account, or `None` when no project is left.

        Projects that have their own trash record are purged by their own
        purgers. The other projects are purged here, one chunk at a time, in
        any order: a collection purges its children before its husk.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kpi.models import Asset
        from ..models import TrashStatus
        from ..models.project import ProjectTrash

        # `all_objects`: `objects` leaves out the projects that are pending
        # deletion, which the projects that have their own trash record are
        projects = Asset.all_objects.filter(owner_id=user.pk).order_by()
        # A child of a collection that another purger purges at the same
        # time, e.g. a collection of this account that has its own trash
        # record, can be picked by both purgers. Rare, so left as is. If it
        # happens, pick the project with `select_for_update(skip_locked=True,
        # of=('self',))`, here and in `ProjectPurger._delete_children()`
        project_ids = list(
            projects.filter(trash__isnull=True).values_list('pk', flat=True)[:1]
        )
        if project_ids:
            result = ProjectPurger(
                Asset.all_objects.filter(pk=project_ids[0]),
                account_trash.request_author,
            ).process_chunk()
            # The project is purged, not the account
            if result == ChunkResult.DONE:
                return ChunkResult.MORE_TO_DO
            # `WAITING_FOR_CHILDREN` and `CHILD_FAILED` of a collection are
            # passed on: as `MORE_TO_DO`, the account would be claimed again
            # at once, and the purger would loop on it until its budget is
            # spent
            return result

        # Without SKIP LOCKED: a project that a purger holds is not purged yet
        if not projects.exists():
            return None

        if ProjectTrash.objects.filter(
            asset__owner_id=user.pk, status=TrashStatus.FAILED
        ).exists():
            return ChunkResult.CHILD_FAILED

        return ChunkResult.WAITING_FOR_CHILDREN

    def _detach_audit_logs(self, user: User) -> bool:
        """
        Set the user of the next batch of audit logs of the account to null,
        and return whether any was found.

        `AuditLog.user` is `SET_NULL`: the husk would update all the audit
        logs of the account in one `UPDATE`, which can take millions of rows.
        Their `user_uid` keeps the account.
        """

        # Avoid circular imports: audit_log.models -> kpi.models -> trash_bin.models
        # -> trash_bin.purgers
        from kobo.apps.audit_log.models import AuditLog

        audit_log_ids = self._get_page_ids(AuditLog.objects.filter(user_id=user.pk))
        if not audit_log_ids:
            return False

        AuditLog.objects.filter(pk__in=audit_log_ids).update(user=None)
        return True

    def _detach_submissions(self, user: User) -> bool:
        """
        Set the user of the next batch of submissions that the account sent
        to the projects of other accounts to null, and return whether any was
        found. Its own projects and their submissions are deleted by then, so
        these are all the submissions that are left with the account as their
        user.

        `Instance.user` is `SET_NULL`: the husk would update all of them in
        one `UPDATE`, which can take millions of rows for an account that
        collects data for others.

        The username of the account is kept first in `submitted_by`, where it
        is missing, as the `pre_delete` signal of the KoboCAT user does: the
        signal finds none of these submissions once their user is null.
        """

        submission_ids = self._get_page_ids(Instance.objects.filter(user_id=user.pk))
        if not submission_ids:
            return False

        with kc_transaction_atomic():
            ParsedInstance.objects.filter(
                instance_id__in=submission_ids, submitted_by__isnull=True
            ).update(submitted_by=user.username)
            Instance.objects.filter(pk__in=submission_ids).update(user=None)
        return True

    def _get_extra_details(
        self, user: User, account_trash: AccountTrash
    ) -> ExtraUserDetail:
        """
        Return the extra details of `user`, created when missing, so that the
        account always has a uid.

        A user that was created outside the usual sign-up flow may have no
        extra details. The removal was requested when the account was moved
        to trash.
        """

        extra_details, _ = ExtraUserDetail.objects.get_or_create(
            user=user,
            defaults={'date_removal_requested': account_trash.date_created},
        )
        return extra_details

    def _get_page_ids(self, queryset: models.QuerySet) -> list[int]:
        """
        Return the primary keys of the next `DEFAULT_BATCH_SIZE` rows of
        `queryset`, in any order.
        """

        return list(
            queryset.order_by().values_list('pk', flat=True)[
                : settings.DEFAULT_BATCH_SIZE
            ]
        )

    def _get_unfinished_moves(self, user: User) -> models.QuerySet:
        """
        Return the moves of attachments and form media that are not done yet,
        of the transfers that the account sent.

        A transfer gives a project to its new owner at once, then moves its
        attachments and form media to the folder of the new owner in
        background tasks. Until these are done, the folder of the account
        holds files of other accounts. The transfers of the projects of the
        account are deleted with them: these are the transfers of projects
        that other accounts own now.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        # -> project_ownership.models -> kpi.models
        from kobo.apps.project_ownership.models import (
            TransferStatus,
            TransferStatusChoices,
            TransferStatusTypeChoices,
        )

        return TransferStatus.objects.filter(
            transfer__invite__sender_id=user.pk,
            status_type__in=[
                TransferStatusTypeChoices.ATTACHMENTS,
                TransferStatusTypeChoices.MEDIA_FILES,
            ],
        ).exclude(
            status__in=[TransferStatusChoices.SUCCESS, TransferStatusChoices.CANCELLED]
        )

    def _has_failed_transfer(self, unfinished_moves: models.QuerySet) -> bool:
        """
        Return whether a step of a transfer of `unfinished_moves` failed: the
        files of this transfer are then never moved out of the folder of the
        account.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        # -> project_ownership.models -> kpi.models
        from kobo.apps.project_ownership.models import (
            TransferStatus,
            TransferStatusChoices,
        )

        # Any failed step, not only a failed move: the move of the attachments
        # starts once the submissions are moved, and stays pending forever when
        # that fails
        return TransferStatus.objects.filter(
            transfer_id__in=unfinished_moves.values('transfer_id'),
            status=TransferStatusChoices.FAILED,
        ).exists()

    def _make_project_trash_records_due(self, user: User):
        """
        Make the trash records of the projects of the account due right away,
        so that their own purgers purge them, in parallel with the account.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from ..models.project import ProjectTrash

        with transaction.atomic():
            # `of=('self',)` locks the trash records only, not the projects.
            # Records that a purger holds are already due, and skipped
            trash_ids = list(
                ProjectTrash.objects.filter(asset__owner_id=user.pk, empty_now=False)
                .order_by()
                .select_for_update(skip_locked=True, of=('self',))
                .values_list('pk', flat=True)
            )
            ProjectTrash.objects.filter(pk__in=trash_ids).update(
                empty_now=True, date_modified=timezone.now()
            )

    def _reassign_attachments(self, user: User) -> bool:
        """
        Give the next batch of attachments that still have the account as their
        user to the owners of their XForms, and return whether any was found.

        `Attachment.user` is the owner of the XForm. The transfer of a project
        updates it as it moves each attachment out of the folder of the account,
        so the attachments that a move did not reach yet still point to the
        account: the cascade of the KoboCAT user would delete them, with their
        files, from the project of another account. A move in progress still
        finds them: it selects them by path, not by user.

        The attachments of an XForm that the account still owns go with it.
        """

        attachment_ids = self._get_page_ids(
            Attachment.all_objects.filter(user_id=user.pk).exclude(
                xform__user_id=user.pk
            )
        )
        if not attachment_ids:
            return False

        Attachment.all_objects.filter(pk__in=attachment_ids).update(
            user_id=models.Subquery(
                XForm.all_objects.filter(pk=models.OuterRef('xform_id')).values(
                    'user_id'
                )
            )
        )
        return True

    def _reassign_trash_records(self, user: User, account_trash: AccountTrash) -> bool:
        """
        Give the next batch of trash records that the account wrote, for the
        objects of other accounts, to the owners of these objects, and return
        whether any was found.

        `request_author` is CASCADE: the husk would delete these records, and
        leave their objects pending deletion forever. The account is kept in
        the `metadata` of each record, and in the `in-trash` audit log of
        its object.
        """

        # Avoid circular imports: kpi.models -> trash_bin.models -> trash_bin.purgers
        from kpi.models import Asset
        from ..models.account import AccountTrash
        from ..models.attachment import AttachmentTrash
        from ..models.project import ProjectTrash

        owner_id_by_trash_model = {
            ProjectTrash: models.Subquery(
                Asset.all_objects.filter(pk=models.OuterRef('asset_id')).values(
                    'owner_id'
                )[:1]
            ),
            AttachmentTrash: models.Subquery(
                Asset.all_objects.filter(
                    uid=KeyTextTransform('asset_uid', models.OuterRef('metadata'))
                ).values('owner_id')[:1]
            ),
            AccountTrash: models.F('user_id'),
        }
        for trash_model, owner_id in owner_id_by_trash_model.items():
            # Records whose object has no owner left, e.g. the trash record
            # of an attachment whose project is gone, are deleted with the
            # account. The own trash record of the account is one of them:
            # its owner is the account
            trash_ids = list(
                trash_model.objects.filter(request_author_id=user.pk)
                .alias(owner_id=owner_id)
                .filter(owner_id__isnull=False)
                .exclude(owner_id=user.pk)
                .order_by()
                .values_list('pk', flat=True)[: settings.DEFAULT_BATCH_SIZE]
            )
            if not trash_ids:
                continue

            extra_details = self._get_extra_details(user, account_trash)
            # Records that a purger holds are waited for: their chunk is short
            trash_model.objects.filter(pk__in=trash_ids).update(
                request_author_id=owner_id,
                metadata=UpdateJSONFieldAttributes(
                    'metadata',
                    updates={
                        'original_request_author': {
                            'username': user.username,
                            'uid': extra_details.uid,
                        }
                    },
                ),
                date_modified=timezone.now(),
            )
            return True

        return False

    def _replace_with_placeholder(self, user: User, extra_details: ExtraUserDetail):
        """
        Replace `user` with an inactive placeholder that has the same primary
        key, which keeps others from signing up with the same username. The
        placeholder keeps the uid of the account and the dates of its removal.
        """

        placeholder = User(
            pk=user.pk,
            username=user.username,
            last_login=user.last_login,
            date_joined=user.date_joined,
            is_active=False,
            # Cannot match any hashed value
            password='REMOVED USER',
        )
        uid = extra_details.uid
        date_removal_requested = extra_details.date_removal_requested
        user.delete()
        placeholder.save()

        # Created by the `post_save` signal of the placeholder
        placeholder_extra_details = placeholder.extra_details
        placeholder_extra_details.uid = uid
        placeholder_extra_details.date_removal_requested = date_removal_requested
        placeholder_extra_details.date_removed = timezone.now()
        placeholder_extra_details.save(
            update_fields=['uid', 'date_removal_requested', 'date_removed']
        )

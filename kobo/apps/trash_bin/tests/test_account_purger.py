from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test import TestCase
from django.utils import timezone

from hub.models import ExtraUserDetail
from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import AuditLog, AuditType
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.models import Attachment, Instance
from kobo.apps.openrosa.apps.viewer.models import ParsedInstance
from kobo.apps.project_ownership.models import (
    Invite,
    Transfer,
    TransferStatusChoices,
    TransferStatusTypeChoices,
)
from kpi.models import Asset
from kpi.tests.mixins.create_asset_and_submission_mixin import AssetSubmissionTestMixin
from ..models.account import AccountTrash
from ..purgers.base import ChunkResult
from ..utils import move_to_trash

DELETE_FOLDER_PAGE = 'kobo.apps.trash_bin.purgers.account.delete_folder_page'


class AccountPurgerTestCase(TestCase, AssetSubmissionTestMixin):
    """
    Test how the trash purgers delete accounts
    """

    fixtures = ['test_data']

    def tearDown(self):
        # Postgres is rolled back between tests, MongoDB is not
        settings.MONGO_DB.instances.delete_many({})

    def test_account_deletes_its_files_once_its_transfers_moved_theirs(self):
        account = User.objects.get(username='someuser')
        self._transfer_project(
            account, TransferStatusChoices.SUCCESS, TransferStatusChoices.CANCELLED
        )
        self._move_to_trash(account, account)

        with patch(DELETE_FOLDER_PAGE, return_value=False) as delete_folder_page:
            self._purge(account)

        assert delete_folder_page.call_count == 2
        assert not User.objects.get(pk=account.pk).is_active

    def test_account_keeps_its_files_when_a_transfer_failed_before_its_moves(self):
        account = User.objects.get(username='someuser')
        transfer = self._transfer_project(
            account, TransferStatusChoices.PENDING, TransferStatusChoices.SUCCESS
        )
        # The move of the attachments never starts once the submissions failed
        transfer.statuses.filter(
            status_type=TransferStatusTypeChoices.SUBMISSIONS
        ).update(status=TransferStatusChoices.FAILED)
        self._move_to_trash(account, account)

        with patch(DELETE_FOLDER_PAGE, return_value=False) as delete_folder_page:
            self._purge(account)

        delete_folder_page.assert_not_called()
        assert not User.objects.get(pk=account.pk).is_active

    def test_account_keeps_its_files_when_a_transfer_failed_to_move_them(self):
        account = User.objects.get(username='someuser')
        self._transfer_project(
            account, TransferStatusChoices.FAILED, TransferStatusChoices.SUCCESS
        )
        self._move_to_trash(account, account)

        with patch(DELETE_FOLDER_PAGE, return_value=False) as delete_folder_page:
            self._purge(account)

        delete_folder_page.assert_not_called()
        assert not User.objects.get(pk=account.pk).is_active

    def test_account_trashed_by_a_purged_account_is_deleted(self):
        author = User.objects.get(username='adminuser')
        account = User.objects.get(username='someuser')
        account_uid = account.extra_details.uid
        self._move_to_trash(account, author, retain_placeholder=False)
        self._move_to_trash(author, author)

        # The purge of `author` gives the trash record of `account` to
        # `account` itself
        self._purge(author)
        assert AccountTrash.objects.get(user=account).request_author_id == account.pk

        self._purge(account)

        assert not User.objects.filter(pk=account.pk).exists()
        audit_log = AuditLog.objects.get(
            app_label=User._meta.app_label,
            model_name=User._meta.model_name,
            object_id=account.pk,
            action=AuditAction.DELETE,
        )
        assert audit_log.user_id is None
        assert audit_log.user_uid == account_uid
        # Foreign keys are checked on commit, which a test never reaches
        connection.check_constraints()

    def test_account_waits_for_the_files_of_its_transfers(self):
        account = User.objects.get(username='someuser')
        # One move is done, the other is still in progress
        self._transfer_project(
            account, TransferStatusChoices.SUCCESS, TransferStatusChoices.IN_PROGRESS
        )
        self._move_to_trash(account, account)

        with patch(DELETE_FOLDER_PAGE, return_value=False) as delete_folder_page:
            result = self._purge_chunks(account)

        assert result == ChunkResult.WAITING_FOR_CHILDREN
        delete_folder_page.assert_not_called()
        # The steps before the files are done
        assert not Asset.all_objects.filter(owner=account).exists()
        assert AccountTrash.objects.filter(user=account).exists()

    def test_attachments_that_a_transfer_did_not_move_stay_with_the_recipient(self):
        account = User.objects.get(username='someuser')
        recipient = User.objects.get(username='anotheruser')
        *_, attachment = self._create_test_asset_and_submission(user=recipient)
        # The project went from `account` to `recipient`, but the move of its
        # attachments did not run: they still have `account` as their user
        Attachment.all_objects.filter(pk=attachment.pk).update(user=account)
        self._move_to_trash(account, account)

        with patch(DELETE_FOLDER_PAGE, return_value=False):
            self._purge(account)

        assert Attachment.all_objects.get(pk=attachment.pk).user_id == recipient.pk

    def test_audit_logs_of_a_deleted_account_keep_its_uid(self):
        someuser = User.objects.get(username='someuser')
        adminuser = User.objects.get(username='adminuser')
        someuser_uid = someuser.extra_details.uid
        audit_log = AuditLog.objects.create(
            app_label='foo',
            model_name='bar',
            object_id=1,
            user=someuser,
            log_type=AuditType.ACCESS,
        )
        self._move_to_trash(someuser, adminuser, retain_placeholder=False)

        self._purge(someuser)

        audit_log.refresh_from_db()
        assert audit_log.user_id is None
        assert audit_log.user_uid == someuser_uid

    def test_deletion_log_keeps_the_original_author(self):
        author = User.objects.get(username='adminuser')
        account = User.objects.get(username='someuser')
        author_uid = author.extra_details.uid
        self._move_to_trash(account, author)
        self._move_to_trash(author, author)
        self._purge(author)
        # An account that was created outside the usual sign-up flow
        ExtraUserDetail.objects.filter(user=account).delete()

        self._purge(account)

        audit_log = AuditLog.objects.get(
            app_label=User._meta.app_label,
            model_name=User._meta.model_name,
            object_id=account.pk,
            action=AuditAction.REMOVE,
        )
        assert audit_log.user_id == account.pk
        placeholder = User.objects.get(pk=account.pk)
        assert audit_log.user_uid == placeholder.extra_details.uid
        assert audit_log.metadata['original_request_author'] == {
            'username': author.username,
            'uid': author_uid,
        }

    def test_placeholder_keeps_only_the_username_and_the_uid(self):
        someuser = User.objects.get(username='someuser')
        adminuser = User.objects.get(username='adminuser')
        someuser_uid = someuser.extra_details.uid
        someuser.extra_details.data['name'] = 'someuser'
        someuser.extra_details.save(update_fields=['data'])
        self._move_to_trash(someuser, adminuser)

        before = timezone.now()
        self._purge(someuser)
        after = timezone.now()

        placeholder = User.objects.get(pk=someuser.pk)
        assert placeholder.username == 'someuser'
        assert not placeholder.is_active
        assert placeholder.email == ''
        assert placeholder.extra_details.data.get('name') == ''
        assert placeholder.extra_details.uid == someuser_uid
        assert before <= placeholder.extra_details.date_removed <= after
        assert AuditLog.objects.filter(
            app_label=User._meta.app_label,
            model_name=User._meta.model_name,
            object_id=someuser.pk,
            user=adminuser,
            action=AuditAction.REMOVE,
            log_type=AuditType.USER_MANAGEMENT,
        ).exists()

    def test_submissions_sent_to_others_keep_their_submitter(self):
        account = User.objects.get(username='someuser')
        owner = User.objects.get(username='anotheruser')
        _, _, instance, _, _ = self._create_test_asset_and_submission(user=owner)
        # A submission that `account` sent to the project of `owner` before
        # `submitted_by` existed
        Instance.objects.filter(pk=instance.pk).update(user=account)
        ParsedInstance.objects.filter(instance_id=instance.pk).update(submitted_by=None)
        self._move_to_trash(account, account)

        self._purge(account)

        assert Instance.objects.get(pk=instance.pk).user_id is None
        parsed_instance = ParsedInstance.objects.get(instance_id=instance.pk)
        assert parsed_instance.submitted_by == account.username

    def _move_to_trash(
        self, account: User, request_author: User, retain_placeholder: bool = True
    ):
        """
        Trash `account` as `request_author`, due right away.
        """

        move_to_trash(
            request_author,
            [{'pk': account.pk, 'username': account.username}],
            1,
            'user',
            retain_placeholder=retain_placeholder,
            empty_now=True,
        )

    def _purge(self, account: User):
        """
        Purge `account`, one chunk at a time, until it is done.
        """

        assert self._purge_chunks(account) == ChunkResult.DONE

    def _purge_chunks(self, account: User) -> ChunkResult:
        """
        Purge `account`, one chunk at a time, and return the first result
        that is not `MORE_TO_DO`.
        """

        trash_id = AccountTrash.objects.get(user=account).pk
        for _ in range(50):
            trash = AccountTrash.objects.get(pk=trash_id)
            if (result := AccountTrash.purge_chunk([trash])) != ChunkResult.MORE_TO_DO:
                return result

        raise AssertionError(f'{account.username} is still purged after 50 chunks')

    def _transfer_project(
        self, sender: User, attachments_status: str, media_files_status: str
    ) -> Transfer:
        """
        Transfer a new project from `sender` to `anotheruser`, with these
        statuses for the moves of its attachments and of its form media, and
        return the transfer.
        """

        recipient = User.objects.get(username='anotheruser')
        project = Asset.objects.create(owner=recipient, name='Transferred project')
        invite = Invite.objects.create(sender=sender, recipient=recipient)
        transfer = Transfer.objects.create(invite=invite, asset=project)
        for status_type, status in (
            (TransferStatusTypeChoices.ATTACHMENTS, attachments_status),
            (TransferStatusTypeChoices.MEDIA_FILES, media_files_status),
        ):
            transfer.statuses.filter(status_type=status_type).update(status=status)

        return transfer

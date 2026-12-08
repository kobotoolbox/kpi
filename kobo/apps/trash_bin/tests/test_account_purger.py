from django.db import connection
from django.test import TestCase

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import AuditLog
from kobo.apps.kobo_auth.shortcuts import User
from ..models.account import AccountTrash
from ..purgers import ChunkResult
from ..utils import move_to_trash


class AccountPurgerTestCase(TestCase):
    """
    Test how the trash purgers delete accounts
    """

    fixtures = ['test_data']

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

        trash_id = AccountTrash.objects.get(user=account).pk
        for _ in range(50):
            trash = AccountTrash.objects.get(pk=trash_id)
            if AccountTrash.purge_chunk([trash]) == ChunkResult.DONE:
                return

        raise AssertionError(f'{account.username} is not purged after 50 chunks')

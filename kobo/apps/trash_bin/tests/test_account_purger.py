from django.conf import settings
from django.db import connection
from django.test import TestCase

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import AuditLog
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.models import Instance
from kobo.apps.openrosa.apps.viewer.models import ParsedInstance
from kpi.tests.mixins.create_asset_and_submission_mixin import AssetSubmissionTestMixin
from ..models.account import AccountTrash
from ..purgers import ChunkResult
from ..utils import move_to_trash


class AccountPurgerTestCase(TestCase, AssetSubmissionTestMixin):
    """
    Test how the trash purgers delete accounts
    """

    fixtures = ['test_data']

    def tearDown(self):
        # Postgres is rolled back between tests, MongoDB is not
        settings.MONGO_DB.instances.delete_many({})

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

        trash_id = AccountTrash.objects.get(user=account).pk
        for _ in range(50):
            trash = AccountTrash.objects.get(pk=trash_id)
            if AccountTrash.purge_chunk([trash]) == ChunkResult.DONE:
                return

        raise AssertionError(f'{account.username} is not purged after 50 chunks')

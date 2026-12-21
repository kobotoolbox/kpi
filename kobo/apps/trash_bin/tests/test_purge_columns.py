from importlib import import_module

from constance.test import override_config
from django.apps import apps
from django.db import connection
from django.test import TestCase

from kobo.apps.kobo_auth.shortcuts import User
from ..models.account import AccountTrash
from ..models.base import TrashPriority, TrashStatus
from ..utils import move_to_trash

migration = import_module(
    'kobo.apps.trash_bin.migrations.0008_add_purge_columns_to_trash_tables'
)


class PurgeColumnsTestCase(TestCase):
    """
    Test the columns that the purgers read on trash records, and the migration
    that prepares the records that already exist
    """

    fixtures = ['test_data']

    def setUp(self):
        self.admin = User.objects.get(username='adminuser')
        self.someuser = User.objects.get(username='someuser')
        self.anotheruser = User.objects.get(username='anotheruser')

    def test_move_to_trash_sets_the_defaults(self):
        account_trash = self._move_account_to_trash(self.someuser)

        assert account_trash.priority == TrashPriority.USER
        assert account_trash.empty_now is False
        assert account_trash.attempts == 0
        assert account_trash.next_attempt_at is None
        assert account_trash.last_error is None

    def test_move_to_trash_stores_priority_and_empty_now(self):
        account_trash = self._move_account_to_trash(
            self.someuser, priority=TrashPriority.SYSTEM, empty_now=True
        )

        assert account_trash.priority == TrashPriority.SYSTEM
        assert account_trash.empty_now is True

    @override_config(AUTO_EMPTY_TRASH_BIN=False)
    def test_empty_now_is_due_right_away_even_when_auto_empty_is_off(self):
        account_trash = self._move_account_to_trash(self.someuser, empty_now=True)

        assert account_trash.scheduled_time == account_trash.date_created

    def test_migration_sets_empty_now_on_accounts_without_placeholder(self):
        without_placeholder = self._move_account_to_trash(
            self.someuser, retain_placeholder=False
        )
        with_placeholder = self._move_account_to_trash(self.anotheruser)

        migration.set_empty_now_on_accounts_without_placeholder(apps, None)

        without_placeholder.refresh_from_db()
        with_placeholder.refresh_from_db()
        assert without_placeholder.empty_now is True
        assert with_placeholder.empty_now is False

    def test_migration_leaves_accounts_held_for_a_superuser(self):
        held = self._move_account_to_trash(self.someuser, retain_placeholder=False)
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE trash_bin_accounttrash SET empty_manually = true '
                'WHERE id = %s',
                [held.pk],
            )

        migration.set_empty_now_on_accounts_without_placeholder(apps, None)

        held.refresh_from_db()
        assert held.empty_now is False

    def test_migration_rollback_gives_started_records_back(self):
        account_trash = self._move_account_to_trash(self.someuser)
        AccountTrash.objects.filter(pk=account_trash.pk).update(
            status=TrashStatus.STARTED
        )

        migration.restore_in_progress_status(apps, None)

        account_trash.refresh_from_db()
        assert account_trash.status == TrashStatus.IN_PROGRESS

    def _move_account_to_trash(self, user, **kwargs):
        move_to_trash(
            request_author=self.admin,
            objects_list=[{'pk': user.pk, 'username': user.username}],
            grace_period=1,
            trash_type='user',
            **kwargs,
        )
        return AccountTrash.objects.get(user=user)

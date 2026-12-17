from datetime import timedelta
from importlib import import_module

from constance import config
from constance.test import override_config
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase

from ..models.account import AccountTrash
from ..utils import move_to_trash

migration = import_module(
    'kobo.apps.trash_bin.migrations.'
    '0007_replace_empty_manually_with_auto_empty_trash_bin'
)


class AutoEmptyTrashBinTestCase(TestCase):
    """
    Test the `AUTO_EMPTY_TRASH_BIN` switch and the migration guard that turns it
    off on instances that use a negative account retention
    """

    fixtures = ['test_data']

    def setUp(self):
        someuser = get_user_model().objects.get(username='someuser')
        move_to_trash(
            request_author=get_user_model().objects.get(username='adminuser'),
            objects_list=[{'pk': someuser.pk, 'username': someuser.username}],
            grace_period=config.ACCOUNT_TRASH_RETENTION,
            trash_type='user',
        )
        self.account_trash = AccountTrash.objects.get(user=someuser)

    @override_config(AUTO_EMPTY_TRASH_BIN=True, ACCOUNT_TRASH_RETENTION=30)
    def test_scheduled_time_follows_the_retention_when_auto_empty_is_on(self):
        assert self.account_trash.scheduled_time == (
            self.account_trash.date_created + timedelta(days=30)
        )

    @override_config(AUTO_EMPTY_TRASH_BIN=False, ACCOUNT_TRASH_RETENTION=30)
    def test_scheduled_time_is_none_when_auto_empty_is_off(self):
        assert self.account_trash.scheduled_time is None

    @override_config(AUTO_EMPTY_TRASH_BIN=True, ACCOUNT_TRASH_RETENTION=-1)
    def test_migration_turns_auto_empty_off_for_negative_retention(self):
        migration.turn_off_auto_empty_for_manual_holds(None, None)

        assert config.AUTO_EMPTY_TRASH_BIN is False
        assert config.ACCOUNT_TRASH_RETENTION == 180
        assert self.account_trash.scheduled_time is None

    @override_config(AUTO_EMPTY_TRASH_BIN=True, ACCOUNT_TRASH_RETENTION=30)
    def test_migration_turns_auto_empty_off_for_objects_held_for_a_superuser(self):
        with connection.cursor() as cursor:
            cursor.execute(
                'UPDATE trash_bin_accounttrash SET empty_manually = true '
                'WHERE id = %s',
                [self.account_trash.pk],
            )

        migration.turn_off_auto_empty_for_manual_holds(None, None)

        assert config.AUTO_EMPTY_TRASH_BIN is False
        assert config.ACCOUNT_TRASH_RETENTION == 30
        assert self.account_trash.scheduled_time is None

    @override_config(AUTO_EMPTY_TRASH_BIN=True, ACCOUNT_TRASH_RETENTION=30)
    def test_migration_keeps_settings_for_nonnegative_retention(self):
        migration.turn_off_auto_empty_for_manual_holds(None, None)

        assert config.AUTO_EMPTY_TRASH_BIN is True
        assert config.ACCOUNT_TRASH_RETENTION == 30

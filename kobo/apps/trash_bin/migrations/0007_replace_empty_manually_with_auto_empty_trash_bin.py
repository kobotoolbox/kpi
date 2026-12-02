import logging

from constance import config
from django.conf import settings
from django.db import migrations

TRASH_TABLES = (
    'trash_bin_accounttrash',
    'trash_bin_attachmenttrash',
    'trash_bin_projecttrash',
)


def turn_off_auto_empty_for_negative_retention(apps, schema_editor):
    """
    Turn `AUTO_EMPTY_TRASH_BIN` off when `ACCOUNT_TRASH_RETENTION` is negative

    A retention of -1 keeps trashed accounts until a superuser empties them.
    `AUTO_EMPTY_TRASH_BIN` is the setting that does it, and a negative
    retention makes every trashed account due at once: turn the flag off and
    set the retention back to its default, so that nothing is purged by
    surprise.
    """

    if config.ACCOUNT_TRASH_RETENTION >= 0:
        return

    default_retention = settings.CONSTANCE_CONFIG['ACCOUNT_TRASH_RETENTION'][0]
    config.AUTO_EMPTY_TRASH_BIN = False
    config.ACCOUNT_TRASH_RETENTION = default_retention
    logging.warning(
        '`ACCOUNT_TRASH_RETENTION` was negative: `AUTO_EMPTY_TRASH_BIN` is off '
        f'and the retention is set to {default_retention} days. Turn '
        '`AUTO_EMPTY_TRASH_BIN` back on to empty the trash bin automatically.'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('constance', '0003_drop_pickle'),
        ('trash_bin', '0006_attachmenttrash_created_idx'),
    ]

    operations = [
        migrations.RunPython(
            turn_off_auto_empty_for_negative_retention,
            migrations.RunPython.noop,
        ),
        # `empty_manually` leaves the models only. The column stays until a
        # later release drops it, so that the code of the previous release,
        # which still writes it, works after a rollback. Its database default
        # lets the current code insert rows without it
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(
                    model_name='accounttrash', name='empty_manually'
                ),
                migrations.RemoveField(
                    model_name='attachmenttrash', name='empty_manually'
                ),
                migrations.RemoveField(
                    model_name='projecttrash', name='empty_manually'
                ),
            ],
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        f'ALTER TABLE {table} '
                        'ALTER COLUMN empty_manually SET DEFAULT false'
                    ),
                    reverse_sql=(
                        f'ALTER TABLE {table} '
                        'ALTER COLUMN empty_manually DROP DEFAULT'
                    ),
                )
                for table in TRASH_TABLES
            ],
        ),
    ]

import logging

from constance import config
from django.conf import settings
from django.db import connection, migrations

TRASH_TABLES = (
    'trash_bin_accounttrash',
    'trash_bin_attachmenttrash',
    'trash_bin_projecttrash',
)


def turn_off_auto_empty_for_manual_holds(apps, schema_editor):
    """
    Turn `AUTO_EMPTY_TRASH_BIN` off when the trash bin holds objects that must
    wait for a superuser to empty them

    A retention of -1 keeps trashed accounts until a superuser empties them,
    and so does `empty_manually` for any trashed object, whatever the current
    retention. `AUTO_EMPTY_TRASH_BIN` is the setting that does it now: a
    negative retention makes every trashed account due at once, and nothing
    reads `empty_manually` anymore. Turn the flag off, and set a negative
    retention back to its default, so that nothing is purged by surprise.
    """

    negative_retention = config.ACCOUNT_TRASH_RETENTION < 0
    manual_holds = _count_manual_holds()
    if not negative_retention and not any(manual_holds.values()):
        return

    config.AUTO_EMPTY_TRASH_BIN = False

    if negative_retention:
        default_retention = settings.CONSTANCE_CONFIG['ACCOUNT_TRASH_RETENTION'][0]
        config.ACCOUNT_TRASH_RETENTION = default_retention
        logging.warning(
            '`ACCOUNT_TRASH_RETENTION` was negative: `AUTO_EMPTY_TRASH_BIN` is '
            f'off and the retention is set to {default_retention} days. Turn '
            '`AUTO_EMPTY_TRASH_BIN` back on to empty the trash bin automatically.'
        )

    if any(manual_holds.values()):
        logging.warning(
            'Some trashed objects wait for a superuser to empty them '
            f'(`empty_manually`): {manual_holds}. `AUTO_EMPTY_TRASH_BIN` is off. '
            'Empty or restore these objects, then turn `AUTO_EMPTY_TRASH_BIN` '
            'back on to empty the trash bin automatically.'
        )


def _count_manual_holds() -> dict[str, int]:
    """
    Count the rows with `empty_manually` in each trash table

    The column has no index, so each table is read in full, before this
    migration takes any lock that blocks other queries.
    """

    counts = {}
    with connection.cursor() as cursor:
        for table in TRASH_TABLES:
            cursor.execute(f'SELECT COUNT(*) FROM {table} WHERE empty_manually')
            counts[table] = cursor.fetchone()[0]

    return counts


class Migration(migrations.Migration):

    dependencies = [
        ('constance', '0003_drop_pickle'),
        ('trash_bin', '0006_attachmenttrash_created_idx'),
    ]

    operations = [
        migrations.RunPython(
            turn_off_auto_empty_for_manual_holds,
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

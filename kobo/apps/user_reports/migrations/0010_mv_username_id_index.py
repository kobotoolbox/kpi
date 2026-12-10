from django.db import migrations

INDEX_NAME = 'idx_user_reports_mv_username_id'


def create_username_id_index(apps, schema_editor):
    """
    Index the user reports view on `username, id`, the order of its
    pagination.

    A view that does not exist yet gets the index from `CREATE_INDEXES_SQL`
    when the long-running migration creates it.
    """

    with schema_editor.connection.cursor() as cursor:
        if not _mv_exists(cursor):
            return

        # The build reads the whole view, which can outlast the
        # `statement_timeout` of the web settings, and a `CONCURRENTLY` build
        # that gets cancelled leaves an invalid index behind, which
        # `IF NOT EXISTS` would then keep.
        cursor.execute('SET statement_timeout = 0')
        try:
            cursor.execute(
                f'CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} '
                'ON user_reports_userreportsmv (username, id)'
            )
        finally:
            cursor.execute('RESET statement_timeout')


def drop_username_id_index(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(f'DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}')


def _mv_exists(cursor) -> bool:
    cursor.execute(
        "SELECT 1 FROM pg_matviews WHERE matviewname = 'user_reports_userreportsmv'"
    )
    return cursor.fetchone() is not None


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('user_reports', '0009_billingandusagesnapshot_llm_requests_limit'),
    ]

    operations = [
        migrations.RunPython(create_username_id_index, drop_username_id_index),
    ]

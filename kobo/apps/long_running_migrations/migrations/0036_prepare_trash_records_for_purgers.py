from django.db import migrations


def add_long_running_migration(apps, schema_editor):
    LongRunningMigration = apps.get_model(
        'long_running_migrations', 'LongRunningMigration'
    )
    LongRunningMigration.objects.get_or_create(
        name='0036_prepare_trash_records_for_purgers',
    )


def noop(*args, **kwargs):
    pass


class Migration(migrations.Migration):

    # The job writes the columns that `trash_bin.0008` adds
    dependencies = [
        ('long_running_migrations', '0035_merge_0033_conflicts'),
        ('trash_bin', '0008_add_purge_columns_to_trash_tables'),
    ]

    operations = [
        migrations.RunPython(add_long_running_migration, noop),
    ]

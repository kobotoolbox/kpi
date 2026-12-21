from django.conf import settings
from django.db import migrations

from kobo.apps.user_reports.utils.migrations import (
    CREATE_MV_SQL_VERSIONS,
    drop_mv,
    reschedule_lrm_recreate,
)

dependencies = [('user_reports', '0011_merge_0010_conflict')]

run_before_migrations = []
if 'djstripe' in settings.INSTALLED_APPS:
    # djstripe 0002_2_10 drops the djstripe columns that the previous MV SQL reads
    run_before_migrations.append(('djstripe', '0002_2_10'))

expected_sql_version = '20261215'

operations = [migrations.RunPython(drop_mv, migrations.RunPython.noop)]
if CREATE_MV_SQL_VERSIONS[-1] == expected_sql_version:
    operations.append(
        migrations.RunPython(reschedule_lrm_recreate, migrations.RunPython.noop)
    )


class Migration(migrations.Migration):

    atomic = False

    dependencies = dependencies

    run_before = run_before_migrations

    operations = operations

from django.core.management import call_command
from django.db import migrations


def create_indexes(apps, schema_editor):
    call_command('manage_user_reports_mv', create_indexes_only=True)


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('user_reports', '0009_billingandusagesnapshot_llm_requests_limit'),
    ]

    operations = [
        migrations.RunPython(create_indexes, migrations.RunPython.noop),
    ]

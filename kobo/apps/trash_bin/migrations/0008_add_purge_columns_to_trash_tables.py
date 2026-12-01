from django.db import migrations, models
from django.db.models.fields.json import KeyTextTransform

TRASH_MODELS = ('accounttrash', 'attachmenttrash', 'projecttrash')

STATUS_CHOICES = [
    ('pending', 'PENDING'),
    ('started', 'STARTED'),
    ('failed', 'FAILED'),
    ('in_progress', 'IN PROGRESS'),
    ('retry', 'RETRY'),
]


def prepare_records_for_purgers(apps, schema_editor):
    """
    Prepare the trash records that already exist for the purgers

    Deletions that are in progress or waiting for a retry become `started`, so
    that the purgers pick them up. Failed records keep their error in
    `metadata['failure_error']`, which the admin shows, and get a copy of it in
    `last_error`. Accounts trashed without a placeholder are due right away.

    Every update filters on the status, which is indexed, so that the large
    attachment trash table is not read in full.
    """

    for model_name in TRASH_MODELS:
        model = apps.get_model('trash_bin', model_name)
        model.objects.filter(status__in=['in_progress', 'retry']).update(
            status='started'
        )
        model.objects.filter(
            status='failed', metadata__has_key='failure_error'
        ).exclude(metadata__failure_error='').update(
            last_error=KeyTextTransform('failure_error', 'metadata')
        )

    account_trash_model = apps.get_model('trash_bin', 'accounttrash')
    account_trash_model.objects.filter(retain_placeholder=False).update(empty_now=True)


def restore_in_progress_status(apps, schema_editor):
    """
    Give `started` records back to the code of the previous release, which
    restarts the records that are `in_progress`
    """

    for model_name in TRASH_MODELS:
        model = apps.get_model('trash_bin', model_name)
        model.objects.filter(status='started').update(status='in_progress')


class Migration(migrations.Migration):

    # `ProjectTrash.asset` points to `kpi.Asset`: without this dependency, the
    # state of this migration alone cannot render the trash models
    dependencies = [
        ('kpi', '0001_initial'),
        ('trash_bin', '0007_replace_empty_manually_with_auto_empty_trash_bin'),
    ]

    # Adding a column with a constant default does not rewrite the table, and
    # the defaults stay in the database for the code of the previous release
    operations = [
        *(
            operation
            for model_name in TRASH_MODELS
            for operation in (
                migrations.AddField(
                    model_name=model_name,
                    name='priority',
                    field=models.SmallIntegerField(
                        choices=[(1, 'USER'), (2, 'SYSTEM')], db_default=1, default=1
                    ),
                ),
                migrations.AddField(
                    model_name=model_name,
                    name='empty_now',
                    field=models.BooleanField(db_default=False, default=False),
                ),
                migrations.AddField(
                    model_name=model_name,
                    name='attempts',
                    field=models.SmallIntegerField(db_default=0, default=0),
                ),
                migrations.AddField(
                    model_name=model_name,
                    name='next_attempt_at',
                    field=models.DateTimeField(null=True),
                ),
                migrations.AddField(
                    model_name=model_name,
                    name='last_error',
                    field=models.TextField(null=True),
                ),
                migrations.AlterField(
                    model_name=model_name,
                    name='status',
                    field=models.CharField(
                        choices=STATUS_CHOICES,
                        db_index=True,
                        default='pending',
                        max_length=11,
                    ),
                ),
            )
        ),
        migrations.RunPython(prepare_records_for_purgers, restore_in_progress_status),
    ]

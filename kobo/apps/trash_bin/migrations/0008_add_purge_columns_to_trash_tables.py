from django.db import migrations, models
from django.db.models.expressions import RawSQL

TRASH_MODELS = ('accounttrash', 'attachmenttrash', 'projecttrash')

STATUS_CHOICES = [
    ('pending', 'PENDING'),
    ('started', 'STARTED'),
    ('failed', 'FAILED'),
    ('in_progress', 'IN PROGRESS'),
    ('retry', 'RETRY'),
]


def set_empty_now_on_accounts_without_placeholder(apps, schema_editor):
    """
    Make the accounts trashed without a placeholder due right away, except the
    ones that wait for a superuser to empty them (`empty_manually`)

    `empty_manually` is no longer in the Django state, hence the raw SQL for
    that column. It runs here, not in long-running migration 0036, because a
    later release drops that column. The account trash table is small, so this
    update holds the locks of this migration for a short time only.
    """

    account_trash_model = apps.get_model('trash_bin', 'accounttrash')
    account_trash_model.objects.filter(
        RawSQL('NOT empty_manually', (), output_field=models.BooleanField()),
        retain_placeholder=False,
    ).update(empty_now=True)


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
        # Long-running migration 0036 prepares the other existing records, in
        # batches and outside the transaction of this migration, which holds
        # exclusive locks on the trash tables until it commits
        migrations.RunPython(
            set_empty_now_on_accounts_without_placeholder,
            restore_in_progress_status,
        ),
    ]

from django.conf import settings
from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models

CLAIM_INDEX_FIELDS = ['priority', 'empty_now', 'date_created']
CLAIM_INDEX_CONDITION = ~models.Q(status='failed')


def _claim_index(name: str) -> models.Index:
    return models.Index(
        fields=CLAIM_INDEX_FIELDS, condition=CLAIM_INDEX_CONDITION, name=name
    )


def manually_create_indexes_instructions(apps, schema_editor):
    print("""
        ⚠️ ATTENTION ⚠️
        Run the SQL query below in PostgreSQL directly:

        CREATE INDEX CONCURRENTLY IF NOT EXISTS "attachmenttrash_claim_idx"
        ON "trash_bin_attachmenttrash" ("priority", "empty_now", "date_created")
        WHERE NOT ("status" = 'failed');
        """)


def manually_drop_indexes_instructions(apps, schema_editor):
    print("""
        ⚠️ ATTENTION ⚠️
        Run the SQL query below in PostgreSQL directly:

        DROP INDEX CONCURRENTLY IF EXISTS "attachmenttrash_claim_idx";
        """)


def get_attachment_trash_operations():
    """
    Return the operations that add the claim index of `AttachmentTrash`, the
    largest trash table: with `SKIP_HEAVY_MIGRATIONS`, they only print the SQL
    to run by hand, and add the index to the Django state
    """

    add_index = AddIndexConcurrently(
        model_name='attachmenttrash',
        index=_claim_index('attachmenttrash_claim_idx'),
    )

    if not getattr(settings, 'SKIP_HEAVY_MIGRATIONS', False):
        return [add_index]

    return [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    manually_create_indexes_instructions,
                    manually_drop_indexes_instructions,
                )
            ],
            state_operations=[
                migrations.AddIndex(
                    model_name='attachmenttrash',
                    index=_claim_index('attachmenttrash_claim_idx'),
                )
            ],
        )
    ]


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('trash_bin', '0008_add_purge_columns_to_trash_tables'),
    ]

    operations = [
        AddIndexConcurrently(
            model_name='accounttrash',
            index=_claim_index('accounttrash_claim_idx'),
        ),
        AddIndexConcurrently(
            model_name='projecttrash',
            index=_claim_index('projecttrash_claim_idx'),
        ),
        *get_attachment_trash_operations(),
    ]

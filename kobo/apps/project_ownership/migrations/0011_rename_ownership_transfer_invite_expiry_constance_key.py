from django.db import migrations


def migrate_ownership_transfer_invite_expiry(apps, schema_editor):
    _rename_constance_key(
        apps,
        schema_editor,
        'PROJECT_OWNERSHIP_INVITE_EXPIRY',
        'OWNERSHIP_TRANSFER_INVITE_EXPIRY',
    )


def reverse_migrate_ownership_transfer_invite_expiry(apps, schema_editor):
    _rename_constance_key(
        apps,
        schema_editor,
        'OWNERSHIP_TRANSFER_INVITE_EXPIRY',
        'PROJECT_OWNERSHIP_INVITE_EXPIRY',
    )


class Migration(migrations.Migration):

    dependencies = [
        ('project_ownership', '0010_unique_pending_org_ownership_transfer'),
        ('constance', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(
            migrate_ownership_transfer_invite_expiry,
            reverse_code=reverse_migrate_ownership_transfer_invite_expiry,
        ),
    ]


def _rename_constance_key(apps, schema_editor, old_key: str, new_key: str):
    try:
        Constance = apps.get_model('constance', 'Constance')
    except LookupError:
        return

    db_alias = schema_editor.connection.alias
    try:
        source_config = Constance.objects.using(db_alias).get(key=old_key)
    except Constance.DoesNotExist:
        return

    Constance.objects.using(db_alias).update_or_create(
        key=new_key,
        defaults={'value': source_config.value},
    )
    source_config.delete()

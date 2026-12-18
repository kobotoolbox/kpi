from importlib import import_module

from django.core.exceptions import FieldDoesNotExist
from django.db import migrations, models
from django.db.migrations.operations import RemoveField

# PostgreSQL functions take at most 100 arguments, i.e. 50 key/value pairs
MAX_PAIRS_PER_JSONB_BUILD_OBJECT = 40


def backfill_stripe_data(apps, schema_editor):
    """
    Copy the columns that dj-stripe 0002_2_10 drops into `stripe_data`.

    dj-stripe 2.10 reads these values from `stripe_data` only, but rows that no
    sync touched since dj-stripe 2.9 still have an empty `stripe_data`. Keys
    already in `stripe_data` win over the column values. Empty columns (NULL, or
    the '' that dj-stripe 2.9 stores when Stripe sends nothing) are skipped, so
    that rows with nothing to copy, such as events, are not rewritten.
    """

    djstripe_migration = import_module('djstripe.migrations.0002_2_10').Migration
    removed_fields = {}
    for operation in djstripe_migration.operations:
        if isinstance(operation, RemoveField):
            removed_fields.setdefault(operation.model_name, []).append(operation.name)

    with schema_editor.connection.cursor() as cursor:
        for model_name, field_names in removed_fields.items():
            model = apps.get_model('djstripe', model_name)
            if not _has_field(model, 'stripe_data'):
                continue
            pairs = []
            for field_name in field_names:
                try:
                    field = model._meta.get_field(field_name)
                except FieldDoesNotExist:
                    continue
                expression = _get_json_expression(field)
                if expression:
                    pairs.append(f"'{field_name}', {expression}")
            if pairs:
                cursor.execute(_get_update_sql(model, pairs))


def _get_json_expression(field) -> str | None:
    """
    Return the SQL expression that renders the column of `field` as Stripe does.
    """

    column = f'src."{field.column}"'
    if field.many_to_many:
        return None
    if field.is_relation:
        target_column = field.target_field.column
        if target_column == 'id':
            return f'to_jsonb({column})'
        if not _has_field(field.related_model, 'id'):
            # The target has no Stripe ID, e.g. `UpcomingInvoice`
            return None
        target_table = field.related_model._meta.db_table
        return (
            f'to_jsonb((SELECT target."id" FROM "{target_table}" target '
            f'WHERE target."{target_column}" = {column}))'
        )
    if isinstance(field, models.DateTimeField):
        return f'to_jsonb(EXTRACT(EPOCH FROM {column})::bigint)'
    if type(field).__name__ == 'StripeDecimalCurrencyAmountField':
        # Stripe sends `*_decimal` amounts as strings of cents, which dj-stripe
        # stores as is, and other amounts as integers of cents, which dj-stripe
        # stores in dollars
        if field.name.endswith('_decimal'):
            return f'to_jsonb(trim_scale({column})::text)'
        return f'to_jsonb(ROUND({column} * 100)::bigint)'
    if isinstance(field, models.JSONField):
        return f'{column}::jsonb'
    return f'to_jsonb({column})'


def _get_update_sql(model, pairs: list[str]) -> str:
    """
    Return the UPDATE that adds to `stripe_data` the non-empty column values of
    `model` that it lacks.
    """

    table = model._meta.db_table
    pk_column = model._meta.pk.column
    chunks = [
        pairs[i : i + MAX_PAIRS_PER_JSONB_BUILD_OBJECT]
        for i in range(0, len(pairs), MAX_PAIRS_PER_JSONB_BUILD_OBJECT)
    ]
    backfill = ' || '.join(
        f'jsonb_build_object({", ".join(chunk)})' for chunk in chunks
    )
    return f"""
        UPDATE "{table}" AS dst
        SET stripe_data = backfilled.column_data
            || COALESCE(dst.stripe_data, '{{}}'::jsonb)
        FROM (
            SELECT pk, column_data
            FROM (
                SELECT
                    src."{pk_column}" AS pk,
                    (
                        SELECT COALESCE(jsonb_object_agg(key, value), '{{}}'::jsonb)
                        FROM jsonb_each({backfill})
                        WHERE value NOT IN ('null'::jsonb, '""'::jsonb)
                    ) AS column_data
                FROM "{table}" AS src
            ) AS non_empty
            WHERE column_data <> '{{}}'::jsonb
        ) AS backfilled
        WHERE dst."{pk_column}" = backfilled.pk
        AND NOT COALESCE(dst.stripe_data, '{{}}'::jsonb)
            ?& ARRAY(SELECT jsonb_object_keys(backfilled.column_data))
    """


def _has_field(model, name: str) -> bool:
    """
    Return whether `model` has a field called `name`.
    """

    try:
        model._meta.get_field(name)
    except FieldDoesNotExist:
        return False
    return True


class Migration(migrations.Migration):

    dependencies = [
        ('djstripe', '0001_initial'),
        ('stripe', '0005_round_float_limits_remaining'),
    ]

    run_before = [
        ('djstripe', '0002_2_10'),
    ]

    operations = [
        migrations.RunPython(backfill_stripe_data, migrations.RunPython.noop),
    ]

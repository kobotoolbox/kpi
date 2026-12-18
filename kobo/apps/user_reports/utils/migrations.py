# flake8: noqa: E501
import time

from django.conf import settings

REDIS_LOCK_KEY = 'billing_and_usage_snapshot:run_lock'
REDIS_LOCK_TTL = 300
REDIS_LOCK_ACQUIRE_TIMEOUT = 5
PG_LOCK_TIMEOUT = '30s'
POST_TERMINATE_SLEEP = 3

# used by migrations to determine if they are responsible for running CREATE_MV_SQL
# when updating the sql, add a new version to the end of the list and gate the migration
# on `if <my_new_version> == CREATE_MV_SQL_VERSIONS[-1]`
CREATE_MV_SQL_VERSIONS = ['initial', '20260807', '20261021', '20261215']

CREATE_MV_BASE_SQL = f"""
    CREATE MATERIALIZED VIEW user_reports_userreportsmv AS
    WITH user_nlp_usage AS (
        SELECT
            nuc.user_id,
            COALESCE(SUM(nuc.total_asr_seconds), 0) AS total_asr_seconds,
            COALESCE(SUM(nuc.total_mt_characters), 0) AS total_mt_characters,
            COALESCE(SUM(nuc.total_llm_requests), 0) AS total_llm_requests
        FROM trackers_nlpusagecounter nuc
        GROUP BY nuc.user_id
    ),
    user_assets AS (
        SELECT
            a.owner_id as user_id,
            COUNT(*) as total_assets,
            COUNT(*) FILTER (WHERE a._deployment_status = 'deployed') as deployed_assets
        FROM kpi_asset a
        WHERE a.pending_delete = false
        GROUP BY a.owner_id
    ),
    user_billing_periods AS (
        SELECT DISTINCT
            au.id as user_id,
            bus.billing_period_start AS current_period_start,
            bus.billing_period_end   AS current_period_end,
            bus.organization_id,
            bus.submission_limit,
            bus.storage_bytes_limit,
            bus.asr_seconds_limit,
            bus.mt_characters_limit,
            bus.llm_requests_limit,
            COALESCE(bus.total_storage_bytes, 0) as total_storage_bytes,
            COALESCE(bus.total_submission_count_all_time, 0) as total_submission_count_all_time,
            COALESCE(bus.total_submission_count_current_period, 0) as total_submission_count_current_period,
            bus.date_modified
        FROM auth_user au
        LEFT JOIN organizations_organizationuser ou ON au.id = ou.user_id
        LEFT JOIN user_reports_billingandusagesnapshot bus ON ou.organization_id = bus.organization_id
    ),
    nlp_period_agg AS (
        SELECT
            nuc.user_id,
            SUM(
                CASE WHEN nuc.date >= ubp.current_period_start AND nuc.date <= ubp.current_period_end
                     THEN nuc.total_asr_seconds ELSE 0 END
            ) AS total_nlp_usage_asr_seconds_current_period,
            SUM(
                CASE WHEN nuc.date >= ubp.current_period_start AND nuc.date <= ubp.current_period_end
                     THEN nuc.total_mt_characters ELSE 0 END
            ) AS total_nlp_usage_mt_characters_current_period,
            SUM(
                CASE WHEN nuc.date >= ubp.current_period_start AND nuc.date <= ubp.current_period_end
                     THEN nuc.total_llm_requests ELSE 0 END
            ) AS total_nlp_usage_llm_requests_current_period
        FROM trackers_nlpusagecounter nuc
        JOIN user_billing_periods ubp ON nuc.user_id = ubp.user_id
        GROUP BY nuc.user_id
    ),
    user_current_period_usage AS (
        SELECT
            ubp.user_id,
            ubp.current_period_start,
            ubp.current_period_end,
            ubp.organization_id,
            COALESCE(na.total_nlp_usage_asr_seconds_current_period, 0) AS total_nlp_usage_asr_seconds_current_period,
            COALESCE(na.total_nlp_usage_mt_characters_current_period, 0) AS total_nlp_usage_mt_characters_current_period,
            COALESCE(na.total_nlp_usage_llm_requests_current_period, 0) AS total_nlp_usage_llm_requests_current_period
        FROM user_billing_periods ubp
        LEFT JOIN nlp_period_agg na ON ubp.user_id = na.user_id
    )
    SELECT
        CONCAT(au.id::text, '-', COALESCE(org.id::text, 'orgnone')) AS id,
        ued.uid AS user_uid,
        au.id AS user_id,
        org.id AS organization_id,
        au.username,
        au.first_name,
        au.last_name,
        au.email,
        au.is_superuser,
        au.is_staff,
        au.is_active,
        TO_CHAR(au.date_joined AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS date_joined,
        TO_CHAR(
            COALESCE(ubau.date_modified, STATEMENT_TIMESTAMP()) AT TIME ZONE 'UTC',
            'YYYY-MM-DD"T"HH24:MI:SS"Z"'
        ) AS last_updated,
        CASE
            WHEN au.last_login IS NOT NULL THEN TO_CHAR(au.last_login AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
            ELSE NULL
        END AS last_login,
        EXISTS (
            SELECT 1
            FROM account_emailaddress aea
            WHERE aea.user_id = au.id
            AND aea.primary = true
            AND aea.verified = true
        ) AS validated_email,
        EXISTS (
            SELECT 1
            FROM mfa_authenticator mfa
            WHERE mfa.user_id = au.id
            AND mfa.type = 'totp'
        ) AS mfa_is_active,
        EXISTS (
            SELECT 1
            FROM socialaccount_socialaccount sa
            WHERE sa.user_id = au.id
        ) AS sso_is_active,
        EXISTS (
            SELECT 1
            FROM hub_extrauserdetail ued_tos
            WHERE ued_tos.user_id = au.id
            AND ued_tos.private_data ? 'last_tos_accept_time'
        ) AS accepted_tos,
        (
            SELECT COALESCE(
                jsonb_agg(
                    jsonb_build_object(
                        'id', s.id,
                        'provider', s.provider,
                        'uid', s.uid
                    )
                ),
                '[]'::jsonb
            )
            FROM socialaccount_socialaccount s
            WHERE s.user_id = au.id
        ) AS social_accounts,
        CASE
            WHEN org.id IS NOT NULL THEN jsonb_build_object(
                'name', org.name,
                'uid', org.id::text,
                'role', CASE
                    WHEN EXISTS (
                        SELECT 1 FROM organizations_organizationowner o
                        WHERE o.organization_user_id = ou.id
                    ) THEN 'owner'
                    WHEN ou.is_admin IS TRUE THEN 'admin'
                    ELSE 'member'
                END,
                'website', org.website
            )
            ELSE NULL
        END AS organization,
        jsonb_build_object(
            'data',
                CASE
                    WHEN ued.data IS NULL THEN NULL
                    ELSE (ued.data::jsonb - 'done_storage_limits_check')
                END,
            'date_removed',
                CASE
                    WHEN ued.date_removed IS NOT NULL
                    THEN TO_CHAR(ued.date_removed AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                    ELSE NULL
                END,
            'validated_password', COALESCE(ued.validated_password, FALSE),
            'password_date_changed',
                CASE
                    WHEN ued.password_date_changed IS NOT NULL
                    THEN TO_CHAR(ued.password_date_changed AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                    ELSE NULL
                END,
            'date_removal_requested',
                CASE
                    WHEN ued.date_removal_requested IS NOT NULL
                    THEN TO_CHAR(ued.date_removal_requested AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
                    ELSE NULL
                END
        ) AS extra_details,
        COALESCE(ua.total_assets, 0) AS asset_count,
        COALESCE(ua.deployed_assets, 0) AS active_project_count,
        ucpu.current_period_start,
        ucpu.current_period_end,
        jsonb_build_object(
            'total_nlp_usage', jsonb_build_object(
                'asr_seconds_current_period', COALESCE(ucpu.total_nlp_usage_asr_seconds_current_period, 0),
                'mt_characters_current_period', COALESCE(ucpu.total_nlp_usage_mt_characters_current_period, 0),
                'llm_requests_current_period', COALESCE(ucpu.total_nlp_usage_llm_requests_current_period, 0),
                'asr_seconds_all_time', COALESCE(unl.total_asr_seconds, 0),
                'mt_characters_all_time', COALESCE(unl.total_mt_characters, 0),
                'llm_requests_all_time', COALESCE(unl.total_llm_requests, 0)
            ),
            'total_storage_bytes', COALESCE(ubau.total_storage_bytes, 0),
            'total_submission_count', jsonb_build_object(
                'retention_days', {settings.DAILY_COUNTERS_MAX_DAYS},
                'cumulative', COALESCE(ubau.total_submission_count_all_time, 0),
                'current_period', COALESCE(ubau.total_submission_count_current_period, 0)
            ),
            'balances', jsonb_build_object(
                'submission',
                    CASE
                        WHEN ubau.submission_limit IS NULL THEN jsonb_build_object(
                            'effective_limit', null,
                            'balance_value', null,
                            'balance_percent', 0,
                            'exceeded', false
                        )
                        WHEN ubau.submission_limit = 0 THEN NULL
                        ELSE jsonb_build_object(
                            'effective_limit', ubau.submission_limit,
                            'balance_value', (ubau.submission_limit - COALESCE(ubau.total_submission_count_current_period, 0)),
                            'balance_percent',
                                ((COALESCE(ubau.total_submission_count_current_period, 0)::numeric * 100) / NULLIF(ubau.submission_limit, 0))::int,
                            'exceeded', (ubau.submission_limit - COALESCE(ubau.total_submission_count_current_period, 0)) < 0
                        )
                    END,
                'storage_bytes',
                    CASE
                        WHEN ubau.storage_bytes_limit IS NULL THEN jsonb_build_object(
                            'effective_limit', null,
                            'balance_value', null,
                            'balance_percent', 0,
                            'exceeded', false
                        )
                        WHEN ubau.storage_bytes_limit = 0 THEN NULL
                        ELSE jsonb_build_object(
                            'effective_limit', ubau.storage_bytes_limit,
                            'balance_value', (ubau.storage_bytes_limit - COALESCE(ubau.total_storage_bytes, 0)),
                            'balance_percent',
                                ((COALESCE(ubau.total_storage_bytes, 0)::numeric * 100) / NULLIF(ubau.storage_bytes_limit, 0))::int,
                            'exceeded', (ubau.storage_bytes_limit - COALESCE(ubau.total_storage_bytes, 0)) < 0
                        )
                    END,
                'asr_seconds',
                    CASE
                        WHEN ubau.asr_seconds_limit IS NULL THEN jsonb_build_object(
                            'effective_limit', null,
                            'balance_value', null,
                            'balance_percent', 0,
                            'exceeded', false
                        )
                        WHEN ubau.asr_seconds_limit = 0 THEN NULL
                        ELSE jsonb_build_object(
                            'effective_limit', ubau.asr_seconds_limit,
                            'balance_value', (ubau.asr_seconds_limit - COALESCE(ucpu.total_nlp_usage_asr_seconds_current_period, 0)),
                            'balance_percent',
                                ((COALESCE(ucpu.total_nlp_usage_asr_seconds_current_period, 0)::numeric * 100) / NULLIF(ubau.asr_seconds_limit, 0))::int,
                            'exceeded', (ubau.asr_seconds_limit - COALESCE(ucpu.total_nlp_usage_asr_seconds_current_period, 0)) < 0
                        )
                    END,
                'mt_characters',
                    CASE
                        WHEN ubau.mt_characters_limit IS NULL THEN jsonb_build_object(
                            'effective_limit', null,
                            'balance_value', null,
                            'balance_percent', 0,
                            'exceeded', false
                        )
                        WHEN ubau.mt_characters_limit = 0 THEN NULL
                        ELSE jsonb_build_object(
                            'effective_limit', ubau.mt_characters_limit,
                            'balance_value', (ubau.mt_characters_limit - COALESCE(ucpu.total_nlp_usage_mt_characters_current_period, 0)),
                            'balance_percent',
                                ((COALESCE(ucpu.total_nlp_usage_mt_characters_current_period, 0)::numeric * 100) / NULLIF(ubau.mt_characters_limit, 0))::int,
                            'exceeded', (ubau.mt_characters_limit - COALESCE(ucpu.total_nlp_usage_mt_characters_current_period, 0)) < 0
                        )
                    END,
                'llm_requests',
                    CASE
                        WHEN ubau.llm_requests_limit IS NULL THEN jsonb_build_object(
                            'effective_limit', null,
                            'balance_value', null,
                            'balance_percent', 0,
                            'exceeded', false
                        )
                        WHEN ubau.llm_requests_limit = 0 THEN NULL
                        ELSE jsonb_build_object(
                            'effective_limit', ubau.llm_requests_limit,
                            'balance_value', (ubau.llm_requests_limit - COALESCE(ucpu.total_nlp_usage_llm_requests_current_period, 0)),
                            'balance_percent',
                                ((COALESCE(ucpu.total_nlp_usage_llm_requests_current_period, 0)::numeric * 100) / NULLIF(ubau.llm_requests_limit, 0))::int,
                            'exceeded', (ubau.llm_requests_limit - COALESCE(ucpu.total_nlp_usage_llm_requests_current_period, 0)) < 0
                        )
                    END
            )
        )::jsonb AS service_usage,
        {{MV_SUBSCRIPTIONS_SELECT}}
    FROM auth_user au
    LEFT JOIN organizations_organizationuser ou ON au.id = ou.user_id
    LEFT JOIN organizations_organization org ON ou.organization_id = org.id
    {{MV_STRIPE_JOINS}}
    LEFT JOIN hub_extrauserdetail ued ON au.id = ued.user_id
    LEFT JOIN socialaccount_socialaccount sa ON au.id = sa.user_id
    LEFT JOIN user_nlp_usage unl ON au.id = unl.user_id
    LEFT JOIN user_assets ua ON au.id = ua.user_id
    LEFT JOIN user_current_period_usage ucpu ON au.id = ucpu.user_id AND ucpu.organization_id = org.id
    LEFT JOIN user_billing_periods ubau ON au.id = ubau.user_id AND ubau.organization_id = org.id
    WHERE au.id != {settings.ANONYMOUS_USER_ID}
    GROUP BY
        au.id,
        au.username,
        au.first_name,
        au.last_name,
        au.email,
        au.is_superuser,
        au.is_staff,
        au.is_active,
        ued.uid,
        ued.data,
        ued.date_removed,
        ued.validated_password,
        ued.password_date_changed,
        ued.date_removal_requested,
        org.id,
        org.name,
        au.date_joined,
        au.last_login,
        unl.total_asr_seconds,
        unl.total_mt_characters,
        unl.total_llm_requests,
        ua.total_assets,
        ua.deployed_assets,
        ou.id,
        ou.is_admin,
        ucpu.current_period_start,
        ucpu.current_period_end,
        ucpu.total_nlp_usage_asr_seconds_current_period,
        ucpu.total_nlp_usage_mt_characters_current_period,
        ucpu.total_nlp_usage_llm_requests_current_period,
        ubau.submission_limit,
        ubau.storage_bytes_limit,
        ubau.asr_seconds_limit,
        ubau.mt_characters_limit,
        ubau.llm_requests_limit,
        ubau.total_storage_bytes,
        ubau.total_submission_count_all_time,
        ubau.total_submission_count_current_period,
        ubau.date_modified;
    """

STRIPE_SUBSCRIPTIONS = """
        COALESCE(
            jsonb_agg(
                jsonb_build_object(
                    'items', (
                        SELECT jsonb_agg(
                            jsonb_build_object(
                                'id', si.id,
                                'price', jsonb_build_object(
                                    'id', pr.id,
                                    'nickname', pr.nickname,
                                    'currency', pr.currency,
                                    'type', pr.stripe_data->>'type',
                                    'recurring', pr.stripe_data->'recurring',
                                    'unit_amount', pr.stripe_data->'unit_amount',
                                    'human_readable_price',
                                    CASE
                                        WHEN jsonb_typeof(pr.stripe_data->'recurring') = 'object' THEN
                                            CONCAT(
                                                TO_CHAR((pr.stripe_data->>'unit_amount')::numeric / 100, 'FM$999,999.00'),
                                                ' USD/',
                                                pr.stripe_data->'recurring'->>'interval'
                                            )
                                        ELSE
                                            TO_CHAR((pr.stripe_data->>'unit_amount')::numeric / 100, 'FM$999,999.00')
                                    END,
                                    'metadata', pr.metadata,
                                    'active', pr.active,
                                    'product', jsonb_build_object(
                                        'id', prod.id,
                                        'name', prod.name,
                                        'description', prod.stripe_data->>'description',
                                        'type', prod.stripe_data->>'type',
                                        'metadata', prod.metadata
                                    ),
                                    'transform_quantity', pr.stripe_data->'transform_quantity'
                                ),
                                'quantity', si.stripe_data->'quantity'
                            )
                        )
                        FROM djstripe_subscriptionitem si
                        JOIN djstripe_price pr ON si.price_id = pr.djstripe_id
                        JOIN djstripe_product prod ON pr.product_id = prod.id
                        WHERE si.subscription_id = sub.id
                    ),
                    'schedule', (
                        SELECT sched.djstripe_id
                        FROM djstripe_subscriptionschedule sched
                        WHERE sched.id = COALESCE(sub.stripe_data->'schedule'->>'id', sub.stripe_data->>'schedule')
                    ),
                    'djstripe_created', sub.djstripe_created,
                    'djstripe_updated', sub.djstripe_updated,
                    'id', sub.id,
                    'livemode', sub.livemode,
                    'created', sub.created,
                    'metadata', sub.metadata,
                    'description', sub.stripe_data->>'description',
                    'application_fee_percent', sub.stripe_data->'application_fee_percent',
                    'billing_cycle_anchor', to_timestamp((sub.stripe_data->>'billing_cycle_anchor')::bigint),
                    'billing_thresholds', sub.stripe_data->'billing_thresholds',
                    'cancel_at', to_timestamp((sub.stripe_data->>'cancel_at')::bigint),
                    'cancel_at_period_end', sub.stripe_data->'cancel_at_period_end',
                    'canceled_at', to_timestamp((sub.stripe_data->>'canceled_at')::bigint),
                    'collection_method', sub.stripe_data->>'collection_method',
                    'current_period_start', to_timestamp((sub.stripe_data->>'current_period_start')::bigint),
                    'current_period_end', to_timestamp((sub.stripe_data->>'current_period_end')::bigint),
                    'days_until_due', sub.stripe_data->'days_until_due',
                    'discount', sub.stripe_data->'discount',
                    'ended_at', to_timestamp((sub.stripe_data->>'ended_at')::bigint),
                    'next_pending_invoice_item_invoice', to_timestamp((sub.stripe_data->>'next_pending_invoice_item_invoice')::bigint),
                    'pause_collection', sub.stripe_data->'pause_collection',
                    'pending_invoice_item_interval', sub.stripe_data->'pending_invoice_item_interval',
                    'pending_update', sub.stripe_data->'pending_update',
                    'proration_behavior', sub.stripe_data->>'proration_behavior',
                    'proration_date', to_timestamp((sub.stripe_data->>'proration_date')::bigint),
                    'quantity', sub.stripe_data->'quantity',
                    'start_date', to_timestamp((sub.stripe_data->>'start_date')::bigint),
                    'status', sub.stripe_data->>'status',
                    'trial_end', to_timestamp((sub.stripe_data->>'trial_end')::bigint),
                    'trial_start', to_timestamp((sub.stripe_data->>'trial_start')::bigint),
                    'djstripe_owner_account', sub.djstripe_owner_account_id,
                    'customer', cust.id,
                    'default_payment_method', COALESCE(sub.stripe_data->'default_payment_method'->>'id', sub.stripe_data->>'default_payment_method'),
                    'default_source', COALESCE(sub.stripe_data->'default_source'->>'id', sub.stripe_data->>'default_source'),
                    'latest_invoice', COALESCE(sub.stripe_data->'latest_invoice'->>'id', sub.stripe_data->>'latest_invoice'),
                    'pending_setup_intent', COALESCE(sub.stripe_data->'pending_setup_intent'->>'id', sub.stripe_data->>'pending_setup_intent'),
                    'plan', (
                        SELECT pl.djstripe_id
                        FROM djstripe_plan pl
                        WHERE pl.id = COALESCE(sub.stripe_data->'plan'->>'id', sub.stripe_data->>'plan')
                    ),
                    'default_tax_rates', (
                        SELECT
                            COALESCE(
                                jsonb_agg(
                                    jsonb_build_object(
                                        'id', tax.id,
                                        'djstripe_id', tax.djstripe_id,
                                        'description', tax.stripe_data->>'description',
                                        'display_name', tax.stripe_data->>'display_name',
                                        'inclusive', tax.stripe_data->'inclusive',
                                        'jurisdiction', tax.stripe_data->>'jurisdiction',
                                        'percentage', tax.stripe_data->'percentage',
                                        'tax_type', tax.stripe_data->>'tax_type',
                                        'active', tax.stripe_data->'active',
                                        'country', tax.stripe_data->>'country',
                                        'state', tax.stripe_data->>'state'
                                    )
                                ),
                                '[]'::jsonb
                            )
                        FROM jsonb_array_elements(
                            CASE
                                WHEN jsonb_typeof(sub.stripe_data->'default_tax_rates') = 'array'
                                THEN sub.stripe_data->'default_tax_rates'
                                ELSE '[]'::jsonb
                            END
                        ) AS tax_rate
                        JOIN djstripe_taxrate AS tax
                            ON tax.id = COALESCE(tax_rate->>'id', tax_rate #>> '{}')
                    )
                )
            ) FILTER (WHERE sub.id IS NOT NULL),
            '[]'::jsonb
        ) AS subscriptions
        """

NO_STRIPE_SUBSCRIPTIONS = """
    '[]'::jsonb AS subscriptions
    """

STRIPE_JOINS = """
    LEFT JOIN djstripe_customer cust ON cust.subscriber_id = org.id::text
    LEFT JOIN djstripe_subscription sub ON sub.customer_id = cust.id
    """

NO_STRIPE_JOINS = ''

if settings.STRIPE_ENABLED:
    MV_PARAMS = {
        'MV_STRIPE_JOINS': STRIPE_JOINS,
        'MV_SUBSCRIPTIONS_SELECT': STRIPE_SUBSCRIPTIONS,
    }
else:
    MV_PARAMS = {
        'MV_STRIPE_JOINS': NO_STRIPE_JOINS,
        'MV_SUBSCRIPTIONS_SELECT': NO_STRIPE_SUBSCRIPTIONS,
    }

CREATE_MV_SQL = CREATE_MV_BASE_SQL.format(**MV_PARAMS)


def drop_mv(apps, schema_editor):
    from django.core.cache import cache

    lock = None
    acquired = False
    try:
        lock = cache.lock(REDIS_LOCK_KEY, timeout=REDIS_LOCK_TTL)
    except Exception:
        lock = None

    try:
        if lock is not None:
            try:
                acquired = lock.acquire(
                    blocking=True, blocking_timeout=REDIS_LOCK_ACQUIRE_TIMEOUT
                )
            except Exception:
                acquired = False

        with schema_editor.connection.cursor() as cursor:
            if not acquired:
                terminate_backends_touching_mv(cursor)
                time.sleep(POST_TERMINATE_SLEEP)
                if lock is not None:
                    try:
                        acquired = lock.acquire(
                            blocking=True,
                            blocking_timeout=REDIS_LOCK_ACQUIRE_TIMEOUT,
                        )
                    except Exception:
                        acquired = False

            # Safety net: kill any stray backend still holding a lock on the
            # MV now that we control the Redis lock - just in case.
            terminate_backends_touching_mv(cursor)

            cursor.execute(f"SET lock_timeout = '{PG_LOCK_TIMEOUT}'")
            try:
                cursor.execute(DROP_INDEXES_SQL)
                cursor.execute(DROP_MV_SQL)
            finally:
                cursor.execute('RESET lock_timeout')
    finally:
        if acquired and lock is not None:
            try:
                lock.release()
            except Exception:
                pass


def reschedule_lrm_recreate(apps, schema_editor):
    LongRunningMigration = apps.get_model(
        'long_running_migrations', 'LongRunningMigration'
    )
    LongRunningMigration.objects.filter(name='0019_recreate_user_reports_mv').update(
        status='created'
    )


def terminate_backends_touching_mv(cursor):
    """
    Terminate any backend currently refreshing or holding a lock on
    user_reports_userreportsmv. The MV is about to be dropped so losing an
    in-flight refresh is harmless; killing the backend forces the Celery
    snapshot task to release its Redis lock via its `finally` block.

    `pg_stat_activity` covers every database of the server, so only the
    current one is targeted. Otherwise, parallel test runs, each migrating
    its own database, kill each other's connections (this very query matches
    its own `ILIKE` pattern).
    """
    cursor.execute("""
        SELECT pg_terminate_backend(pid)
        FROM pg_stat_activity
        WHERE pid <> pg_backend_pid()
          AND datname = current_database()
          AND (
              query ILIKE '%%REFRESH MATERIALIZED VIEW%%user_reports_userreportsmv%%'
              OR pid IN (
                  SELECT l.pid
                  FROM pg_locks l
                  JOIN pg_class c ON l.relation = c.oid
                  WHERE c.relname = 'user_reports_userreportsmv'
              )
          );
        """)

DROP_MV_SQL = """
    DROP MATERIALIZED VIEW IF EXISTS user_reports_userreportsmv;
    """

CREATE_INDEXES_SQL = """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reports_mv_id ON user_reports_userreportsmv (id);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reports_mv_user_org ON user_reports_userreportsmv (user_id, organization_id);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_user_reports_mv_username_id ON user_reports_userreportsmv (username, id);
    """
DROP_INDEXES_SQL = """
        DROP INDEX IF EXISTS idx_user_reports_mv_username_id;
        DROP INDEX IF EXISTS idx_user_reports_mv_user_org;
        DROP INDEX IF EXISTS idx_user_reports_mv_id;
    """

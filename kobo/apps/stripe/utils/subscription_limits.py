from copy import deepcopy
from math import inf
from types import MappingProxyType
from typing import Optional

from django.apps import apps
from django.conf import settings
from django.db.models import F, Max, Q, QuerySet, Window
from django.db.models.functions import Coalesce

from kobo.apps.organizations.constants import USAGE_TYPES_WITH_COUNTERS, UsageType
from kobo.apps.organizations.models import Organization, OrganizationUsageLimit
from kobo.apps.organizations.types import UsageLimits
from kobo.apps.stripe.constants import ACTIVE_STRIPE_STATUSES
from kobo.apps.stripe.utils.import_management import requires_stripe
from kpi.utils.log import logging


def _get_default_usage_limits():
    limits = {f'{usage_type}_limit': inf for usage_type, _ in USAGE_TYPES_WITH_COUNTERS}
    limits['log_lookback_days_limit'] = min(
        settings.PROJECT_HISTORY_LOG_LIFESPAN, settings.ACCESS_LOG_LIFESPAN
    )
    return limits


def get_limit_key(usage_type: UsageType) -> str:
    return f'{usage_type}_limit'


def _get_subscription_metadata_fields_for_usage_type(usage_type: UsageType):
    limit_key = get_limit_key(usage_type)
    return (
        f'items__price__metadata__{limit_key}',
        f'items__price__product__metadata__{limit_key}',
    )


def get_default_add_on_limits():
    return {
        f'{UsageType.SUBMISSION}_limit': 0,
        f'{UsageType.ASR_SECONDS}_limit': 0,
        f'{UsageType.MT_CHARACTERS}_limit': 0,
        f'{UsageType.LLM_REQUESTS}_limit': 0,
        f'{UsageType.LOG_LOOKBACK_DAYS}_limit': 0,
    }


@requires_stripe
def get_default_plan_name(**kwargs) -> Optional[str]:
    Product = kwargs['product_model']
    default_plan = (
        Product.objects.filter(metadata__default_free_plan='true')
        .values('name')
        .first()
    )
    if default_plan is not None:
        return default_plan['name']


@requires_stripe
def get_organization_subscription_limit(
    organization: Organization, usage_type: UsageType, **kwargs
) -> int | float:
    """
    Get organization plan limit for a given usage type,
    will fall back to infinite value if no subscription or
    default free tier plan found.
    """
    include_storage_addons = usage_type == UsageType.STORAGE_BYTES
    return (
        get_organizations_subscription_limits([organization], include_storage_addons)
        .get(organization.id, {})
        .get(f'{usage_type}_limit')
    )


@requires_stripe
def get_organizations_subscription_limits(
    organizations: list[Organization] = None,
    include_storage_addons: bool = True,
    **kwargs,
) -> dict[str, UsageLimits]:
    """
    Return the all usage limits for given organizations based on their recurring
    subscriptions.

    To determine an organization's limits:
    1. Get the most recent active plans and storage addons
    2. If there is an active plan, set the limits to the limits of the plan
    3. If there is no active plan, set the limits to the limits of the default plan
    4. If there is a storage addon, update the storage limit to
     max(storage addon, existing limit)

    Example result:
    { 'org1':
        {
            'storage_bytes_limit': inf,
            'submission_limit': 5000,
            'mt_characters_limit': 72000,
            'asr_seconds_limit': 6000,
        },
        ...
    }

    :param organizations: List of organizations to use. Gets all orgs if not provided.
    :param include_storage_addons: bool. Include storage addons in the calculation
    """
    Product = kwargs['product_model']

    # determine which orgs we care about and get their ids
    if organizations is not None:
        all_org_ids = [org.id for org in organizations]
    else:
        # Avoid loading millions of full Organization instances just to read ids.
        all_org_ids = list(Organization.objects.values_list('id', flat=True))

    # get paid subscription limits; pass None through when we want all orgs so
    # `get_paid_subscription_limits` skips building a giant IN clause
    subscription_limits = get_paid_subscription_limits(
        all_org_ids if organizations is not None else None
    )
    subscription_limits_by_org_id = {}
    for row in subscription_limits:
        row_limits = subscription_limits_by_org_id.get(row['org_id'], {})
        if row['product_type'] == 'plan':
            row_limits = {
                f'{usage_type}_limit': row[f'{usage_type}_limit']
                for usage_type, _ in UsageType.choices
            }
        elif row['product_type'] == 'addon':
            row_limits['addon_storage_limit'] = row[f'{UsageType.STORAGE_BYTES}_limit']
        subscription_limits_by_org_id[row['org_id']] = row_limits

    storage_limit = get_limit_key(UsageType.STORAGE_BYTES)
    submission_limit = get_limit_key(UsageType.SUBMISSION)
    characters_limit = get_limit_key(UsageType.MT_CHARACTERS)
    seconds_limit = get_limit_key(UsageType.ASR_SECONDS)
    requests_limit = get_limit_key(UsageType.LLM_REQUESTS)
    log_access_limit = get_limit_key(UsageType.LOG_LOOKBACK_DAYS)
    # Anyone who does not have a subscription is on the free tier plan by default
    default_plan = (
        Product.objects.filter(metadata__default_free_plan='true')
        .values(
            storage_bytes_limit=F(f'metadata__{storage_limit}'),
            submission_limit=F(f'metadata__{submission_limit}'),
            mt_characters_limit=F(f'metadata__{characters_limit}'),
            asr_seconds_limit=F(f'metadata__{seconds_limit}'),
            llm_requests_limit=F(f'metadata__{requests_limit}'),
            log_lookback_days_limit=F(f'metadata__{log_access_limit}'),
        )
        .first()
    ) or {}
    default_plan_limits = {}
    for usage_type, _ in UsageType.choices:
        limit_key = f'{usage_type}_limit'
        default_limit = default_plan.get(limit_key)
        if default_limit is None and usage_type != UsageType.LOG_LOOKBACK_DAYS:
            default_plan_limits[limit_key] = 'unlimited'
        elif default_limit is None and usage_type == UsageType.LOG_LOOKBACK_DAYS:
            default_plan_limits[limit_key] = min(
                settings.ACCESS_LOG_LIFESPAN, settings.PROJECT_HISTORY_LOG_LIFESPAN
            )
        else:
            default_plan_limits[limit_key] = default_limit

    # The vast majority of orgs have no subscription row and therefore identical,
    # pure default limits: build them once and share one read-only mapping across
    # all such orgs instead of allocating millions of identical dicts.
    default_limits = MappingProxyType(
        {
            f'{usage_type}_limit': determine_limit(
                usage_type,
                None,
                None,
                default_plan_limits[f'{usage_type}_limit'],
                include_storage_addons,
            )
            for usage_type, _ in UsageType.choices
        }
    )

    results = {}
    for org_id in all_org_ids:
        org_subscription = subscription_limits_by_org_id.get(org_id)
        if org_subscription is None:
            results[org_id] = default_limits
            continue
        all_org_limits = {}
        for usage_type, _ in UsageType.choices:
            plan_limit = org_subscription.get(f'{usage_type}_limit')
            addon_limit = org_subscription.get('addon_storage_limit')
            default_limit = default_plan_limits[f'{usage_type}_limit']
            limit = determine_limit(
                usage_type,
                plan_limit,
                addon_limit,
                default_limit,
                include_storage_addons,
            )
            all_org_limits[f'{usage_type}_limit'] = limit
        results[org_id] = all_org_limits

    return results


def _apply_manual_usage_limits(effective_limits, organizations):
    """
    Replace plan limits with numbers set on `OrganizationUsageLimit`.

    A blank field keeps the plan value, or unlimited when Stripe is off.
    The number is the cap for that type. It is not added to the plan.
    """
    manual_limits = OrganizationUsageLimit.objects.all()
    if organizations is not None:
        manual_limits = manual_limits.filter(
            organization_id__in=[org.id for org in organizations]
        )
    for manual_limit in manual_limits.iterator():
        applied = manual_limit.applied_limits()
        if not applied:
            continue
        base = effective_limits.get(manual_limit.organization_id)
        if base is None:
            continue
        updated = dict(base)
        updated.update(applied)
        effective_limits[manual_limit.organization_id] = updated
    return effective_limits


def get_organizations_effective_limits(
    organizations: list[Organization] = None,
    include_storage_addons=True,
    include_onetime_addons=True,
) -> dict[str, UsageLimits]:
    """
    Return the all usage limits for given organizations based on their recurring
    subscriptions and one-time addons. If Stripe is not enabled, returns inf for
    all limits. A manual `OrganizationUsageLimit` value replaces the plan for
    that usage type in either case.

    Example result:
    { 'org1':
        {
            'storage_limit': inf,
            'submission_limit': 5000,
            'characters_limit': 72000,
            'seconds_limit': 6000,
        },
        ...
    }

    :param organizations: List of organizations to use. Gets all orgs if not provided.
    :param include_storage_addons: bool. Include storage addons in the calculation
    :param include_onetime_addons: bool. Include onetime addons in the calculation
    """

    if not settings.STRIPE_ENABLED:
        if organizations is not None:
            org_ids = [org.id for org in organizations]
        else:
            # Avoid loading millions of full Organization instances just to read ids.
            org_ids = Organization.objects.values_list('id', flat=True).iterator()
        # Share one read-only default-limits mapping across all orgs.
        shared_default_limits = MappingProxyType(_get_default_usage_limits())
        return _apply_manual_usage_limits(
            {org_id: shared_default_limits for org_id in org_ids},
            organizations,
        )

    effective_limits = get_organizations_subscription_limits(
        include_storage_addons=include_storage_addons, organizations=organizations
    )
    if include_onetime_addons:
        PlanAddOn = apps.get_model('stripe', 'PlanAddOn')  # noqa
        # `addon_limits` is keyed only by the (small) set of orgs holding addons.
        addon_limits = PlanAddOn.get_organizations_totals(organizations=organizations)
        for org_id, org_addons in addon_limits.items():
            limits = effective_limits.get(org_id)
            if limits is None:
                continue
            # `limits` may be the read-only default mapping shared across orgs;
            # copy before mutating (`dict()` first: deepcopy rejects mappingproxy)
            limits = deepcopy(dict(limits))
            for usage_type, _ in UsageType.choices:
                addon = org_addons.get(f'total_{usage_type}_limit', 0)
                limits[f'{usage_type}_limit'] += addon
            effective_limits[org_id] = limits
    return _apply_manual_usage_limits(effective_limits, organizations)


@requires_stripe
def get_paid_subscription_limits(
    organization_ids: list[str] | None = None, **kwargs
) -> QuerySet:
    """
    Return the most recent limits for all usage types for given organizations based on
    their most recent subscriptions. If they have both a regular plan and an addon,
    returns a row for both. If no organization list is provided, information will be
    fetched for all subscriptions.

    Only works when Stripe is enabled.
    """
    Subscription = kwargs['subscription_model']

    price_storage_key, product_storage_key = (
        _get_subscription_metadata_fields_for_usage_type(UsageType.STORAGE_BYTES)
    )
    price_submission_key, product_submission_key = (
        _get_subscription_metadata_fields_for_usage_type(UsageType.SUBMISSION)
    )
    price_characters_key, product_characters_key = (
        _get_subscription_metadata_fields_for_usage_type(UsageType.MT_CHARACTERS)
    )
    price_seconds_key, product_seconds_key = (
        _get_subscription_metadata_fields_for_usage_type(UsageType.ASR_SECONDS)
    )
    price_requests_key, product_requests_key = (
        _get_subscription_metadata_fields_for_usage_type(UsageType.LLM_REQUESTS)
    )
    price_lookback_days_key, product_lookback_days_key = (
        _get_subscription_metadata_fields_for_usage_type(UsageType.LOG_LOOKBACK_DAYS)
    )

    subscription_filter = Q(status__in=ACTIVE_STRIPE_STATUSES) & Q(
        items__price__product__metadata__product_type__in=['plan', 'addon']
    )
    # Restrict to the requested orgs only when a list is given: a multi-million-element
    # `subscriber_id__in` IN clause is a multi-MB SQL string. `None` means all.
    if organization_ids is not None:
        subscription_filter &= Q(customer__subscriber_id__in=organization_ids)

    active_subscriptions = Subscription.objects.filter(subscription_filter)

    most_recent_subs = (
        active_subscriptions.values(
            org_id=F('customer__subscriber_id'),
            storage_bytes_limit=Coalesce(F(price_storage_key), F(product_storage_key)),
            submission_limit=Coalesce(
                F(price_submission_key), F(product_submission_key)
            ),
            asr_seconds_limit=Coalesce(F(price_seconds_key), F(product_seconds_key)),
            mt_characters_limit=Coalesce(
                F(price_characters_key), F(product_characters_key)
            ),
            llm_requests_limit=Coalesce(F(price_requests_key), F(product_requests_key)),
            log_lookback_days_limit=Coalesce(
                F(price_lookback_days_key), F(product_lookback_days_key)
            ),
            sub_start_date=F('start_date'),
            product_type=F('items__price__product__metadata__product_type'),
        )
        .annotate(
            # find the most recent one
            most_recent_plan=Window(
                expression=Max('sub_start_date', filter=Q(product_type='plan')),
                partition_by=F('org_id'),
                order_by='org_id',
            ),
            most_recent_addon=Window(
                expression=Max('sub_start_date', filter=Q(product_type='addon')),
                partition_by=F('org_id'),
                order_by='org_id',
            ),
        )
        .filter(
            # most recent full plan
            (Q(sub_start_date=F('most_recent_plan')) & Q(product_type='plan'))
            # most recent addon
            | (Q(sub_start_date=F('most_recent_addon')) & Q(product_type='addon'))
            # handle dates being null
            | (
                Q(sub_start_date__isnull=True)
                & Q(most_recent_addon__isnull=True)
                & Q(product_type='plan')
            )
            | (
                Q(sub_start_date__isnull=True)
                & Q(most_recent_addon__isnull=True)
                & Q(product_type='addon')
            )
        )
    )
    return most_recent_subs


@requires_stripe
def get_plan_name(organization: Organization, **kwargs) -> str | None:
    Subscription = kwargs['subscription_model']
    subscriptions = Subscription.objects.filter(
        customer__subscriber_id=organization.id,
        status__in=ACTIVE_STRIPE_STATUSES,
    )

    unique_plans = set()
    for subscription in subscriptions:
        unique_plans.add(subscription.plan)

    # Make sure plans come before addons
    plan_list = sorted(
        unique_plans,
        key=lambda plan: plan.product.metadata.get('product_type', '') == 'plan',
        reverse=True,
    )
    plan_name = ' and '.join([plan.product.name for plan in plan_list])
    if plan_name is None or plan_name == '':
        plan_name = get_default_plan_name()
    return plan_name


def determine_limit(
    usage_type: UsageType,
    plan_limit,
    addon_limit,
    default_limit,
    include_storage_addons,
) -> float:
    # 1. do we have a regular subscription plan?
    limit = plan_limit or default_limit or inf
    # "unlimited" -> inf
    parseable_subscription_limit = True
    if limit == 'unlimited':
        subscription_limit = inf
    # convert string to float, or inf if unparseable
    else:
        try:
            subscription_limit = float(limit)
        except ValueError:
            subscription_limit = inf
            parseable_subscription_limit = False

    # for storage, factor in addons if specified
    if usage_type == UsageType.STORAGE_BYTES and include_storage_addons:
        if addon_limit == 'unlimited':
            addon_limit = inf
        elif not addon_limit:
            addon_limit = subscription_limit
        else:
            try:
                addon_limit = int(addon_limit)
            except (ValueError, TypeError):
                if parseable_subscription_limit:
                    logging.warning(
                        f'Cannot convert addon limit {addon_limit}'
                        ' to float. Defaulting to subscription limit.'
                    )
                    return subscription_limit
                else:
                    logging.warning(
                        f'Cannot convert subscription limit {limit} or '
                        f'addon limit {addon_limit}'
                        ' to float. Defaulting to inf.'
                    )
                    return inf

        # if we've reached this point, we were able to parse the addon limit
        if not parseable_subscription_limit:
            logging.warning(
                f'Cannot convert subscription limit {subscription_limit} to float. '
                'Defaulting to addon limit.'
            )
            return addon_limit
        if addon_limit > subscription_limit:
            return addon_limit
    if not parseable_subscription_limit:
        logging.warning(
            f'Cannot convert subscription limit {limit} to float. Defaulting to inf.'
        )
    return subscription_limit

from decimal import Decimal
from typing import Any, Dict

from django.utils.translation import gettext as t
from djstripe import enums
from djstripe.models import (
    Plan,
    Price,
    Product,
    Subscription,
    SubscriptionItem,
    SubscriptionSchedule,
    TaxRate,
)
from djstripe.utils import convert_tstamp
from drf_spectacular.utils import OpenApiTypes, extend_schema_field
from rest_framework import serializers

from kobo.apps.stripe.models import PlanAddOn
from kpi.schema_extensions.v2.stripe.schema import (
    INTERVAL_ENUM,
    PRICE_TYPE_ENUM,
    PRODUCT_TYPE_ENUM,
    SUBSCRIPTION_SCHEDULE_PHASES_SCHEMA,
    USAGE_TYPE_ENUM,
)

# Bounds of the integer columns that dj-stripe 2.10 replaced with `stripe_data`
INT32_RANGE = {'min_value': -(2**31), 'max_value': 2**31 - 1}
INT64_RANGE = {'min_value': -(2**63), 'max_value': 2**63 - 1}
POSITIVE_INT32_RANGE = {'min_value': 0, 'max_value': 2**31 - 1}


class StripeDataPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField):
    """
    Serialize a dj-stripe object that `stripe_data` references by its Stripe ID,
    or embeds, as its dj-stripe primary key.
    """

    def to_representation(self, value):
        return (
            self.get_queryset()
            .filter(id=_get_stripe_id(value))
            .values_list('pk', flat=True)
            .first()
        )

    def use_pk_only_optimization(self):
        return False


class StripeIdField(serializers.CharField):
    """
    Serialize a Stripe object that `stripe_data` references by its ID, or embeds,
    as its Stripe ID.
    """

    def to_representation(self, value):
        return super().to_representation(_get_stripe_id(value))


class StripeTimestampField(serializers.DateTimeField):
    """
    Serialize a Stripe timestamp, which dj-stripe returns either as an epoch or as
    a datetime.
    """

    def to_representation(self, value):
        if isinstance(value, int):
            value = convert_tstamp(value)
        return super().to_representation(value)


class OneTimeAddOnSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlanAddOn
        fields = (
            'id',
            'created',
            'is_available',
            'usage_limits',
            'total_usage_limits',
            'limits_remaining',
            'organization',
            'product',
        )


class BaseProductSerializer(serializers.ModelSerializer):
    description = serializers.CharField(
        allow_blank=True, allow_null=True, required=False
    )
    metadata = serializers.SerializerMethodField()
    type = serializers.ChoiceField(choices=PRODUCT_TYPE_ENUM)

    class Meta:
        model = Product
        fields = ('id', 'name', 'description', 'type', 'metadata')

    def get_metadata(self, obj) -> Dict[str, str]:
        return obj.metadata


class RecurringSerializer(serializers.Serializer):
    interval = serializers.ChoiceField(choices=INTERVAL_ENUM)
    interval_count = serializers.IntegerField()
    meter = serializers.CharField(required=False, allow_null=True)
    usage_type = serializers.ChoiceField(choices=USAGE_TYPE_ENUM)


class BasePriceSerializer(serializers.ModelSerializer):
    human_readable_price = serializers.SerializerMethodField()
    recurring = RecurringSerializer(required=True, allow_null=True)
    type = serializers.ChoiceField(choices=PRICE_TYPE_ENUM)
    unit_amount = serializers.IntegerField(
        allow_null=True, required=False, **INT64_RANGE
    )

    class Meta:
        model = Price
        fields = (
            'id',
            'nickname',
            'currency',
            'type',
            'recurring',
            'unit_amount',
            'human_readable_price',
            'active',
            'metadata',
        )

    @extend_schema_field(OpenApiTypes.STR)
    def get_human_readable_price(self, obj):
        return obj.human_readable_price


class PriceIdSerializer(serializers.Serializer):
    price_id = serializers.SlugRelatedField(
        'id',
        queryset=Price.objects.filter(active=True, product__active=True),
        required=True,
        allow_empty=False,
    )

    class Meta:
        model = Price
        fields = ('id',)


class ChangePlanSerializer(PriceIdSerializer):
    subscription_id = serializers.SlugRelatedField(
        'id',
        queryset=Subscription.objects.filter(
            stripe_data__status__in=['active'],
        ),
        required=True,
        allow_empty=False,
    )
    quantity = serializers.IntegerField(required=False, default=1, min_value=1)

    class Meta:
        model = Subscription
        fields = ('id',)


class CustomerPortalSerializer(serializers.Serializer):
    organization_id = serializers.CharField(required=True)
    price_id = serializers.SlugRelatedField(
        'id',
        queryset=Price.objects.all(),
        required=False,
        allow_empty=True,
    )
    quantity = serializers.IntegerField(required=False, default=1, min_value=1)

    def validate_organization_id(self, organization_id):
        if organization_id.startswith('org'):
            return organization_id
        raise serializers.ValidationError(t('Invalid organization ID'))

    class Meta:
        model = Price
        fields = ('id',)


class CustomerPortalGetQuerySerializer(serializers.Serializer):
    organization_id = serializers.CharField(required=True)

    def validate_organization_id(self, organization_id):
        if organization_id.startswith('org'):
            return organization_id
        raise serializers.ValidationError(t('Invalid organization ID'))


class CustomerAddressSerializer(serializers.Serializer):
    city = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    country = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    line1 = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    line2 = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    postal_code = serializers.CharField(
        allow_null=True, required=False, allow_blank=True
    )
    state = serializers.CharField(allow_null=True, required=False, allow_blank=True)


class BillingCycleInfoSerializer(serializers.Serializer):
    billing_cycle_anchor = serializers.DateTimeField(allow_null=True, required=False)
    current_period_start = serializers.DateTimeField(allow_null=True, required=False)
    current_period_end = serializers.DateTimeField(allow_null=True, required=False)
    interval = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    status = serializers.CharField(allow_null=True, required=False, allow_blank=True)


class CustomerBillingDetailsResponseSerializer(serializers.Serializer):
    id = serializers.CharField()
    name = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    email = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    phone = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    address = CustomerAddressSerializer(allow_null=True, required=False)
    balance = serializers.IntegerField(allow_null=True, required=False)
    currency = serializers.CharField(allow_null=True, required=False, allow_blank=True)
    billing_cycle_info = BillingCycleInfoSerializer(allow_null=True, required=False)
    url = serializers.CharField(allow_null=True, required=False, allow_blank=True)


class CheckoutLinkSerializer(PriceIdSerializer):
    organization_id = serializers.CharField(required=False)
    quantity = serializers.IntegerField(required=False, default=1, min_value=1)


class PriceSerializer(BasePriceSerializer):
    transform_quantity = serializers.JSONField(allow_null=True, required=False)

    class Meta(BasePriceSerializer.Meta):
        fields = (
            'id',
            'nickname',
            'currency',
            'type',
            'recurring',
            'unit_amount',
            'human_readable_price',
            'metadata',
            'active',
            'product',
            'transform_quantity',
        )


class PriceWithProductSerializer(PriceSerializer):
    product = BaseProductSerializer()


class ProductSerializer(BaseProductSerializer):
    prices = PriceSerializer(many=True)

    class Meta(BaseProductSerializer.Meta):
        fields = ('id', 'name', 'description', 'type', 'prices', 'metadata')


class SubscriptionItemSerializer(serializers.ModelSerializer):
    price = PriceWithProductSerializer()
    quantity = serializers.IntegerField(
        allow_null=True, required=False, **POSITIVE_INT32_RANGE
    )

    class Meta:
        model = SubscriptionItem
        fields = ('id', 'price', 'quantity')


class SubscriptionScheduleSerializer(serializers.ModelSerializer):
    phases = serializers.SerializerMethodField()

    class Meta:
        model = SubscriptionSchedule
        fields = ('phases', 'status')
        read_only_fields = ('phases', 'status')

    def get_attribute(self, subscription):
        # `Subscription.schedule` returns the Stripe ID of the schedule, or the
        # schedule itself if Stripe expanded it
        schedule_id = _get_stripe_id(super().get_attribute(subscription))
        if not schedule_id:
            return None
        return SubscriptionSchedule.objects.filter(id=schedule_id).first()

    @extend_schema_field(SUBSCRIPTION_SCHEDULE_PHASES_SCHEMA)
    def get_phases(self, obj) -> list[dict[str, Any]] | None:
        return obj.phases


class SubscriptionSerializer(serializers.ModelSerializer):
    items = SubscriptionItemSerializer(many=True)
    schedule = SubscriptionScheduleSerializer(allow_null=True)
    application_fee_percent = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal('0'),
        max_value=Decimal('100'),
        required=True,
        allow_null=True,
    )
    description = serializers.CharField(
        source='stripe_data.description',
        allow_blank=True,
        allow_null=True,
        required=False,
    )
    billing_cycle_anchor = StripeTimestampField(allow_null=True, required=False)
    billing_thresholds = serializers.JSONField(allow_null=True, required=False)
    cancel_at = StripeTimestampField(allow_null=True, required=False)
    cancel_at_period_end = serializers.BooleanField(required=False)
    canceled_at = StripeTimestampField(allow_null=True, required=False)
    collection_method = serializers.ChoiceField(
        choices=enums.InvoiceCollectionMethod.choices
    )
    current_period_end = StripeTimestampField()
    current_period_start = StripeTimestampField()
    days_until_due = serializers.IntegerField(
        allow_null=True, required=False, **INT32_RANGE
    )
    discount = serializers.JSONField(allow_null=True, required=False)
    ended_at = StripeTimestampField(allow_null=True, required=False)
    next_pending_invoice_item_invoice = StripeTimestampField(
        allow_null=True, required=False
    )
    pause_collection = serializers.JSONField(allow_null=True, required=False)
    pending_invoice_item_interval = serializers.JSONField(
        allow_null=True, required=False
    )
    pending_update = serializers.JSONField(allow_null=True, required=False)
    proration_behavior = serializers.ChoiceField(
        choices=enums.SubscriptionProrationBehavior.choices,
        source='stripe_data.proration_behavior',
        allow_blank=True,
        required=False,
    )
    proration_date = StripeTimestampField(
        source='stripe_data.proration_date', allow_null=True, required=False
    )
    quantity = serializers.IntegerField(allow_null=True, required=False, **INT32_RANGE)
    start_date = StripeTimestampField(allow_null=True, required=False)
    status = serializers.ChoiceField(choices=enums.SubscriptionStatus.choices)
    trial_end = StripeTimestampField(allow_null=True, required=False)
    trial_start = StripeTimestampField(allow_null=True, required=False)
    default_payment_method = StripeIdField(allow_null=True, required=False)
    default_source = StripeIdField(allow_null=True, required=False)
    latest_invoice = StripeIdField(allow_null=True, required=False)
    pending_setup_intent = StripeIdField(allow_null=True, required=False)
    plan = StripeDataPrimaryKeyRelatedField(
        queryset=Plan.objects.all(), allow_null=True, required=False
    )
    default_tax_rates = StripeDataPrimaryKeyRelatedField(
        queryset=TaxRate.objects.all(), many=True, required=False
    )

    class Meta:
        model = Subscription
        fields = (
            'items',
            'schedule',
            'application_fee_percent',
            'djstripe_created',
            'djstripe_updated',
            'stripe_data',
            'id',
            'livemode',
            'created',
            'metadata',
            'description',
            'billing_cycle_anchor',
            'billing_thresholds',
            'cancel_at',
            'cancel_at_period_end',
            'canceled_at',
            'collection_method',
            'current_period_end',
            'current_period_start',
            'days_until_due',
            'discount',
            'ended_at',
            'next_pending_invoice_item_invoice',
            'pause_collection',
            'pending_invoice_item_interval',
            'pending_update',
            'proration_behavior',
            'proration_date',
            'quantity',
            'start_date',
            'status',
            'trial_end',
            'trial_start',
            'djstripe_owner_account',
            'customer',
            'default_payment_method',
            'default_source',
            'latest_invoice',
            'pending_setup_intent',
            'plan',
            'default_tax_rates',
        )


def _get_stripe_id(value: dict | str | None) -> str | None:
    """
    Return the Stripe ID of an object that `stripe_data` references by its ID,
    or embeds.
    """

    if isinstance(value, dict):
        return value.get('id')
    return value

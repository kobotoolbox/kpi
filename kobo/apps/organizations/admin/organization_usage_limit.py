from django.contrib import admin
from django_request_cache import cache_for_request

from kobo.apps.organizations.constants import UsageType
from kobo.apps.organizations.models import OrganizationUsageLimit
from kpi.utils.usage_calculator import ServiceUsageCalculator


class OrganizationUsageLimitInline(admin.StackedInline):
    model = OrganizationUsageLimit
    extra = 1
    max_num = 1
    verbose_name_plural = 'Manual usage limits'
    fields = (
        'submission_limit',
        'storage_bytes_limit',
        'asr_seconds_limit',
        'mt_characters_limit',
        'llm_requests_limit',
        'log_lookback_days_limit',
    )


@admin.register(OrganizationUsageLimit)
class OrganizationUsageLimitAdmin(admin.ModelAdmin):
    list_display = (
        'organization',
        'submission_limit',
        'storage_bytes_limit',
        'asr_seconds_limit',
        'mt_characters_limit',
        'llm_requests_limit',
    )
    search_fields = ('organization__name', 'organization__id')
    autocomplete_fields = ('organization',)
    readonly_fields = (
        'submission_balance',
        'storage_balance',
        'asr_balance',
        'mt_balance',
        'llm_balance',
    )
    fieldsets = (
        (
            None,
            {
                'description': (
                    'A number is the cap for that usage type and replaces a '
                    'Stripe plan value. Leave a field blank for no manual cap. '
                    'Turn on Usage limit enforcement in Config to block new '
                    'submissions and NLP once a cap is passed. Balances below '
                    'update from current usage either way.'
                ),
                'fields': (
                    'organization',
                    'submission_limit',
                    'submission_balance',
                    'storage_bytes_limit',
                    'storage_balance',
                    'asr_seconds_limit',
                    'asr_balance',
                    'mt_characters_limit',
                    'mt_balance',
                    'llm_requests_limit',
                    'llm_balance',
                    'log_lookback_days_limit',
                ),
            },
        ),
    )

    @admin.display(description='Submission balance')
    def submission_balance(self, obj):
        return _format_balance(obj, UsageType.SUBMISSION)

    @admin.display(description='Storage balance')
    def storage_balance(self, obj):
        return _format_balance(obj, UsageType.STORAGE_BYTES)

    @admin.display(description='Transcription balance')
    def asr_balance(self, obj):
        return _format_balance(obj, UsageType.ASR_SECONDS)

    @admin.display(description='Translation balance')
    def mt_balance(self, obj):
        return _format_balance(obj, UsageType.MT_CHARACTERS)

    @admin.display(description='LLM balance')
    def llm_balance(self, obj):
        return _format_balance(obj, UsageType.LLM_REQUESTS)


def _format_balance(usage_limit, usage_type: UsageType) -> str:
    if usage_limit is None or not usage_limit.organization_id:
        return '-'
    owner = usage_limit.organization.owner_user_object
    if owner is None:
        return 'No organization owner'
    balance = _usage_balances(owner).get(usage_type)
    if not balance:
        return 'Unlimited'
    state = 'over limit' if balance['exceeded'] else 'within limit'
    return (
        f'{balance["balance_value"]} remaining of {balance["effective_limit"]}'
        f' ({balance["balance_percent"]}% used, {state})'
    )


@cache_for_request
def _usage_balances(user):
    return ServiceUsageCalculator(user).get_usage_balances()

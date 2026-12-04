from math import inf

import pytest
from constance.test import override_config
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.organizations.constants import UsageType
from kobo.apps.organizations.models import OrganizationUsageLimit
from kobo.apps.stripe.utils.limit_enforcement import raise_if_usage_limit_exceeded
from kobo.apps.stripe.utils.subscription_limits import (
    get_organizations_effective_limits,
)
from kobo.apps.trackers.models import NLPUsageCounter
from kpi.exceptions import UsageLimitExceededException
from kpi.utils.usage_calculator import ServiceUsageCalculator


class ManualUsageLimitTestCase(TestCase):
    fixtures = ['test_data']

    def setUp(self):
        cache.clear()
        self.user = User.objects.get(username='someuser')
        self.organization = self.user.organization

    @override_settings(STRIPE_ENABLED=False)
    def test_set_field_caps_that_type_and_blank_fields_stay_unlimited(self):
        OrganizationUsageLimit.objects.create(
            organization=self.organization,
            submission_limit=25,
        )

        limits = get_organizations_effective_limits([self.organization])[
            self.organization.id
        ]

        assert limits['submission_limit'] == 25
        assert limits['storage_bytes_limit'] == inf
        assert limits['asr_seconds_limit'] == inf
        assert limits['mt_characters_limit'] == inf
        assert limits['llm_requests_limit'] == inf

    @override_settings(STRIPE_ENABLED=False)
    def test_balance_uses_the_manual_cap(self):
        OrganizationUsageLimit.objects.create(
            organization=self.organization,
            submission_limit=40,
            asr_seconds_limit=10,
        )
        NLPUsageCounter.objects.create(
            user=self.user,
            date=timezone.now().date(),
            total_asr_seconds=11,
        )

        balances = ServiceUsageCalculator(self.user).get_usage_balances()

        assert balances[UsageType.SUBMISSION]['effective_limit'] == 40
        assert balances[UsageType.SUBMISSION]['exceeded'] is False
        assert balances[UsageType.ASR_SECONDS]['effective_limit'] == 10
        assert balances[UsageType.ASR_SECONDS]['balance_value'] == -1
        assert balances[UsageType.ASR_SECONDS]['exceeded'] is True
        assert balances[UsageType.STORAGE_BYTES] is None

    @override_settings(STRIPE_ENABLED=False)
    @override_config(USAGE_LIMIT_ENFORCEMENT=True)
    def test_enforcement_blocks_when_the_manual_cap_is_passed(self):
        OrganizationUsageLimit.objects.create(
            organization=self.organization,
            asr_seconds_limit=10,
        )
        NLPUsageCounter.objects.create(
            user=self.user,
            date=timezone.now().date(),
            total_asr_seconds=11,
        )

        with pytest.raises(UsageLimitExceededException):
            raise_if_usage_limit_exceeded(self.user, UsageType.ASR_SECONDS)

    @override_settings(STRIPE_ENABLED=False)
    @override_config(USAGE_LIMIT_ENFORCEMENT=False)
    def test_enforcement_waits_for_the_constance_flag(self):
        OrganizationUsageLimit.objects.create(
            organization=self.organization,
            asr_seconds_limit=10,
        )
        NLPUsageCounter.objects.create(
            user=self.user,
            date=timezone.now().date(),
            total_asr_seconds=11,
        )

        raise_if_usage_limit_exceeded(self.user, UsageType.ASR_SECONDS)

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    def test_manual_cap_replaces_the_stripe_plan_for_that_type(self):
        from kobo.apps.stripe.tests.utils import generate_plan_subscription

        generate_plan_subscription(
            self.organization,
            {
                'submission_limit': '500',
                'asr_seconds_limit': '600',
            },
        )
        OrganizationUsageLimit.objects.create(
            organization=self.organization,
            submission_limit=25,
        )

        limits = get_organizations_effective_limits([self.organization])[
            self.organization.id
        ]

        assert limits['submission_limit'] == 25
        assert float(limits['asr_seconds_limit']) == 600

    def test_admin_saves_a_manual_cap_and_shows_the_balance(self):
        admin_user = User.objects.get(username='adminuser')
        self.client.force_login(admin_user)
        response = self.client.post(
            reverse('admin:organizations_organizationusagelimit_add'),
            {
                'organization': self.organization.pk,
                'submission_limit': '15',
                'storage_bytes_limit': '',
                'asr_seconds_limit': '',
                'mt_characters_limit': '',
                'llm_requests_limit': '',
                'log_lookback_days_limit': '',
            },
        )

        assert response.status_code == 302
        usage_limit = OrganizationUsageLimit.objects.get(
            organization=self.organization
        )
        assert usage_limit.submission_limit == 15

        page = self.client.get(
            reverse(
                'admin:organizations_organizationusagelimit_change',
                args=[usage_limit.pk],
            )
        )

        assert page.status_code == 200
        assert b'15 remaining of 15' in page.content
        assert b'within limit' in page.content

        organization_page = self.client.get(
            reverse(
                'admin:organizations_organization_change',
                kwargs={'object_id': self.organization.pk},
            )
        )
        assert organization_page.status_code == 200
        assert b'Manual usage limits' in organization_page.content

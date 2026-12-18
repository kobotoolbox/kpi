from datetime import datetime
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils.dateparse import parse_datetime
from djstripe.enums import BillingScheme
from djstripe.models import Customer, Plan, Subscription, SubscriptionSchedule
from model_bakery import baker
from rest_framework import status

from kobo.apps.kobo_auth.shortcuts import User
from kpi.tests.kpi_test_case import BaseTestCase


class SubscriptionAPITestCase(BaseTestCase):

    fixtures = ['test_data']

    def setUp(self):
        self.someuser = User.objects.get(username='someuser')
        self.client.force_login(self.someuser)
        self.url_list = reverse('subscriptions-list')

    def _insert_data(self):
        organization = self.someuser.organization
        customer = baker.make(Customer, subscriber=organization)
        self.subscription = baker.make(
            'djstripe.Subscription',
            customer=customer,
            items__price__livemode=False,
            items__price__stripe_data={'billing_scheme': BillingScheme.per_unit},
            livemode=False,
        )
        self.url_detail = reverse(
            'subscriptions-detail', kwargs={'id': self.subscription.id}
        )

    def test_no_subscriptions(self):
        response = self.client.get(self.url_list)
        assert response.status_code == status.HTTP_200_OK
        assert response.data['results'] == []

    def test_get_endpoint(self):
        self._insert_data()
        response_get_list = self.client.get(self.url_list)
        assert response_get_list.status_code == status.HTTP_200_OK
        response_get_detail = self.client.get(self.url_detail)
        assert response_get_detail.status_code == status.HTTP_200_OK

    def test_anonymous_user(self):
        self.client.logout()
        response = self.client.get(reverse('subscriptions-list'))
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_not_own_subscription(self):
        self._insert_data()
        self.client.force_login(User.objects.get(username='anotheruser'))
        response_get_list = self.client.get(self.url_list)
        assert response_get_list.status_code == status.HTTP_200_OK
        assert response_get_list.data['results'] == []
        response_get_detail = self.client.get(self.url_detail)
        assert response_get_detail.status_code == status.HTTP_404_NOT_FOUND

    def test_response_reads_stripe_data(self):
        customer = baker.make(
            Customer, subscriber=self.someuser.organization, livemode=False
        )
        plan = baker.make(Plan, id='price_1Plan')
        phases = [{'end_date': 1767225600, 'items': [{'price': 'price_1Next'}]}]
        schedule = baker.make(
            SubscriptionSchedule,
            id='sub_sched_1',
            customer=customer,
            phases=phases,
            status='active',
        )
        baker.make(
            Subscription,
            customer=customer,
            livemode=False,
            stripe_data={
                'cancel_at': None,
                'collection_method': 'charge_automatically',
                'current_period_end': 1767225600,
                'current_period_start': 1764547200,
                'default_tax_rates': [],
                'latest_invoice': 'in_1Invoice',
                'plan': {'id': plan.id, 'object': 'plan'},
                'schedule': schedule.id,
                'start_date': 1764547200,
                'status': 'active',
            },
        )

        response = self.client.get(self.url_list)

        assert response.status_code == status.HTTP_200_OK
        subscription = response.json()['results'][0]
        december_1 = datetime(2025, 12, 1, tzinfo=ZoneInfo('UTC'))
        january_1 = datetime(2026, 1, 1, tzinfo=ZoneInfo('UTC'))
        assert parse_datetime(subscription['start_date']) == december_1
        assert parse_datetime(subscription['current_period_start']) == december_1
        assert parse_datetime(subscription['current_period_end']) == january_1
        assert subscription['cancel_at'] is None
        assert subscription['status'] == 'active'
        assert subscription['collection_method'] == 'charge_automatically'
        assert subscription['latest_invoice'] == 'in_1Invoice'
        assert subscription['plan'] == plan.djstripe_id
        assert subscription['default_tax_rates'] == []
        assert subscription['schedule'] == {'phases': phases, 'status': 'active'}

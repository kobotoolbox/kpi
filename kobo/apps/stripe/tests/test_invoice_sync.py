import importlib.metadata
from unittest.mock import patch

import stripe
from djstripe.enums import APIKeyType
from djstripe.models import Account, APIKey, Customer, Invoice, LineItem
from model_bakery import baker
from packaging.version import Version

from kpi.tests.kpi_test_case import BaseTestCase

API_KEY = 'sk_test_' + 'x' * 24
PERIOD = {'start': 1765900000, 'end': 1768578400}


class InvoiceSyncTestCase(BaseTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # dj-stripe looks up the account of the API key on each sync: store both
        # so that the test needs neither a key in the settings nor a Stripe call
        account = baker.make(Account, livemode=False)
        baker.make(
            APIKey,
            djstripe_owner_account=account,
            livemode=False,
            secret=API_KEY,
            type=APIKeyType.secret,
        )
        cls.customer = baker.make(Customer, livemode=False)

    # TODO(DEV-3651): remove this test with the dj-stripe 2.11 upgrade
    def test_djstripe_still_needs_the_invoice_item_id_patch(self):
        """
        Fail from dj-stripe 2.11 on, which skips invoice item IDs itself, so
        that the upgrade also removes `_skip_invoice_item_ids_on_sync()`.
        """

        version = importlib.metadata.version('dj-stripe')
        assert Version(version) < Version('2.11'), (
            f'dj-stripe {version} skips invoice item IDs itself: remove'
            ' `_skip_invoice_item_ids_on_sync()` from kobo/apps/stripe/apps.py'
            ' and this test'
        )

    @patch('stripe.InvoiceItem.retrieve')
    def test_sync_invoice_with_proration_line(self, retrieve_invoice_item):
        """
        Ensure that an invoice syncs with its lines and their invoice items when
        a line holds an invoice item ID, as proration lines do on our Stripe API
        version.
        """

        retrieve_invoice_item.return_value = stripe.InvoiceItem.construct_from(
            {
                'id': 'ii_proration',
                'object': 'invoiceitem',
                'customer': self.customer.id,
                'date': 1765900000,
                'discounts': [],
                'invoice': 'in_proration',
                'livemode': False,
                'metadata': {},
                'period': PERIOD,
                'proration': True,
            },
            API_KEY,
        )

        Invoice.sync_from_stripe_data(self._get_invoice_data(), api_key=API_KEY)

        line_item = LineItem.objects.get(id='il_proration')
        assert line_item.invoice_item.invoice_id == 'in_proration'

    def _get_invoice_data(self):
        return stripe.Invoice.construct_from(
            {
                'id': 'in_proration',
                'object': 'invoice',
                'created': 1765900000,
                'customer': self.customer.id,
                'discounts': [],
                'livemode': False,
                'metadata': {},
                'lines': {
                    'object': 'list',
                    'data': [
                        {
                            'id': 'il_proration',
                            'object': 'line_item',
                            'discounts': [],
                            'invoice_item': 'ii_proration',
                            'period': PERIOD,
                            'proration': True,
                            'type': 'invoiceitem',
                        }
                    ],
                    'has_more': False,
                    'url': '/v1/invoices/in_proration/lines',
                },
            },
            API_KEY,
        )

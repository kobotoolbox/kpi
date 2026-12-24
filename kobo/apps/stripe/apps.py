import functools

import stripe
from django.apps import AppConfig
from django.conf import settings


class StripeAppConfig(AppConfig):
    name = 'kobo.apps.stripe'
    verbose_name = 'Stripe'

    def ready(self):
        # Makes sure all signal handlers are connected
        from kobo.apps.stripe import signals  # noqa

        # Our direct SDK calls use the same API version as dj-stripe
        stripe.api_version = settings.STRIPE_API_VERSION
        _skip_invoice_item_ids_on_sync()
        super().ready()


# TODO(DEV-3651): remove this patch with the dj-stripe 2.11 upgrade
def _skip_invoice_item_ids_on_sync():
    """
    Make `InvoiceItem.sync_from_stripe_data()` ignore invoice item IDs.

    dj-stripe 2.10 syncs each `Invoice.lines[].invoice_item`, which our API
    version sends as an ID, so every invoice that has a proration line fails
    to sync. dj-stripe 2.11 skips these IDs itself (upstream commit d7f3f966e).

    Upstream checks for a dict in the invoice lines only, but this wrapper
    sees every caller, so it checks for a string: the other callers pass a
    `StripeObject`, which is no longer a dict with stripe 15.
    """

    from djstripe.models import InvoiceItem

    sync_from_stripe_data = InvoiceItem.sync_from_stripe_data.__func__

    @functools.wraps(sync_from_stripe_data)
    def sync_from_stripe_data_except_ids(cls, data, *args, **kwargs):
        if isinstance(data, str):
            return None
        return sync_from_stripe_data(cls, data, *args, **kwargs)

    InvoiceItem.sync_from_stripe_data = classmethod(sync_from_stripe_data_except_ids)

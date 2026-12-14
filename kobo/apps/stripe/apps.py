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
        super().ready()

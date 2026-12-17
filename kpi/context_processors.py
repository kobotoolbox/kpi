import constance
from django.conf import settings

from hub.models import ConfigurationFile


def external_service_tokens(request):
    out = {}
    if settings.GOOGLE_ANALYTICS_TOKEN:
        out['google_analytics_token'] = settings.GOOGLE_ANALYTICS_TOKEN
    if settings.SENTRY_JS_DSN:
        out['sentry_js_dsn'] = settings.SENTRY_JS_DSN
    return out


def email(request):
    out = {}
    # 'kpi_protocol' used in the activation_email.txt template
    out['kpi_protocol'] = request.META.get('wsgi.url_scheme', 'http')
    return out


def kobocat(request):
    return {
        'koboform_url': settings.KOBOFORM_URL,
    }


def django_settings(request):
    return {'stripe_enabled': settings.STRIPE_ENABLED}


class CombinedConfig:
    """
    An object that gets its attributes from both a dictionary (`extra_config`)
    AND a django-constance LazyConfig object
    """

    def __init__(self, constance_config, extra_config):
        """
        constance_config: LazyConfig object
        extra_config: dictionary
        """
        self.constance_config = constance_config
        self.extra_config = extra_config

    def __getattr__(self, key):
        try:
            return self.extra_config[key]
        except KeyError:
            return getattr(self.constance_config, key)


def config(request):
    """
    Merges django-constance configuration field names and values with
    slugs and URLs for each hub.ConfigurationFile. Example use in a template:

        Please visit our <a href="{{ config.SUPPORT_URL }}">help page</a>.
        <img src="{{ config.logo }}">

    """
    conf_files = {f.slug: f.url for f in ConfigurationFile.objects.all()}
    return {'config': CombinedConfig(constance.config, conf_files)}

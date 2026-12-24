from django.conf import settings
from django.urls import include, path, re_path
from django.views.decorators.cache import never_cache
from django.views.i18n import JavaScriptCatalog
from oauth2_provider.urls import urlpatterns as oauth2_patterns
from private_storage.views import PrivateStorageView

from hub.models import ConfigurationFile
from kobo.apps.accounts.email_previews import (
    dev_email_preview,
    dev_email_preview_raw,
)
from kpi.utils.log import logging
from kpi.views import home, modern_browsers
from kpi.views.current_user import CurrentUserViewSet
from kpi.views.error_pages import dev_error_page_preview
from kpi.views.token import OauthTokenView, TokenView
from kpi.views.v2.authorized_application_user import AuthorizedApplicationUserViewSet
from kpi.views.v2.logout import LogoutView, logout_from_all_devices
from ..utils.urls import replace_route_views
from .router_api_v2 import URL_NAMESPACE
from .router_api_v2 import urls_patterns as router_api_v2_urls

# TODO: Give other apps their own `urls.py` files instead of importing their
# views directly! See
# https://docs.djangoproject.com/en/1.8/intro/tutorial03/#namespacing-url-names
OAUTH_URLPATTERNS = replace_route_views(oauth2_patterns, {'token': OauthTokenView})


# Apps whose translations should be available in the client code.
urlpatterns = [
    path('', home, name='kpi-root'),
    path('me/', CurrentUserViewSet.as_view({
        'get': 'retrieve',
        'patch': 'partial_update',
        'delete': 'destroy',
    }), name='currentuser-detail'),
    path('me/asset-settings/', include('kobo.apps.asset_settings.urls')),
    path('api/v2/', include((router_api_v2_urls, URL_NAMESPACE))),
    path('', include('kobo.apps.accounts.urls')),
    path('', include('kobo.apps.service_health.urls')),
    path(
        'o/',
        include((OAUTH_URLPATTERNS, 'oauth2_provider'), namespace='oauth2_provider'),
    ),
    path(
        'api/v2/authorized_application/authenticate_user/',
        AuthorizedApplicationUserViewSet.as_view({'post': 'authenticate_user'}),
        name='authorized-application-authenticate-user',
    ),
    path('modern_browsers/', modern_browsers),
    path('i18n/', include('django.conf.urls.i18n')),
    # Translation catalog for client code.
    path('jsi18n/', JavaScriptCatalog.as_view(),
         name='javascript-catalog'),
    path('token/', TokenView.as_view(), name='token'),
    re_path(r'^configurationfile/(?P<slug>[^/]+)/?',
            ConfigurationFile.content_view, name='configurationfile'),
    # Exports are served from here. The library's own headers force
    # revalidation but still allow storing the file on disk.
    re_path(
        r'^private-media/(?P<path>.*)$',
        never_cache(PrivateStorageView.as_view()),
        name='serve_private_file',
    ),
    # Statistics for superusers
    path(
        'superuser_stats/',
        include(('kobo.apps.superuser_stats.urls', 'superuser_stats')),
    ),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('logout-all/', logout_from_all_devices, name='logout_all'),
]


if settings.STRIPE_ENABLED:
    urlpatterns = [
        path('api/v2/stripe/', include('kobo.apps.stripe.urls')),
        path('api/v2/stripe/', include('djstripe.urls', namespace='djstripe')),
    ] + urlpatterns


if settings.DEBUG and settings.ENV == 'dev':
    try:
        import debug_toolbar
    except ModuleNotFoundError:
        logging.warning('Module "django-debug-toolbar" not found, skipping')
    else:
        urlpatterns = [
            path('__debug__/', include(debug_toolbar.urls)),
        ] + urlpatterns

    urlpatterns = [
        # While `DEBUG` is on, Django serves its own technical 404/500 pages, so
        # `handler404`/`handler500` never run. These routes make the standalone error
        # app reachable in a browser during development.
        re_path(
            r'^__dev__/error/(?P<error_code>403|404|500)/$',
            dev_error_page_preview,
            name='dev-error-page-preview',
        ),
        # Storybook for the account emails; no mail client needed
        path('__dev__/emails/', dev_email_preview, name='dev-email-preview'),
        path(
            '__dev__/emails/<slug:slug>/',
            dev_email_preview,
            name='dev-email-preview-variant',
        ),
        path(
            '__dev__/emails/<slug:slug>/raw/',
            dev_email_preview_raw,
            name='dev-email-preview-raw',
        ),
    ] + urlpatterns

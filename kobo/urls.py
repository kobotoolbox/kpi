from collections.abc import Callable

from allauth import urls as allauth_urls
from allauth.headless import urls as headless_urls
from django.conf import settings
from django.contrib import admin
from django.http import HttpRequest, HttpResponse
from django.urls import include, path, re_path, reverse_lazy
from django.utils.text import format_lazy
from django.views.generic.base import RedirectView
from drf_spectacular.views import SpectacularAPIView
from markdownx.views import MarkdownifyView
from rest_framework import status
from rest_framework.exceptions import server_error

from kobo.apps.accounts.views import (
    HeadlessManageRecoveryCodesView,
    HeadlessManageTOTPView,
    HeadlessMfaAuthenticateView,
    HeadlessMfaReauthenticateView,
    HeadlessRequestPasswordResetView,
    HeadlessResetPasswordView,
)
from kpi.utils.permissions import user_passes_test_or_403
from kpi.utils.spectacular_processing import (
    OpenRosaAPISchemaGenerator,
    V2APISchemaGenerator,
)
from kpi.utils.urls import (
    exclude_routes,
    is_request_for_html,
    redirect_routes,
    replace_route_views,
)
from kpi.views.error_pages import render_500_page, render_error_page
from kpi.views.v1_api_gone import v1_api_gone_view
from kpi.views.v2.swagger_ui import ExtendedSwaggerUIView

# allauth's templated pages, by name, and the frontend screens replacing them.
# Each route keeps its path and name, which allauth and KPI still reverse, so
# links already sent by email keep working. A page redirects whatever the
# method unless listed below: posting to the email, password change or TOTP
# deactivation page would otherwise bypass KPI's rules for changing the email
# address (`/me/emails/`), the password (`PATCH /me/`) or turning 2FA off
# (allauth's headless TOTP endpoint)
ALLAUTH_PAGE_REDIRECTS = {
    'account_login': '/#/auth/login',
    'account_logout': '/#/auth/login',
    'account_inactive': '/#/auth/login',
    'account_signup': '/#/auth/signup',
    'account_reauthenticate': '/#/account/security',
    'account_email': '/#/account/settings',
    'account_email_verification_sent': '/#/auth/login',
    'account_confirm_email': '/#/auth/confirm-email/{key}',
    'account_change_password': '/#/account/security',
    'account_set_password': '/#/account/security',
    'account_reset_password': '/#/auth/password/reset',
    'account_reset_password_done': '/#/auth/password/reset',
    'account_reset_password_from_key': '/#/auth/password/reset/key/{uidb36}-{key}',
    'account_reset_password_from_key_done': '/#/auth/login',
    'account_confirm_login_code': '/#/auth/login',
    'mfa_index': '/#/account/security',
    'mfa_authenticate': '/#/auth/login',
    'mfa_reauthenticate': '/#/account/security',
    'mfa_activate_totp': '/#/account/security',
    'mfa_deactivate_totp': '/#/account/security',
    'mfa_view_recovery_codes': '/#/account/security',
    'mfa_generate_recovery_codes': '/#/account/security',
    'mfa_download_recovery_codes': '/#/account/security',
    'socialaccount_connections': '/#/account/security',
    'socialaccount_signup': '/#/auth/provider/signup',
    'socialaccount_login_error': '/#/auth/login',
    'socialaccount_login_cancelled': '/#/auth/login',
    'microsoft_login': '/#/auth/provider/microsoft/login',
    'openid_connect_login': '/#/auth/provider/{provider_id}/login',
    'usersessions_list': '/#/account/security',
}

# Pages whose POST does the work: the frontend logs out through
# `/accounts/logout/`, and posting to a provider's login page starts the
# single sign-on. Their callbacks are left alone, as each identity provider
# has them registered
ALLAUTH_PAGES_REDIRECTED_ON_GET_ONLY = frozenset(
    {'account_logout', 'microsoft_login', 'openid_connect_login'}
)

# allauth's headless routes, without the ones bypassing the rules above, and
# with KPI's views where KPI adds rules of its own
HEADLESS_URLPATTERNS = replace_route_views(
    exclude_routes(
        headless_urls.urlpatterns,
        {
            'manage_email',
            'account:change_password',
            # Not called by the frontend
            'config',
            'confirm_login_code',  # Login by code is off
            'resend_email_verification_code',  # Email verification by code is off
            'manage_phone',  # Phone numbers are not used
            'verify_phone',
            'resend_phone_verification_code',
            'provider_token',  # Single sign-on goes through `provider/redirect`
            'sessions',  # `/logout-all/` ends the other sessions
        },
    ),
    {
        'mfa:authenticate': HeadlessMfaAuthenticateView,
        'mfa:reauthenticate': HeadlessMfaReauthenticateView,
        'mfa:manage_totp': HeadlessManageTOTPView,
        'mfa:manage_recovery_codes': HeadlessManageRecoveryCodesView,
        'account:request_password_reset': HeadlessRequestPasswordResetView,
        'account:reset_password': HeadlessResetPasswordView,
    },
)

admin.autodiscover()
# Admin's own login form is never shown: signed-out users go to KPI's login
# screen, and signed-in users who aren't staff get a 403
admin.site.login = user_passes_test_or_403(
    lambda user: user.is_active and user.is_staff
)(admin.site.login)

# V1 API fall-through route. This ensures removed V1 routes return a 410
# instructing users to read the API migration guide.
REMOVED_V1_API_PREFIXES = [
    'api/v1',
    'asset_snapshots',
    'asset_subscriptions',
    'assets',
    'authorized_application',
    'environment',
    'exports',
    'imports',
    'permissions',
    'reports',
    'sitewide_messages',
    'tags',
    'users',
    'formUpload',
    'upload',
]


def _redirect_to_screen(screen: str) -> Callable:
    """
    Return a view redirecting to the frontend's `screen`, e.g. `/auth/signup`,
    under the app's root
    """

    # Lazy, so the app root is resolved per request and keeps `KPI_PREFIX`
    return RedirectView.as_view(
        url=format_lazy('{}#{}', reverse_lazy('kpi-root'), screen), permanent=False
    )


urlpatterns = [
    # Must stay first: main.urls has a catch-all path('<str:username>/')
    # that would intercept single-segment paths before these can match.
    *[
        re_path(
            rf'^{prefix}(/.*)?$',
            v1_api_gone_view,
            name=f'v1_api_gone-{prefix.replace("/", "-")}',
        )
        for prefix in REMOVED_V1_API_PREFIXES
    ],
    path(
        'api/v2/schema/',
        SpectacularAPIView.as_view(
            api_version='api_v2', generator_class=V2APISchemaGenerator
        ),
        name='schema',
    ),
    path(
        'api/v2/docs/',
        ExtendedSwaggerUIView.as_view(url_name='schema'),
        name='swagger-ui',
    ),
    path(
        'api/openrosa/schema/',
        SpectacularAPIView.as_view(
            # Acts as a pseudo-namespace to tag and identify the generated schema.
            # While not an actual Python namespace, it helps distinguish this schema
            # during generation. Can be combined with the OpenRosaVersioning class
            # to ensure these endpoints are explicitly included in this schema.
            api_version='openrosa',
            generator_class=OpenRosaAPISchemaGenerator,
            custom_settings={
                'TAGS': [],
                'TITLE': settings.SPECTACULAR_OPENROSA_TITLE,
                'DESCRIPTION': settings.SPECTACULAR_OPENROSA_DESCRIPTION
            },
        ),
        name='schema-openrosa',
    ),
    path(
        'api/openrosa/docs/',
        ExtendedSwaggerUIView.as_view(url_name='schema-openrosa'),
        name='swagger-ui-openrosa',
    ),
    # https://github.com/stochastic-technologies/django-loginas
    path('admin/', include('loginas.urls')),
    # Disable admin login form
    re_path(r'^admin/', admin.site.urls),
    path('', include('kobo.apps.accounts.mfa.urls')),
    path(
        'accounts/social/provisioning/',
        _redirect_to_screen('/auth/provider/provisioning'),
        name='socialaccount_provisioning',
    ),
    path(
        'accounts/',
        include(
            redirect_routes(
                allauth_urls.urlpatterns,
                ALLAUTH_PAGE_REDIRECTS,
                ALLAUTH_PAGES_REDIRECTED_ON_GET_ONLY,
            )
        ),
    ),
    path('api/v2/allauth/', include((HEADLESS_URLPATTERNS, 'headless'))),
    re_path(
        r'^accounts/register/?',
        _redirect_to_screen('/auth/signup'),
    ),
    path('', include('kpi.urls')),
    path('', include('kobo.apps.openrosa.apps.main.urls')),
    path(
        'markdownx/markdownify/',
        user_passes_test_or_403(lambda user: user.is_superuser)(
            MarkdownifyView.as_view()
        ),
        name='markdownx_markdownify',
    ),
    path('markdownx-uploader/', include('kobo.apps.markdownx_uploader.urls')),
    path('help/', include('kobo.apps.help.urls')),
]

if settings.ENABLE_METRICS:
    urlpatterns.append(
        path('', include('django_prometheus.urls')),
    )


def render403(request: HttpRequest, exception):
    if is_request_for_html(request):
        return render_error_page(request, 403)
    return HttpResponse('Permission denied (403)', status=status.HTTP_403_FORBIDDEN)


def render404(request: HttpRequest, exception):
    if is_request_for_html(request):
        return render_error_page(request, 404)
    # fall back to a basic JSON response if a data route is being requested
    return HttpResponse('Resource not found (404)', status=status.HTTP_404_NOT_FOUND)


def render500(request: HttpRequest):
    if is_request_for_html(request):
        return render_500_page(request)
    # fall back to the DRF 500 handler if a data route is being requested
    return server_error(request)


# override the django error page handlers with our own
handler403 = render403
handler404 = render404
handler500 = render500

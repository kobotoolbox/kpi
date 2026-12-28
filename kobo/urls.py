from allauth import urls as allauth_urls
from allauth.headless import urls as headless_urls
from django.conf import settings
from django.contrib import admin
from django.http import HttpRequest, HttpResponse
from django.urls import include, path, re_path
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
    HeadlessResetPasswordView, HeadlessLoginView, HeadlessReauthenticateView,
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
    redirect_view,
    replace_route_views,
)
from kpi.views.error_pages import render_500_page, render_error_page
from kpi.views.v1_api_gone import v1_api_gone_view
from kpi.views.v2.swagger_ui import ExtendedSwaggerUIView

# The addresses of allauth's templated pages, which `HEADLESS_ONLY` stops
# serving, and the frontend screens replacing them. Links already sent by email
# and old bookmarks keep working. Whatever the method, they only redirect
LEGACY_PAGE_URLPATTERNS = [
    path('', redirect_view('/#/auth/login')),
    path('login/', redirect_view('/#/auth/login')),
    path('logout/', redirect_view('/#/auth/login')),
    path('inactive/', redirect_view('/#/auth/login')),
    path('signup/', redirect_view('/#/auth/signup')),
    path('reauthenticate/', redirect_view('/#/account/security')),
    path('email/', redirect_view('/#/account/settings')),
    path('confirm-email/', redirect_view('/#/auth/login')),
    re_path(
        r'^confirm-email/(?P<key>[-:\w]+)/$',
        redirect_view('/#/auth/confirm-email/{key}'),
    ),
    path('login/code/confirm/', redirect_view('/#/auth/login')),
    path('password/change/', redirect_view('/#/account/security')),
    path('password/set/', redirect_view('/#/account/security')),
    path('password/reset/', redirect_view('/#/auth/password/reset')),
    path('password/reset/done/', redirect_view('/#/auth/password/reset')),
    path('password/reset/key/done/', redirect_view('/#/auth/login')),
    re_path(
        r'^password/reset/key/(?P<uidb36>[0-9A-Za-z]+)-(?P<key>.+)/$',
        redirect_view('/#/auth/password/reset/key/{uidb36}-{key}'),
    ),
    path('2fa/', redirect_view('/#/account/security')),
    path('2fa/authenticate/', redirect_view('/#/auth/login')),
    path('2fa/reauthenticate/', redirect_view('/#/account/security')),
    path('2fa/totp/activate/', redirect_view('/#/account/security')),
    path('2fa/totp/deactivate/', redirect_view('/#/account/security')),
    path('2fa/recovery-codes/', redirect_view('/#/account/security')),
    path('2fa/recovery-codes/generate/', redirect_view('/#/account/security')),
    path('2fa/recovery-codes/download/', redirect_view('/#/account/security')),
    path('3rdparty/', redirect_view('/#/account/security')),
    path('3rdparty/signup/', redirect_view('/#/auth/provider/signup')),
    path('3rdparty/login/error/', redirect_view('/#/auth/login')),
    path('3rdparty/login/cancelled/', redirect_view('/#/auth/login')),
    path('sessions/', redirect_view('/#/account/security')),
]

# allauth's provider login pages, by name, and the frontend screens starting
# the single sign-on instead. Their callbacks are left alone, as each identity
# provider has them registered
PROVIDER_LOGIN_REDIRECTS = {
    'microsoft_login': '/#/auth/provider/microsoft/login',
    'openid_connect_login': '/#/auth/provider/{provider_id}/login',
}

# allauth's headless routes, without the ones bypassing KPI's rules for changing
# the email address (`/me/emails/`) or the password (`PATCH /me/`), and with
# KPI's views where KPI adds rules of its own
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
        'account:login': HeadlessLoginView,
#'account:reauthenticate': HeadlessReauthenticateView,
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
    path(
        'accounts/social/provisioning/',
        redirect_view('/#/auth/provider/provisioning'),
        name='socialaccount_provisioning',
    ),
    path(
        'accounts/',
        include(
            [
                *LEGACY_PAGE_URLPATTERNS,
                *redirect_routes(allauth_urls.urlpatterns, PROVIDER_LOGIN_REDIRECTS),
            ]
        ),
    ),
    path('api/v2/allauth/', include((HEADLESS_URLPATTERNS, 'headless'))),
    re_path(r'^accounts/register/?', redirect_view('/#/auth/signup')),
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

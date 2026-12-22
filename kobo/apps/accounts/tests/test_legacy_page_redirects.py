from urllib.parse import unquote

from allauth.account.forms import default_token_generator
from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.account.utils import user_pk_to_url_str
from ddt import data, ddt, unpack
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import resolve, set_script_prefix
from rest_framework import status

from .constants import APP_PROVIDER_ID, SOCIALACCOUNT_PROVIDERS

HEADLESS_URL = '/api/v2/allauth/browser/v1'
PASSWORD = 'a-Sufficiently-Long-Passphrase-42'


@ddt
class LegacyPageRedirectTestCase(TestCase):
    """
    The addresses of allauth's templated pages redirect to the frontend's
    screens
    """

    @data(
        ('/accounts/', '/#/auth/login'),
        ('/accounts/login/', '/#/auth/login'),
        ('/accounts/logout/', '/#/auth/login'),
        ('/accounts/inactive/', '/#/auth/login'),
        ('/accounts/signup/', '/#/auth/signup'),
        ('/accounts/register/', '/#/auth/signup'),
        ('/accounts/reauthenticate/', '/#/account/security'),
        ('/accounts/email/', '/#/account/settings'),
        ('/accounts/confirm-email/', '/#/auth/login'),
        (
            '/accounts/confirm-email/MQ:1abc:xyz-_/',
            '/#/auth/confirm-email/MQ%3A1abc%3Axyz-_',
        ),
        ('/accounts/password/change/', '/#/account/security'),
        ('/accounts/password/set/', '/#/account/security'),
        ('/accounts/password/reset/', '/#/auth/password/reset'),
        ('/accounts/password/reset/done/', '/#/auth/password/reset'),
        (
            '/accounts/password/reset/key/2s-cbx3-4a1b2c3d4e5f/',
            '/#/auth/password/reset/key/2s-cbx3-4a1b2c3d4e5f',
        ),
        ('/accounts/password/reset/key/done/', '/#/auth/login'),
        ('/accounts/login/code/confirm/', '/#/auth/login'),
        ('/accounts/2fa/', '/#/account/security'),
        ('/accounts/2fa/authenticate/', '/#/auth/login'),
        ('/accounts/2fa/reauthenticate/', '/#/account/security'),
        ('/accounts/2fa/totp/activate/', '/#/account/security'),
        ('/accounts/2fa/totp/deactivate/', '/#/account/security'),
        ('/accounts/2fa/recovery-codes/', '/#/account/security'),
        ('/accounts/2fa/recovery-codes/generate/', '/#/account/security'),
        ('/accounts/2fa/recovery-codes/download/', '/#/account/security'),
        ('/accounts/3rdparty/', '/#/account/security'),
        ('/accounts/3rdparty/signup/', '/#/auth/provider/signup'),
        ('/accounts/3rdparty/login/error/', '/#/auth/login'),
        ('/accounts/3rdparty/login/cancelled/', '/#/auth/login'),
        ('/accounts/microsoft/login/', '/#/auth/provider/microsoft/login'),
        ('/accounts/oidc/my-idp/login/', '/#/auth/provider/my-idp/login'),
        ('/accounts/sessions/', '/#/account/security'),
    )
    @unpack
    def test_page_redirects_to_its_screen(self, url, location):
        response = self.client.get(url)

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == location

    @data(
        ('/accounts/login/', '/kpi/#/auth/login'),
        (
            '/accounts/password/reset/key/2s-cbx3-4a1b2c3d4e5f/',
            '/kpi/#/auth/password/reset/key/2s-cbx3-4a1b2c3d4e5f',
        ),
        ('/accounts/register/', '/kpi/#/auth/signup'),
        ('/accounts/social/provisioning/', '/kpi/#/auth/provider/provisioning'),
    )
    @unpack
    def test_page_redirects_under_kpi_prefix(self, url, location):
        # As uWSGI's mount at `KPI_PREFIX` does; the test client doesn't set it
        set_script_prefix('/kpi/')
        self.addCleanup(set_script_prefix, '/')

        response = self.client.get(url)

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == location

    def test_query_string_is_carried_over(self):
        response = self.client.get(
            '/accounts/login/', {'next': '/#/projects/home', 'process': 'login'}
        )

        assert response['Location'] == (
            '/#/auth/login?next=%2F%23%2Fprojects%2Fhome&process=login'
        )

    def test_login_url_leads_to_the_login_screen(self):
        response = self.client.get(settings.LOGIN_URL)

        assert response['Location'] == '/#/auth/login'

    @data(
        ('/accounts/logout/', '/#/auth/login'),
        ('/accounts/microsoft/login/', '/#/auth/provider/microsoft/login'),
        ('/accounts/oidc/my-idp/login/', '/#/auth/provider/my-idp/login'),
    )
    @unpack
    def test_post_does_nothing_but_redirect(self, url, location):
        # Logging out goes through `/logout/`, and a single sign-on starts from
        # the frontend's screen, through allauth's headless `provider/redirect`
        user = get_user_model().objects.create_user(username='user', password=PASSWORD)
        self.client.force_login(user)

        response = self.client.post(url)

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == location
        assert '_auth_user_id' in self.client.session

    @override_settings(SOCIALACCOUNT_PROVIDERS=SOCIALACCOUNT_PROVIDERS)
    def test_single_sign_on_without_its_state_fails_on_the_frontend(self):
        # e.g. a callback opened again, or after the session expired
        response = self.client.get(
            f'/accounts/oidc/{APP_PROVIDER_ID}/login/callback/',
            {'state': 'unknown', 'code': 'code'},
        )

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == (
            'http://testserver/?error=unknown&error_process=login'
            '#/auth/provider/signup'
        )

    @data(
        ('/accounts/oidc/my-idp/login/callback/', 'openid_connect_callback'),
        ('/accounts/microsoft/login/callback/', 'microsoft_callback'),
    )
    @unpack
    def test_provider_callback_is_left_alone(self, url, name):
        # Identity providers have the callback registered, so it must not move.
        # No provider is set up here, so allauth's own view may fail
        response = Client(raise_request_exception=False).get(url)

        assert resolve(url).url_name == name
        assert not response.get('Location', '').startswith('/#/')


class LegacyEmailLinkTestCase(TestCase):
    """
    Links sent by email before the frontend's screens took over still work:
    their key, carried over to the screen, is accepted by the headless API
    """

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='user', email='user@example.com', password=PASSWORD
        )
        self.email_address = EmailAddress.objects.create(
            user=self.user, email='user@example.com', primary=True, verified=False
        )

    def test_email_confirmation_link(self):
        key = EmailConfirmationHMAC(self.email_address).key

        response = self.client.get(f'/accounts/confirm-email/{key}/')
        response = self.client.post(
            f'{HEADLESS_URL}/auth/email/verify',
            data={'key': self._key_from_screen(response, '/#/auth/confirm-email/')},
            content_type='application/json',
        )

        # Verified, but not logged in: no login is pending in this session
        assert response.status_code == status.HTTP_401_UNAUTHORIZED, response.content
        self.email_address.refresh_from_db()
        assert self.email_address.verified

    def test_password_reset_link(self):
        self.email_address.verified = True
        self.email_address.save()
        uidb36 = user_pk_to_url_str(self.user)
        key = default_token_generator.make_token(self.user)

        response = self.client.get(f'/accounts/password/reset/key/{uidb36}-{key}/')
        response = self.client.post(
            f'{HEADLESS_URL}/auth/password/reset',
            data={
                'key': self._key_from_screen(response, '/#/auth/password/reset/key/'),
                'password': f'{PASSWORD}-new',
            },
            content_type='application/json',
        )

        # Logging in after a reset is off, hence a 401 once the password is set
        assert response.status_code == status.HTTP_401_UNAUTHORIZED, response.content
        self.user.refresh_from_db()
        assert self.user.check_password(f'{PASSWORD}-new')

    @staticmethod
    def _key_from_screen(response, screen):
        """
        Return the key as the frontend reads it off the route of `screen`
        """

        assert response.status_code == status.HTTP_302_FOUND
        location = response['Location']
        assert location.startswith(screen)
        return unquote(location.removeprefix(screen))

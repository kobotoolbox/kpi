import json
from urllib.parse import unquote

import responses
from allauth.account.forms import default_token_generator
from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.account.utils import user_pk_to_url_str
from allauth.socialaccount.models import SocialApp
from ddt import data, ddt, unpack
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import resolve, reverse, set_script_prefix
from rest_framework import status

from kobo.urls import ALLAUTH_PAGE_REDIRECTS
from .constants import APP_PROVIDER_ID

HEADLESS_URL = '/api/v2/allauth/browser/v1'
PASSWORD = 'a-Sufficiently-Long-Passphrase-42'


@ddt
class LegacyPageRedirectTestCase(TestCase):
    """
    allauth's templated pages redirect to the frontend's screens, while their
    routes keep the names that allauth and KPI reverse
    """

    @data(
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

    def test_every_redirected_page_is_named_after_its_route(self):
        # allauth reverses these names itself, e.g. in its headless flows
        for name in ALLAUTH_PAGE_REDIRECTS:
            if name == 'account_confirm_email':
                url = reverse(name, args=['key'])
            elif name == 'account_reset_password_from_key':
                url = reverse(name, kwargs={'uidb36': 'uid', 'key': 'key'})
            elif name == 'openid_connect_login':
                url = reverse(name, kwargs={'provider_id': 'my-idp'})
            else:
                url = reverse(name)
            assert resolve(url).url_name == name

    def test_login_and_logout_settings_lead_to_the_login_screen(self):
        assert settings.LOGIN_URL == reverse('account_login')
        assert reverse(settings.LOGOUT_REDIRECT_URL) == reverse('account_login')

    def test_logout_still_logs_out_on_post(self):
        # The frontend logs out by posting here
        user = get_user_model().objects.create_user(username='user', password=PASSWORD)
        self.client.force_login(user)

        response = self.client.post('/accounts/logout/')

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == reverse('account_login')
        assert '_auth_user_id' not in self.client.session

    @responses.activate
    def test_provider_login_still_starts_single_sign_on_on_post(self):
        SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider='openid_connect',
            provider_id=APP_PROVIDER_ID,
            settings={
                'server_url': 'http://testserver/oauth/.well-known/openid-configuration'
            },
        )
        responses.add(
            responses.GET,
            'http://testserver/oauth/.well-known/openid-configuration',
            content_type='application/json',
            body=json.dumps(
                {
                    'token_endpoint': 'http://testserver/oauth/token',
                    'authorization_endpoint': 'http://testserver/oauth/authorize',
                    'userinfo_endpoint': 'http://testserver/oauth/userinfo',
                }
            ),
        )

        response = self.client.post(f'/accounts/oidc/{APP_PROVIDER_ID}/login/')

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'].startswith('http://testserver/oauth/authorize?')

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

        response = self.client.get(reverse('account_confirm_email', args=[key]))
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
        url = reverse(
            'account_reset_password_from_key',
            kwargs={
                'uidb36': user_pk_to_url_str(self.user),
                'key': default_token_generator.make_token(self.user),
            },
        )

        response = self.client.get(url)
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

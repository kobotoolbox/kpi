from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.models import SocialAccount, SocialApp, SocialLogin
from allauth.socialaccount.providers.base.constants import AuthProcess
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, TestCase
from django.test.utils import override_script_prefix, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from kobo.apps.accounts.adapter import SocialAccountAdapter
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.kobo_scim.models import IdentityProvider

# Where the sign-in screen asks allauth to come back after the provider
CALLBACK_URL = 'http://testserver/#/auth/provider/signup'


class ScimProvisioningTestCase(TestCase):
    def setUp(self):
        self.adapter = SocialAccountAdapter()
        self.social_app = SocialApp.objects.create(
            provider='openid_connect',
            provider_id='keycloak',
            name='Keycloak SSO',
            client_id='test-client-id',
            secret='test-secret',
        )
        self.idp = IdentityProvider.objects.create(
            name='Keycloak SCIM IdP',
            slug='keycloak-idp',
            scim_api_key='secret-key',
            social_app=self.social_app,
            is_active=True,
        )
        self.provisioning_url = reverse('api_v2:social-account-provisioning')
        self.provisioning_page_url = reverse('socialaccount_provisioning')

    def test_first_time_login_with_scim_provider_redirects_to_provisioning(self):
        sociallogin = self._build_login()
        request = self._build_request()

        with self.assertRaises(ImmediateHttpResponse) as cm:
            self.adapter.pre_social_login(request, sociallogin)

        response = cm.exception.response
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.assertEqual(response.url, self.provisioning_page_url)
        self.assertIn('scim_pending_sociallogin', request.session)
        self.assertIn('scim_provisioning_start', request.session)

    def test_first_time_login_with_existing_email_fails_on_the_frontend(self):
        User.objects.create_user(username='existing', email='user@example.com')
        sociallogin = self._build_login(email='user@example.com')
        request = self._build_request()

        with self.assertRaises(ImmediateHttpResponse) as cm:
            self.adapter.pre_social_login(request, sociallogin)

        response = cm.exception.response
        assert response.status_code == status.HTTP_302_FOUND
        # allauth adds the error as a real query string, ahead of the hash route
        assert response.url == (
            'http://testserver/?error=email_taken&error_process=login'
            '#/auth/provider/signup'
        )
        self.assertNotIn('scim_pending_sociallogin', request.session)
        self.assertNotIn('scim_provisioning_start', request.session)

    def test_first_time_login_when_scim_commits_after_initial_lookup_completes_login(
        self,
    ):
        user = User.objects.create_user(
            username='provisioned', email='user@example.com'
        )
        SocialAccount.objects.create(user=user, provider='keycloak', uid='incoming-uid')
        # Simulate sociallogin built before SCIM committed (is_existing is False)
        sociallogin = self._build_login(uid='incoming-uid', email='user@example.com')
        request = self._build_request()

        result = self.adapter.pre_social_login(request, sociallogin)
        self.assertIsNone(result)
        self.assertTrue(sociallogin.is_existing)
        self.assertEqual(sociallogin.user, user)
        self.assertNotIn('scim_pending_sociallogin', request.session)
        self.assertNotIn('scim_provisioning_start', request.session)

    def test_first_time_login_with_non_scim_provider_does_not_redirect(self):
        # Inactive IDP
        self.idp.is_active = False
        self.idp.save()

        sociallogin = self._build_login()
        request = self._build_request()

        # Does not raise ImmediateHttpResponse
        result = self.adapter.pre_social_login(request, sociallogin)
        self.assertIsNone(result)

    def test_is_open_for_signup_false_for_scim_provider(self):
        sociallogin = self._build_login()
        request = self._build_request()
        self.assertFalse(self.adapter.is_open_for_signup(request, sociallogin))

    def test_provisioning_page_redirects_to_frontend(self):
        response = self.client.get(self.provisioning_page_url)
        assert response.status_code == status.HTTP_302_FOUND
        assert response.url == '/#/auth/provider/provisioning'

    @override_script_prefix('/kpi/')
    def test_provisioning_page_redirect_keeps_kpi_prefix(self):
        response = self.client.get(self.provisioning_page_url)
        assert response.status_code == status.HTTP_302_FOUND
        assert response.url == '/kpi/#/auth/provider/provisioning'

    def test_provisioning_view_without_session_returns_expired(self):
        response = self.client.post(self.provisioning_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.json(),
            {'ready': False, 'expired': True, 'redirect_url': None},
        )

    def test_provisioning_view_pending_poll(self):
        sociallogin = self._build_login()
        session = self.client.session
        session['scim_pending_sociallogin'] = sociallogin.serialize()
        session['scim_provisioning_start'] = timezone.now().timestamp()
        session.save()

        response = self.client.post(self.provisioning_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.json(),
            {'ready': False, 'expired': False, 'redirect_url': None},
        )

    def test_provisioning_view_ready_poll_completes_login(self):
        sociallogin = self._build_login(uid='cleo-uid', email='cleo@example.com')
        # Simulate SCIM user creation
        cleo = User.objects.create_user(username='cleo', email='cleo@example.com')
        SocialAccount.objects.create(user=cleo, provider='keycloak', uid='cleo-uid')

        session = self.client.session
        session['scim_pending_sociallogin'] = sociallogin.serialize()
        session['scim_provisioning_start'] = timezone.now().timestamp()
        session.save()

        response = self.client.post(self.provisioning_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data['ready'])
        self.assertFalse(data['expired'])
        assert data['redirect_url'] == CALLBACK_URL
        assert data['verification_email'] is None

        # User is logged in to the session
        self.assertEqual(int(self.client.session['_auth_user_id']), cleo.pk)

        # Pending session is cleared
        self.assertNotIn('scim_pending_sociallogin', self.client.session)
        self.assertNotIn('scim_provisioning_start', self.client.session)

    @override_settings(SOCIALACCOUNT_EMAIL_VERIFICATION='mandatory')
    def test_provisioning_headless_w_mandatory_email_verification_returns_email(self):
        sociallogin = self._build_login(uid='cleo-uid', email='cleo@example.com')
        cleo = User.objects.create_user(username='cleo', email='cleo@example.com')
        SocialAccount.objects.create(user=cleo, provider='keycloak', uid='cleo-uid')

        session = self.client.session
        session['scim_pending_sociallogin'] = sociallogin.serialize()
        session['scim_provisioning_start'] = timezone.now().timestamp()
        session.save()

        response = self.client.post(self.provisioning_url)
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data['ready']
        # Headless logins go back to the callback, even with verification pending
        assert data['redirect_url'] == CALLBACK_URL
        assert data['verification_email'] == 'cleo@example.com'
        assert '_auth_user_id' not in self.client.session

    def test_provisioning_view_expired_clears_session(self):
        sociallogin = self._build_login()
        session = self.client.session
        session['scim_pending_sociallogin'] = sociallogin.serialize()
        # Set start time to 70 seconds ago (> 60s timeout)
        session['scim_provisioning_start'] = timezone.now().timestamp() - 70
        session.save()

        response = self.client.post(self.provisioning_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.json(),
            {'ready': False, 'expired': True, 'redirect_url': None},
        )

        # Session data was cleared
        self.assertNotIn('scim_pending_sociallogin', self.client.session)
        self.assertNotIn('scim_provisioning_start', self.client.session)

    def _build_login(
        self, provider='keycloak', uid='incoming-uid', email='user@example.com'
    ):
        account = SocialAccount(provider=provider, uid=uid)
        user = User(email=email, username='testuser')
        provider_instance = self.adapter.get_provider(None, provider=provider)
        sociallogin = SocialLogin(
            user=user, account=account, provider=provider_instance
        )
        # What the sign-in screen's provider redirect leaves in the state
        sociallogin.state.update(
            {'process': AuthProcess.LOGIN, 'headless': True, 'next': CALLBACK_URL}
        )
        return sociallogin

    def _build_request(self):
        request = RequestFactory().get('/')
        request.user = AnonymousUser()
        SessionMiddleware(lambda r: None).process_request(request)
        request._messages = FallbackStorage(request)
        return request

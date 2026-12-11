from urllib.parse import parse_qs, urlparse

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount, SocialApp
from allauth.usersessions.models import UserSession
from django.conf import settings
from django.db import connection
from django.shortcuts import resolve_url
from django.test import Client, TransactionTestCase, modify_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status

from kobo.apps.accounts.models import SocialAppCustomData
from kobo.apps.kobo_auth.shortcuts import User
from kpi.tests.base_test_case import BaseTestCase

HEADLESS_LOGIN_URL = '/api/v2/allauth/browser/v1/auth/login'


class TestLogoutView(BaseTestCase):
    fixtures = ['test_data']

    def setUp(self):
        super().setUp()
        self.user = User.objects.get(username='someuser')

    def test_anonymous_logout_returns_200_and_default_url(self):
        response = self.client.post(reverse('logout'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data.get('redirect_url'),
            resolve_url(settings.LOGOUT_REDIRECT_URL),
        )

    def test_authenticated_local_user_logout_clears_session(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('logout'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data.get('redirect_url'),
            resolve_url(settings.LOGOUT_REDIRECT_URL),
        )

        # Verify user is logged out
        response_me = self.client.get(reverse('currentuser-detail'))
        self.assertEqual(response_me.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_oidc_user_local_only_returns_default_url(self):
        social_app = SocialApp.objects.create(
            provider='openid_connect',
            provider_id='keycloak',
            name='Keycloak',
            client_id='kpi-client',
        )
        SocialAppCustomData.objects.create(
            social_app=social_app,
            logout_behavior=SocialAppCustomData.LogoutBehavior.LOCAL_ONLY,
        )
        SocialAccount.objects.create(
            user=self.user,
            provider='keycloak',
            uid='12345',
            extra_data={'id_token': 'my-id-token'},
        )

        self.client.force_login(self.user)
        response = self.client.post(reverse('logout'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data.get('redirect_url'),
            resolve_url(settings.LOGOUT_REDIRECT_URL),
        )

    def test_oidc_user_rp_initiated_returns_idp_logout_url(self):
        social_app = SocialApp.objects.create(
            provider='openid_connect',
            provider_id='keycloak',
            name='Keycloak',
            client_id='kpi-client',
        )
        SocialAppCustomData.objects.create(
            social_app=social_app,
            logout_behavior=SocialAppCustomData.LogoutBehavior.RP_INITIATED,
            end_session_endpoint='https://idp.com/protocol/openid-connect/logout',
            post_logout_redirect_uri='https://kpi.example.com/login/',
        )
        SocialAccount.objects.create(
            user=self.user,
            provider='keycloak',
            uid='12345',
        )

        self.client.force_login(self.user)
        response = self.client.post(reverse('logout'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        redirect_url = response.data.get('redirect_url')
        self.assertTrue(redirect_url)

        parsed = urlparse(redirect_url)
        self.assertEqual(parsed.scheme, 'https')
        self.assertEqual(parsed.netloc, 'idp.com')
        self.assertEqual(parsed.path, '/protocol/openid-connect/logout')

        params = parse_qs(parsed.query)
        self.assertNotIn('id_token_hint', params)
        self.assertEqual(params.get('client_id'), ['kpi-client'])
        self.assertEqual(
            params.get('post_logout_redirect_uri'), ['https://kpi.example.com/login/']
        )

        # Verify user is logged out locally
        response_me = self.client.get(reverse('currentuser-detail'))
        self.assertEqual(response_me.status_code, status.HTTP_401_UNAUTHORIZED)


class TestLogoutAll(BaseTestCase):

    fixtures = ['test_data']

    def test_logout_all_sessions(self):
        # create 2 user sessions
        user = User.objects.get(username='someuser')
        UserSession.objects.create(user=user, session_key='12345', ip='1.2.3.4')
        UserSession.objects.create(user=user, session_key='56789', ip='5.6.7.8')
        count = UserSession.objects.filter(user=user).count()
        self.assertEqual(count, 2)
        self.client.force_login(user)
        self.client.post(reverse('logout_all'))

        # ensure both sessions have been deleted
        count = UserSession.objects.filter(user=user).count()
        self.assertEqual(count, 0)

    def test_logout_all_sessions_does_not_affect_other_users(self):
        user1 = User.objects.get(username='someuser')
        user2 = User.objects.get(username='anotheruser')
        # create sessions for user1
        UserSession.objects.create(user=user1, session_key='12345', ip='1.2.3.4')
        UserSession.objects.create(user=user1, session_key='56789', ip='5.6.7.8')
        count = UserSession.objects.count()
        self.assertEqual(count, 2)

        # login user2
        self.client.force_login(user2)
        self.client.post(reverse('logout_all'))

        # ensure no sessions have been deleted
        count = UserSession.objects.filter().count()
        self.assertEqual(count, 2)


class TestUserSessionQueries(TransactionTestCase):

    fixtures = ['test_data']

    def test_usersession_middleware_does_not_add_extra_queries(self):
        user = User.objects.get(username='someuser')
        email_address, _ = EmailAddress.objects.get_or_create(user=user)
        email_address.primary = True
        email_address.verified = True
        email_address.save()
        data = {
            'username': 'someuser',
            'password': 'someuser',
        }

        # login one client while UserSessionsMiddleware is active
        middleware_client = Client()
        middleware_client.post(
            HEADLESS_LOGIN_URL, data=data, content_type='application/json'
        )

        with modify_settings(
            MIDDLEWARE={
                'remove': 'allauth.usersessions.middleware.UserSessionsMiddleware'
            }
        ):
            # the middleware chain is set on the first request, so log in with a
            # different client while the UserSessionsMiddleware is turned off
            no_middleware_client = Client()
            no_middleware_client.post(
                HEADLESS_LOGIN_URL, data=data, content_type='application/json'
            )

        with CaptureQueriesContext(connection) as ctx3:
            # hit an arbitrary endpoint and record the number of queries performed
            no_middleware_client.get(reverse('api_v2:access-log-list'))
            query_count = len(ctx3.captured_queries)

        with self.assertNumQueries(query_count):
            # ensure the UserSessionsMiddleware does not perform any extra queries
            # when we hit the same endpoint
            middleware_client.get(reverse('api_v2:access-log-list'))

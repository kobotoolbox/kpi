import base64
from contextlib import suppress
from unittest.mock import patch

import pyotp
from allauth.account.models import EmailAddress
from allauth.core import context
from allauth.mfa.adapter import get_adapter
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret
from constance.test import override_config
from django.db import transaction
from django.test import RequestFactory, override_settings
from rest_framework import status

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.main.models import UserProfile
from kpi.tests.kpi_test_case import BaseTestCase
from ...reauthentication import is_valid_mfa_code
from ..utils import get_totp_authenticator, sync_mfa_profiles, user_has_active_mfa
from .utils import activate_mfa_for_user, get_mfa_code_for_user

HEADLESS_URL = '/api/v2/allauth/browser/v1'


@override_config(MFA_ENABLED=True)
@override_settings(ACCOUNT_RATE_LIMITS=False)
class HeadlessMfaTestCase(BaseTestCase):
    """
    MFA turned on or off through allauth's headless endpoints (used by the
    frontend) must be honoured everywhere in KPI
    """

    fixtures = ['test_data']

    def setUp(self):
        self.someuser = User.objects.get(username='someuser')
        self._verify_email(self.someuser)

    @staticmethod
    def _verify_email(user):
        EmailAddress.objects.update_or_create(
            user=user,
            email=user.email,
            defaults={'verified': True, 'primary': True},
        )

    def _login(self, username='someuser', password='someuser'):
        return self.client.post(
            f'{HEADLESS_URL}/auth/login',
            data={'username': username, 'password': password},
            content_type='application/json',
        )

    def _login_with_mfa(self, user, password):
        response = self._login(user.username, password)
        assert self._pending_flows(response) == ['mfa_authenticate']
        response = self.client.post(
            f'{HEADLESS_URL}/auth/2fa/authenticate',
            data={'code': get_mfa_code_for_user(user)},
            content_type='application/json',
        )
        assert response.status_code == status.HTTP_200_OK

    def _reauthenticate(self, password='someuser'):
        """
        A login no longer counts as a recent re-authentication: allauth's
        account-sensitive endpoints need an explicit one, as the frontend does
        """
        response = self.client.post(
            f'{HEADLESS_URL}/auth/reauthenticate',
            data={'password': password},
            content_type='application/json',
        )
        assert response.status_code == status.HTTP_200_OK

    @staticmethod
    def _pending_flows(response):
        return [
            flow['id']
            for flow in response.json()['data'].get('flows', [])
            if flow.get('is_pending')
        ]

    def _assert_basic_auth_status(self, expected_status):
        self.client.logout()
        token = base64.b64encode(b'someuser:someuser').decode()
        response = self.client.get(
            '/api/v2/assets/',
            HTTP_AUTHORIZATION=f'Basic {token}',
        )
        assert response.status_code == expected_status

    def test_mfa_activated_with_headless_is_enforced(self):
        assert self._login().status_code == status.HTTP_200_OK
        self._reauthenticate()
        response = self.client.get(f'{HEADLESS_URL}/account/authenticators/totp')
        secret = response.json()['meta']['secret']
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f'{HEADLESS_URL}/account/authenticators/totp',
                data={'code': pyotp.TOTP(secret).now()},
                content_type='application/json',
            )
        assert response.status_code == status.HTTP_200_OK

        assert get_adapter().is_mfa_enabled(self.someuser)
        assert UserProfile.objects.get(user=self.someuser).is_mfa_active

        # The next login asks for a code
        self.client.logout()
        assert self._pending_flows(self._login()) == ['mfa_authenticate']

        # Password-only API access is refused
        self._assert_basic_auth_status(status.HTTP_401_UNAUTHORIZED)

    def test_mfa_deactivated_with_headless_is_released(self):
        activate_mfa_for_user(self.client, self.someuser)
        assert UserProfile.objects.get(user=self.someuser).is_mfa_active
        self._login_with_mfa(self.someuser, 'someuser')
        self._reauthenticate()

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(f'{HEADLESS_URL}/account/authenticators/totp')
        assert response.status_code == status.HTTP_200_OK

        assert not user_has_active_mfa(self.someuser)
        assert not Authenticator.objects.filter(user=self.someuser).exists()
        assert not UserProfile.objects.get(user=self.someuser).is_mfa_active

        self._assert_basic_auth_status(status.HTTP_200_OK)

    def test_codes_regenerated_with_headless_are_accepted(self):
        activate_mfa_for_user(self.client, self.someuser)
        self._login_with_mfa(self.someuser, 'someuser')
        self._reauthenticate()

        response = self.client.post(
            f'{HEADLESS_URL}/account/authenticators/recovery-codes',
            content_type='application/json',
        )
        assert response.status_code == status.HTTP_200_OK
        recovery_code = response.json()['data']['unused_codes'][0]

        # KPI's code validation finds the new recovery codes
        with context.request_context(RequestFactory().post('/')):
            assert is_valid_mfa_code(self.someuser, recovery_code)

    @override_config(SUPERUSER_AUTH_ENFORCEMENT=True)
    def test_superuser_cannot_deactivate_with_headless_when_enforced(self):
        superuser = User.objects.create_superuser(
            username='su', password='su', email='su@example.com'
        )
        self._verify_email(superuser)
        activate_mfa_for_user(self.client, superuser)
        self._login_with_mfa(superuser, 'su')
        self._reauthenticate('su')

        response = self.client.delete(f'{HEADLESS_URL}/account/authenticators/totp')
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert get_totp_authenticator(superuser) is not None
        assert UserProfile.objects.get(user=superuser).is_mfa_active

    def test_sync_mfa_profiles(self):
        activate_mfa_for_user(self.client, self.someuser)
        anotheruser = User.objects.get(username='anotheruser')
        # Simulate profiles that drifted from the authenticators
        UserProfile.objects.filter(user=self.someuser).update(is_mfa_active=False)
        UserProfile.objects.update_or_create(
            user=anotheruser, defaults={'is_mfa_active': True}
        )

        assert sync_mfa_profiles() == (1, 1)
        assert UserProfile.objects.get(user=self.someuser).is_mfa_active
        assert not UserProfile.objects.get(user=anotheruser).is_mfa_active

        # A NULL column reads as False and must be switched on too
        UserProfile.objects.filter(user=self.someuser).update(is_mfa_active=None)
        assert not UserProfile.objects.get(user=self.someuser).is_mfa_active
        assert sync_mfa_profiles() == (1, 0)
        assert UserProfile.objects.get(user=self.someuser).is_mfa_active

    def test_rolled_back_activation_does_not_sync_user_profile(self):
        """
        In production the profile lives in KoboCAT's database, which would keep
        the flag of a TOTP authenticator whose creation was rolled back
        """

        with (
            patch.object(UserProfile, 'set_mfa_status') as set_mfa_status,
            self.captureOnCommitCallbacks(execute=True),
            suppress(RuntimeError),
            transaction.atomic(),
        ):
            TOTP.activate(self.someuser, generate_totp_secret())
            raise RuntimeError

        assert get_totp_authenticator(self.someuser) is None
        set_mfa_status.assert_not_called()

    def test_deleting_user_with_mfa(self):
        """
        The profile sync on TOTP deletion must not recreate a profile for a
        user being deleted
        """
        activate_mfa_for_user(self.client, self.someuser)
        user_id = self.someuser.pk
        UserProfile.objects.filter(user_id=user_id).delete()

        self.someuser.delete()

        assert not Authenticator.objects.filter(user_id=user_id).exists()
        assert not UserProfile.objects.filter(user_id=user_id).exists()

from allauth.account.models import EmailAddress
from constance.test import override_config
from freezegun import freeze_time
from rest_framework import status

from kobo.apps.accounts.mfa.tests.utils import activate_mfa_for_user
from kobo.apps.kobo_auth.shortcuts import User
from kpi.tests.kpi_test_case import KpiTestCase

HEADLESS_LOGIN_URL = '/api/v2/allauth/browser/v1/auth/login'


@freeze_time('2026-01-01 12:00:00')
class TestStripeMFALogin(KpiTestCase):
    def setUp(self):
        self.someuser = User.objects.get(username='someuser')

        # Confirm someuser's e-mail address as primary and verified
        email_address, _ = EmailAddress.objects.get_or_create(user=self.someuser)
        email_address.primary = True
        email_address.verified = True
        email_address.save()

        # Activate MFA for someuser
        activate_mfa_for_user(self.client, self.someuser)
        # Ensure `self.client` is not authenticated
        self.client.logout()

    @override_config(MFA_ENABLED=True)
    def test_mfa_login_works_for_everyone(self):
        """
        Test that the login asks for a code unconditionally for any user
        """

        response = self._login('someuser')

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert self._pending_flows(response) == ['mfa_authenticate']

    @override_config(MFA_ENABLED=False)
    def test_mfa_globally_disabled(self):
        """
        Test that the code is not asked for if the feature is globally disabled
        """

        response = self._login('someuser')

        assert response.status_code == status.HTTP_200_OK

    @override_config(MFA_ENABLED=True)
    def test_no_mfa_login_with_wrong_password(self):
        """
        Test if MFA by-pass does not create a hole and let the
        user log in with wrong credentials.
        """

        response = self._login('someuser', password='badpassword')

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert '_auth_user_id' not in self.client.session

    def _login(self, username, password=None):
        return self.client.post(
            HEADLESS_LOGIN_URL,
            data={'username': username, 'password': password or username},
            content_type='application/json',
        )

    @staticmethod
    def _pending_flows(response):
        return [
            flow['id']
            for flow in response.json()['data'].get('flows', [])
            if flow.get('is_pending')
        ]

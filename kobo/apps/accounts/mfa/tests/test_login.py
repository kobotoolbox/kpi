from allauth.account.models import EmailAddress
from constance.test import override_config
from django.conf import settings
from django.urls import reverse
from freezegun import freeze_time
from rest_framework import status

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.main.models import UserProfile
from kpi.tests.kpi_test_case import KpiTestCase
from .utils import activate_mfa_for_user

HEADLESS_LOGIN_URL = '/api/v2/allauth/browser/v1/auth/login'


@freeze_time('2026-01-01 12:00:00')
class LoginTests(KpiTestCase):
    def setUp(self):
        self.someuser = User.objects.get(username='someuser')
        self.anotheruser = User.objects.get(username='anotheruser')

        # Confirm users' e-mail addresses as primary and verified
        email_address, _ = EmailAddress.objects.get_or_create(user=self.someuser)
        email_address.primary = True
        email_address.verified = True
        email_address.save()

        email_address, _ = EmailAddress.objects.get_or_create(user=self.anotheruser)
        email_address.primary = True
        email_address.verified = True
        email_address.save()

        # Activate MFA for someuser
        activate_mfa_for_user(self.client, self.someuser)
        # Ensure `self.client` is not authenticated
        self.client.logout()

    def test_login_with_mfa_enabled(self):
        """
        Validate that the login asks for a code after the password
        """

        response = self._login('someuser')

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert self._pending_flows(response) == ['mfa_authenticate']

    @override_config(MFA_ENABLED=False)
    def test_mfa_globally_disabled(self):
        response = self._login('someuser')

        assert response.status_code == status.HTTP_200_OK

    def test_login_with_mfa_disabled(self):
        """
        Validate that the login does not ask for a code when the user has no MFA
        """

        response = self._login('anotheruser')

        assert response.status_code == status.HTTP_200_OK

    def test_admin_login(self):
        """
        Admin login is disabled and should redirect to normal login form
        with `?next=admin`
        """

        response = self.client.get(reverse('admin:login'))

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == (
            f"{settings.LOGIN_URL}?next={reverse('admin:login')}"
        )

    def test_admin_refuses_signed_in_user_who_is_not_staff(self):
        """
        A signed-in user who isn't staff gets a 403, not the login screen,
        which can't help someone already signed in
        """

        self.client.force_login(self.anotheruser)

        response = self.client.get(reverse('admin:index'), follow=True)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert 'data-error-code="403"' in response.content.decode()
        assert response.redirect_chain == [
            (f"{reverse('admin:login')}?next={reverse('admin:index')}", 302)
        ]

    def test_admin_lets_staff_through(self):
        staff = User.objects.create_user(username='staff', is_staff=True)
        UserProfile.objects.create(user=staff, validated_password=True)
        self.client.force_login(staff)

        response = self.client.get(reverse('admin:login'))

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == reverse('admin:index')

    def _login(self, username):
        return self.client.post(
            HEADLESS_LOGIN_URL,
            data={'username': username, 'password': username},
            content_type='application/json',
        )

    @staticmethod
    def _pending_flows(response):
        return [
            flow['id']
            for flow in response.json()['data'].get('flows', [])
            if flow.get('is_pending')
        ]

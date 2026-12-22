import re
from urllib.parse import parse_qs, urlsplit

from ddt import data, ddt
from django.conf import settings
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse, set_script_prefix
from model_bakery import baker
from rest_framework import status

from hub.models.sitewide_message import SitewideMessage
from kobo.apps.kobo_auth.shortcuts import User
from .utils import (
    CONFIRM_EMAIL_ROUTE,
    HEADLESS_PASSWORD_REQUEST_URL,
    HEADLESS_PASSWORD_RESET_URL,
    HEADLESS_SIGNUP_URL,
    HEADLESS_VERIFY_EMAIL_URL,
    NEW_PASSWORD_ROUTE,
    clear_email_change_throttle,
    get_emailed_key,
    record_authentication,
)


@ddt
@override_settings(ACCOUNT_RATE_LIMITS=False)
class EmailLinksTestCase(TestCase):
    """
    Links in allauth's emails open the frontend's screens under the app's
    root, and the key each link carries is accepted by the headless endpoint
    that screen calls
    """

    @data('/', '/kpi/')
    def test_activation_link_opens_the_confirm_email_screen(self, root):
        self._serve_under(root)
        SitewideMessage.objects.create(slug='terms_of_service', body='tos agreement')
        response = self.client.post(
            HEADLESS_SIGNUP_URL,
            {
                'username': 'newcomer',
                'email': 'newcomer@example.com',
                'password': 'a-Sufficiently-Long-Passphrase-42',
                'terms_of_service': True,
            },
            content_type='application/json',
        )
        # Pending verification, so not logged in yet
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

        key = get_emailed_key(mail.outbox[0], CONFIRM_EMAIL_ROUTE, root)
        self._assert_email_verification_key_works(key)
        assert User.objects.get(username='newcomer').emailaddress_set.get().verified

    @data(
        '/#/forms/aBc/summary',
        '/#/forms/aBc?tab=data&x=1',
        '/#/library?q=two words',
        '/#/library?q=a+b',
    )
    def test_confirmation_link_keeps_next_intact(self, next_url):
        self._request_email_change({'email': 'new@example.com', 'next': next_url})

        link = re.search(
            rf'\S+{re.escape(CONFIRM_EMAIL_ROUTE)}\S+', mail.outbox[0].body
        ).group()
        # The frontend router reads the query from inside the `#` part
        query = urlsplit(link).fragment.partition('?')[2]
        assert parse_qs(query) == {'next': [next_url]}

    def test_email_change_link_opens_the_confirm_email_screen(self):
        user = self._request_email_change({'email': 'new@example.com'})

        key = get_emailed_key(mail.outbox[0], CONFIRM_EMAIL_ROUTE)
        self._assert_email_verification_key_works(key)
        user.refresh_from_db()
        assert user.email == 'new@example.com'

    @data('/', '/kpi/')
    def test_password_reset_link_opens_the_new_password_screen(self, root):
        self._serve_under(root)
        user = baker.make(settings.AUTH_USER_MODEL, username='forgetful')
        user.set_password('the-Old-Passphrase-42')
        user.save()
        baker.make(
            'account.emailaddress',
            user=user,
            email='forgetful@example.com',
            primary=True,
            verified=True,
        )
        response = self.client.post(
            HEADLESS_PASSWORD_REQUEST_URL,
            {'email': 'forgetful@example.com'},
            content_type='application/json',
        )
        assert response.status_code == status.HTTP_200_OK

        key = get_emailed_key(mail.outbox[0], NEW_PASSWORD_ROUTE, root)
        response = self.client.get(
            HEADLESS_PASSWORD_RESET_URL, HTTP_X_PASSWORD_RESET_KEY=key
        )
        assert response.status_code == status.HTTP_200_OK
        response = self.client.post(
            HEADLESS_PASSWORD_RESET_URL,
            {'key': key, 'password': 'a-Brand-New-Passphrase-42'},
            content_type='application/json',
        )
        # Reset, but `ACCOUNT_LOGIN_ON_PASSWORD_RESET` is off
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        user.refresh_from_db()
        assert user.check_password('a-Brand-New-Passphrase-42')

    def _assert_email_verification_key_works(self, key):
        response = self.client.get(
            HEADLESS_VERIFY_EMAIL_URL, HTTP_X_EMAIL_VERIFICATION_KEY=key
        )
        assert response.status_code == status.HTTP_200_OK
        response = self.client.post(
            HEADLESS_VERIFY_EMAIL_URL, {'key': key}, content_type='application/json'
        )
        assert response.status_code == status.HTTP_200_OK

    def _serve_under(self, root):
        """
        Serve the test's requests under `root`, as uWSGI's mount at
        `KPI_PREFIX` does; the test client leaves it at `/`
        """

        set_script_prefix(root)
        self.addCleanup(set_script_prefix, '/')

    def _request_email_change(self, post_data):
        """
        Log in a user with a verified address and ask to change it, which
        emails a confirmation link for the new address

        `post_data` is sent as a form, because `next` is read from
        `request.POST`, which a JSON body leaves empty.
        """

        user = baker.make(settings.AUTH_USER_MODEL)
        baker.make(
            'account.emailaddress',
            user=user,
            email='old@example.com',
            primary=True,
            verified=True,
        )
        self.client.force_login(user)
        record_authentication(self.client)
        clear_email_change_throttle(user)
        response = self.client.post(reverse('emailaddress-list'), post_data)
        assert response.status_code == status.HTTP_201_CREATED
        return user

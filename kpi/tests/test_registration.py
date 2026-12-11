# coding: utf-8
import constance
from allauth.socialaccount.adapter import get_adapter as get_social_adapter
from allauth.socialaccount.models import SocialApp, SocialLogin
from constance.test import override_config
from ddt import data, ddt, unpack
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils.translation import gettext as t

from hub.models.sitewide_message import SitewideMessage
from kobo.apps.accounts.models import SocialAppCustomData, SocialAppManagedDomain
from kobo.apps.accounts.tests.constants import (
    APP_PROVIDER_ID,
    SOCIALACCOUNT_PROVIDERS,
)
from kobo.apps.accounts.tests.utils import MockProvider
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.kobo_scim.models import IdentityProvider


@ddt
class RegistrationTestCase(TestCase):
    @property
    def valid_data(self):
        User = get_user_model()
        return {
            'name': 'alice',
            User.USERNAME_FIELD: 'alice',
            'email': 'alice@example.com',
            'password1': 'swordfish',
            'password2': 'swordfish',
        }

    # use `override_config` decorator to deactivate all password validators
    # to let this test use a simple password.
    @override_config(
        ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=False,
        ENABLE_PASSWORD_USER_ATTRIBUTE_SIMILARITY_VALIDATION=False,
        ENABLE_MOST_RECENT_PASSWORD_VALIDATION=False,
        ENABLE_COMMON_PASSWORD_VALIDATION=False,
        ENABLE_PASSWORD_CUSTOM_CHARACTER_RULES_VALIDATION=False,
    )
    def test_empty_string_allows_all_domains(self):
        self.assertEqual(
            constance.config.REGISTRATION_ALLOWED_EMAIL_DOMAINS, ''
        )
        response = self.client.post(reverse('account_signup'), data=self.valid_data)
        self.assertRedirects(response, '/accounts/confirm-email/')

    # use `override_config` decorator to deactivate all password validators
    # to let this test use a simple password.
    @override_config(
        ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=False,
        ENABLE_PASSWORD_USER_ATTRIBUTE_SIMILARITY_VALIDATION=False,
        ENABLE_MOST_RECENT_PASSWORD_VALIDATION=False,
        ENABLE_COMMON_PASSWORD_VALIDATION=False,
        ENABLE_PASSWORD_CUSTOM_CHARACTER_RULES_VALIDATION=False,
        REGISTRATION_ALLOWED_EMAIL_DOMAINS='foo.bar\nexample.com'
    )
    def test_allowed_domain_can_register(self):
        response = self.client.post(reverse('account_signup'), data=self.valid_data)
        self.assertRedirects(response, '/accounts/confirm-email/')

    # use `override_config` decorator to deactivate all password validators
    # to let this test use a simple password.
    @override_config(
        ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=False,
        ENABLE_PASSWORD_USER_ATTRIBUTE_SIMILARITY_VALIDATION=False,
        ENABLE_MOST_RECENT_PASSWORD_VALIDATION=False,
        ENABLE_COMMON_PASSWORD_VALIDATION=False,
        ENABLE_PASSWORD_CUSTOM_CHARACTER_RULES_VALIDATION=False,
        REGISTRATION_ALLOWED_EMAIL_DOMAINS='foo.bar\nbaz.qux'
    )
    def test_disallowed_domain_cannot_register(self):
        response = self.client.post(
            reverse('account_signup'), data=self.valid_data
        )
        self.assertIn(
            t('This email domain is not allowed to create an account').encode(),
            response.content,
        )

    @override_config(
        ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=False,
        ENABLE_PASSWORD_USER_ATTRIBUTE_SIMILARITY_VALIDATION=False,
        ENABLE_MOST_RECENT_PASSWORD_VALIDATION=False,
        ENABLE_COMMON_PASSWORD_VALIDATION=False,
        ENABLE_PASSWORD_CUSTOM_CHARACTER_RULES_VALIDATION=False,
        REGISTRATION_BLACKLIST_EMAIL_DOMAINS='bad-domain.com\nmalicious.net',
        REGISTRATION_BLACKLIST_ERROR_MESSAGE='Go away!'
    )
    def test_blacklisted_domain_cannot_register(self):
        data = self.valid_data.copy()
        data['email'] = 'hacker@bad-domain.com'

        response = self.client.post(
            reverse('account_signup'), data=data
        )
        self.assertIn(b'Go away!', response.content)
        self.assertFalse(User.objects.filter(username='alice').exists())

    @override_config(
        ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=False,
        ENABLE_PASSWORD_USER_ATTRIBUTE_SIMILARITY_VALIDATION=False,
        ENABLE_MOST_RECENT_PASSWORD_VALIDATION=False,
        ENABLE_COMMON_PASSWORD_VALIDATION=False,
        ENABLE_PASSWORD_CUSTOM_CHARACTER_RULES_VALIDATION=False,
        REGISTRATION_BLACKLIST_EMAIL_DOMAINS='bad-domain.com'
    )
    def test_non_blacklisted_domain_can_register(self):
        response = self.client.post(
            reverse('account_signup'), data=self.valid_data
        )
        self.assertRedirects(response, '/accounts/confirm-email/')

    @override_config(
        ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=False,
        ENABLE_PASSWORD_USER_ATTRIBUTE_SIMILARITY_VALIDATION=False,
        ENABLE_MOST_RECENT_PASSWORD_VALIDATION=False,
        ENABLE_COMMON_PASSWORD_VALIDATION=False,
        ENABLE_PASSWORD_CUSTOM_CHARACTER_RULES_VALIDATION=False,
    )
    def test_empty_blacklist_allows_registration(self):
        response = self.client.post(
            reverse('account_signup'), data=self.valid_data
        )
        self.assertRedirects(response, '/accounts/confirm-email/')

    @override_config(
        ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=False,
        ENABLE_PASSWORD_USER_ATTRIBUTE_SIMILARITY_VALIDATION=False,
        ENABLE_MOST_RECENT_PASSWORD_VALIDATION=False,
        ENABLE_COMMON_PASSWORD_VALIDATION=False,
        ENABLE_PASSWORD_CUSTOM_CHARACTER_RULES_VALIDATION=False,
        REGISTRATION_BLACKLIST_EMAIL_DOMAINS='bad-domain.com'
    )
    def test_default_blacklist_error_message(self):
        """
        Test that if a blacklisted domain is used, and there is no custom error
        message set, registration should be blocked and the default error message
        should be shown
        """
        data = self.valid_data.copy()
        data['email'] = 'user@bad-domain.com'

        response = self.client.post(
            reverse('account_signup'), data=data
        )
        self.assertIn(
            b'Account creation restricted for this server. '
            b'Your organization uses a separate private KoboToolbox server. '
            b'Please contact your organization support team for assistance.',
            response.content
        )
        self.assertFalse(User.objects.filter(username='alice').exists())

    @override_config(REGISTRATION_OPEN=False)
    def test_signup_closed_shows_default_message(self):
        response = self.client.get(reverse('account_signup'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            t('We are sorry, but the sign up is currently closed.').encode(),
            response.content,
        )

    @override_config(REGISTRATION_OPEN=False)
    def test_signup_closed_shows_custom_message(self):
        SitewideMessage.objects.create(
            slug='signup_closed_message',
            body='Registration is paused for maintenance.',
        )
        response = self.client.get(reverse('account_signup'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Registration is paused for maintenance.', response.content)
        self.assertNotIn(
            t('We are sorry, but the sign up is currently closed.').encode(),
            response.content,
        )

    def test_login_shows_signup_link_by_default(self):
        response = self.client.get(reverse('account_login'))
        self.assertContains(response, t('Create an account'))

    @override_config(REGISTRATION_OPEN=False)
    def test_login_hides_signup_link_when_registration_closed(self):
        response = self.client.get(reverse('account_login'))
        self.assertNotContains(response, t('Create an account'))

    @override_settings(SOCIALACCOUNT_PROVIDERS=SOCIALACCOUNT_PROVIDERS)
    @override_config(REGISTRATION_OPEN=False)
    def test_login_hides_signup_link_when_closed_even_with_open_signup_provider(self):
        # `open_signup` opens the SSO flow, not the password signup page, so
        # the "Create an account" link stays hidden when registration is closed
        SocialApp.objects.all().delete()  # remove the app created by migration 0007
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider='openid_connect',
            provider_id=APP_PROVIDER_ID,
            settings={'hidden': True},  # settings-backed test app supplies the URL
        )
        SocialAppCustomData.objects.create(
            social_app=social_app, is_public=True, open_signup=True
        )

        response = self.client.get(reverse('account_login'))
        self.assertNotContains(response, t('Create an account'))

    @override_config(REGISTRATION_OPEN=False)
    def test_login_hides_signup_link_when_open_signup_provider_is_private(self):
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider='Test App',
        )
        SocialAppCustomData.objects.create(social_app=social_app, open_signup=True)

        response = self.client.get(reverse('account_login'))
        self.assertNotContains(response, t('Create an account'))

    @override_settings(SOCIALACCOUNT_PROVIDERS=SOCIALACCOUNT_PROVIDERS)
    def test_cannot_use_password_with_managed_social_app(self):
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider='Test App',
        )
        custom_data = SocialAppCustomData.objects.create(
            social_app=social_app, managed=True
        )
        SocialAppManagedDomain.objects.create(
            domain='example.com', social_app=custom_data
        )
        data = self.valid_data.copy()
        data['email'] = 'user@example.com'

        response = self.client.post(reverse('account_signup'), data=data)
        self.assertIn(
            b'Your organization has restricted the use of passwords.'
            b' Please sign up using SSO instead.',
            response.content,
        )
        self.assertFalse(User.objects.filter(username='alice').exists())

    @override_settings(SOCIALACCOUNT_PROVIDERS=SOCIALACCOUNT_PROVIDERS)
    def test_can_use_password_with_unmanaged_social_app(self):
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider='Test App',
        )
        custom_data = SocialAppCustomData.objects.create(social_app=social_app)
        SocialAppManagedDomain.objects.create(
            domain='example.com', social_app=custom_data
        )
        data = self.valid_data.copy()
        data['email'] = 'user@example.com'

        self.client.post(reverse('account_signup'), data=data)
        self.assertTrue(User.objects.filter(username='alice').exists())

    @override_config(REGISTRATION_OPEN=False)
    @data(
        # managed, matching email, expect success
        (True, True, True),
        (True, False, False),
        (False, True, False),
        (False, False, False),
    )
    @unpack
    def test_registration_closed_with_managed_sso(
        self, managed, matching_email, expect_success
    ):
        email = 'uSeR@eXaMpLe.com' if matching_email else 'user@other.com'
        request = RequestFactory().get(reverse('account_login'))

        provider = MockProvider(request=request)
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider=provider.id,
        )
        provider.app = social_app
        social_login = SocialLogin(user=User(email=email), provider=provider)

        custom_data = SocialAppCustomData.objects.create(
            social_app=social_app, managed=managed
        )
        SocialAppManagedDomain.objects.create(
            domain='example.com', social_app=custom_data
        )
        success = get_social_adapter().is_open_for_signup(request, social_login)
        assert success is expect_success

    @override_config(REGISTRATION_OPEN=False)
    def test_registration_closed_with_different_sso(self):
        # edge case: user tries to register with a different SSO than the
        # one that manages their domain
        email = 'uSeR@eXaMpLe.com'
        request = RequestFactory().get(reverse('account_login'))
        provider = MockProvider(request=request)

        # unrelated social app, used for login (matched by provider)
        user_social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test Provider',
            provider=provider.id,
        )

        managed_social_app = SocialApp.objects.create(
            client_id='test.service.id2',
            secret='test.service.secret2',
            name='Test App 2',
            provider='Test App 2',
        )
        provider.app = user_social_app

        social_login = SocialLogin(user=User(email=email), provider=provider)

        custom_data = SocialAppCustomData.objects.create(
            social_app=managed_social_app, managed=True
        )
        SocialAppManagedDomain.objects.create(
            domain='example.com', social_app=custom_data
        )
        success = get_social_adapter().is_open_for_signup(request, social_login)
        assert success is False

    @override_config(REGISTRATION_OPEN=False)
    def test_open_signup_allows_any_domain_when_registration_closed(self):
        request, social_login = self._social_login_for(
            {'open_signup': True}, 'user@some-other-domain.test'
        )

        assert get_social_adapter().is_open_for_signup(request, social_login) is True

    @override_config(REGISTRATION_OPEN=False)
    def test_open_signup_does_not_accept_managed_domain_of_another_provider(self):
        # `open_signup` must not let a provider hijack a domain that another
        # provider manages: the organisation mandated SSO through that one
        managed_app = SocialApp.objects.create(
            client_id='managed.id',
            secret='managed.secret',
            name='Managed App',
            provider='Managed App',
        )
        managed_custom = SocialAppCustomData.objects.create(
            social_app=managed_app, managed=True
        )
        SocialAppManagedDomain.objects.create(
            domain='managed.test', social_app=managed_custom
        )

        request, social_login = self._social_login_for(
            {'open_signup': True}, 'user@managed.test'
        )

        assert get_social_adapter().is_open_for_signup(request, social_login) is False

    @override_config(REGISTRATION_OPEN=False)
    def test_open_signup_false_keeps_unlisted_domain_closed(self):
        request, social_login = self._social_login_for(
            {'open_signup': False}, 'user@some-other-domain.test'
        )

        assert get_social_adapter().is_open_for_signup(request, social_login) is False

    @override_config(REGISTRATION_OPEN=False)
    def test_no_custom_data_keeps_unlisted_domain_closed(self):
        request = RequestFactory().get(reverse('account_login'))
        provider = MockProvider(request=request)
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider=provider.id,
        )
        provider.app = social_app
        social_login = SocialLogin(
            user=User(email='user@some-other-domain.test'), provider=provider
        )

        assert get_social_adapter().is_open_for_signup(request, social_login) is False

    @override_config(REGISTRATION_OPEN=False)
    def test_open_signup_without_email_falls_back_to_registration_open(self):
        # A provider that hands over no address must not raise on the domain
        # lookup, and must not open signup on its own
        request, social_login = self._social_login_for({'open_signup': True}, '')

        assert get_social_adapter().is_open_for_signup(request, social_login) is False

    def test_open_signup_without_email_follows_registration_open(self):
        request, social_login = self._social_login_for({'open_signup': True}, '')

        assert get_social_adapter().is_open_for_signup(request, social_login) is True

    @override_config(REGISTRATION_OPEN=False)
    def test_closed_signup_with_missing_email_does_not_raise(self):
        # The same for a provider that is not open: no address means no managed
        # domain can match, not an `IndexError` on the split
        request, social_login = self._social_login_for({'open_signup': False}, '')

        assert get_social_adapter().is_open_for_signup(request, social_login) is False

    @override_config(REGISTRATION_OPEN=False)
    def test_scim_enabled_provider_stays_closed_with_open_signup(self):
        # The SCIM guard must stay first: provisioning owns account creation
        request, social_login = self._social_login_for(
            {'open_signup': True}, 'user@unmanaged.test'
        )
        IdentityProvider.objects.create(
            name='Test IdP',
            slug='test-idp',
            scim_api_key='secret',
            social_app=social_login.provider.app,
            is_active=True,
        )

        assert get_social_adapter().is_open_for_signup(request, social_login) is False

    @override_settings(SOCIALACCOUNT_PROVIDERS=SOCIALACCOUNT_PROVIDERS)
    def test_open_signup_does_not_lift_managed_password_ban(self):
        # `open_signup` opens SSO registration; the managed-domain rule bans
        # passwords on a domain, and the two must stay independent
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider='Test App',
        )
        custom_data = SocialAppCustomData.objects.create(
            social_app=social_app, managed=True, open_signup=True
        )
        SocialAppManagedDomain.objects.create(
            domain='example.com', social_app=custom_data
        )
        data = self.valid_data.copy()
        data['email'] = 'user@example.com'

        response = self.client.post(reverse('account_signup'), data=data)
        self.assertIn(
            b'Your organization has restricted the use of passwords.'
            b' Please sign up using SSO instead.',
            response.content,
        )
        self.assertFalse(User.objects.filter(username='alice').exists())

    def _social_login_for(self, custom_data_kwargs, email):
        request = RequestFactory().get(reverse('account_login'))
        provider = MockProvider(request=request)
        social_app = SocialApp.objects.create(
            client_id='test.service.id',
            secret='test.service.secret',
            name='Test App',
            provider=provider.id,
        )
        provider.app = social_app
        SocialAppCustomData.objects.create(social_app=social_app, **custom_data_kwargs)
        return request, SocialLogin(user=User(email=email), provider=provider)

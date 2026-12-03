import base64
import datetime
import itertools
from unittest.mock import patch

import pytest
from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from allauth.core.internal import ratelimit
from allauth.mfa.totp.internal.auth import TOTP
from ddt import data, ddt, unpack
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone
from freezegun import freeze_time
from oauth2_provider.models import Application

from kobo.apps.accounts.mfa.tests.utils import (
    activate_mfa_for_user,
)
from kobo.apps.accounts.tests.rate_limit_test_configs import (
    ALL_TEST_CONFIGS,
    PASSWORD,
)
from kobo.apps.kobo_auth.shortcuts import User

IP_1 = '1.2.3.4'
IP_2 = '5.6.7.8'


@ddt
@override_settings(ACCOUNT_RATE_LIMITS={'login_failed': '1/2m/ip,1/2m/key'})
class RateLimitTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.u1 = User.objects.create_user(
            username='one', password=PASSWORD, email='one@example.com'
        )
        self.u2 = User.objects.create_user(
            username='two', password=PASSWORD, email='two@example.com'
        )
        # verify users so a successful login returns 200 instead of 401
        EmailAddress.objects.create(
            user=self.u1, email=self.u1.email, primary=True, verified=True
        )
        EmailAddress.objects.create(
            user=self.u2, email=self.u2.email, primary=True, verified=True
        )
        self.oauth_client = Application.objects.create(
            authorization_grant_type=Application.GRANT_PASSWORD,
            user=self.u1,
            name='Test',
            client_type=Application.CLIENT_PUBLIC,
            client_secret='ClientSecret',
        )
        # allow tests to reuse mfa codes for easier testing
        code_used_patch = patch.object(TOTP, '_mark_code_used', return_value=True)
        code_used_patch.start()
        self.addCleanup(code_used_patch.stop)
        self.now = timezone.now()
        self.one_second_later = self.now + datetime.timedelta(seconds=1)
        self.three_minutes_later = self.now + datetime.timedelta(minutes=3)

    def _get_allauth_cache_key(self, user, mfa, request=None):
        if request is None:
            request = RequestFactory(REMOTE_ADDR=IP_1).get('/')
        if mfa:
            return f'mfa-auth-user-{str(user.pk)}'
        else:
            return get_adapter()._get_login_attempts_cache_key(
                request, username=user.username
            )

    def _force_initial_entry(self, mfa=False):
        request = RequestFactory(REMOTE_ADDR=IP_1).get('/')
        cache_key = self._get_allauth_cache_key(request=request, user=self.u1, mfa=mfa)
        ratelimit.consume(
            request=request,
            action='login_failed',
            key=cache_key,
            limit_get=True,
            app='allauth.account',
        )

    def skip_or_initialize_test(self, test_config, change_user):
        requires_pre_login = test_config.boolean_configs.requires_pre_login
        requires_cleanup = test_config.boolean_configs.requires_cleanup
        mfa = test_config.boolean_configs.mfa
        if mfa or requires_pre_login:
            if change_user:
                pytest.skip(
                    'Other users are not rate limited for'
                    ' mid-session endpoints or mfa-code failures'
                )
            if mfa:
                activate_mfa_for_user(self.client, self.u1)
            if requires_pre_login:
                test_config.login_with_password(
                    client=self.client,
                    username=self.u1.username,
                    ip=IP_1,
                    password=PASSWORD,
                )
        return requires_pre_login, requires_cleanup, mfa

    @data(*itertools.product(ALL_TEST_CONFIGS, [True, False], [True, False]))
    @unpack
    def test_credential_authentication_is_rate_limited(
        self, TestConfig, change_user, change_ip
    ):
        test_config = TestConfig()
        requires_pre_login, requires_cleanup, mfa = self.skip_or_initialize_test(
            test_config, change_user
        )

        current_user = self.u1
        current_ip = IP_1

        # make sure the request is working normally
        response = test_config.request_with_rate_limited_credential(
            client=self.client, username=self.u1.username, ip=IP_1
        )
        test_config.assert_success(response, test_case=self)
        if requires_pre_login or requires_cleanup:
            # start the process over again
            self.client.logout()
        if requires_pre_login:
            test_config.login_with_password(
                client=self.client,
                username=current_user.username,
                ip=IP_1,
                password=PASSWORD,
            )

        with freeze_time(self.now):
            # force a rate limit consumption to ensure all authenticators are looking
            # at the same history
            self._force_initial_entry(mfa=mfa)
        with freeze_time(self.one_second_later):
            if change_user:
                current_user = self.u2
            if change_ip:
                current_ip = IP_2
            response = test_config.request_with_rate_limited_credential(
                client=self.client, username=current_user.username, ip=current_ip
            )
            if change_user and change_ip:
                test_config.assert_success(response, test_case=self)
                if requires_cleanup:
                    self.client.logout()
            else:
                test_config.assert_rate_limited(response)

        with freeze_time(self.three_minutes_later):
            response = test_config.request_with_rate_limited_credential(
                client=self.client, username=current_user.username, ip=current_ip
            )
            test_config.assert_success(response, test_case=self)

    @override_settings(ACCOUNT_RATE_LIMITS={'login_failed': '1/2m/ip,1/2m/key'})
    @data(*itertools.product(ALL_TEST_CONFIGS, [True, False], [True, False]))
    @unpack
    def test_failed_authentication_consumes_rate(
        self, TestConfig, change_ip, change_user
    ):
        test_config = TestConfig()
        requires_pre_login, requires_cleanup, mfa = self.skip_or_initialize_test(
            test_config, change_user
        )

        current_user = self.u1
        current_ip = IP_1

        with freeze_time(self.now):
            response = test_config.request_with_rate_limited_credential(
                client=self.client,
                username=current_user.username,
                ip=IP_1,
                use_correct_credential=False,
            )
            test_config.assert_credential_failure(response)
        with freeze_time(self.one_second_later):
            if change_user:
                current_user = self.u2
            if change_ip:
                current_ip = IP_2
            request = RequestFactory(REMOTE_ADDR=current_ip).get('/')
            cache_key = self._get_allauth_cache_key(
                request=request, user=current_user, mfa=mfa
            )
            usage = ratelimit.consume(
                request=request,
                action='login_failed',
                key=cache_key,
                limit_get=True,
                app='allauth.account',
            )
            if change_ip and change_user:
                assert usage is not None
            else:
                assert usage is None

    @override_settings(ACCOUNT_RATE_LIMITS={'login_failed': '1/2m/ip,1/2m/key'})
    def test_basic_auth(self):
        def make_stuff(password):
            return base64.b64encode(bytes(f'{self.u1.username}:{password}', 'utf-8')).decode()
        now = timezone.now()
        response = self.client.get(reverse('currentuser-detail'),
                                   HTTP_AUTHORIZATION=f'Basic {make_stuff(PASSWORD)}')
        assert response.status_code == 200
        with freeze_time(now):
            response = self.client.get(reverse('currentuser-detail'), HTTP_AUTHORIZATION=f'Basic {make_stuff('bad')}')
            assert response.status_code == 401
            response = self.client.get(reverse('currentuser-detail'), HTTP_AUTHORIZATION=f'Basic {make_stuff(PASSWORD)}')
            assert response.status_code == 429

import datetime
import itertools
import sys
from unittest.mock import patch

import pytest
from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from allauth.core.internal import ratelimit
from allauth.mfa.totp.internal.auth import TOTP
from ddt import data, ddt, unpack
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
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
from kobo.apps.accounts.throttling import get_login_failed_retry_after
from kobo.apps.kobo_auth.shortcuts import User
from kpi.constants import PERM_MANAGE_ASSET
from kpi.models import Asset
from kpi.tests.utils.test_logger import becca_log

IP_1 = '1.2.3.4'
IP_2 = '5.6.7.8'


@ddt
@override_settings(ACCOUNT_RATE_LIMITS={'login_failed': '1/2m/ip,1/2m/key'})
class LoginFailedRateLimitTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.u1 = User.objects.create_user(
            username='one', password=PASSWORD, email='one@example.com'
        )
        self.u2 = User.objects.create_user(
            username='two', password=PASSWORD, email='two@example.com'
        )
        self.asset = Asset.objects.create(
            owner=self.u1,
            content={
                'survey': [
                    {
                        'type': 'text',
                        'label': 'q1',
                        'name': 'q1',
                        'kuid': 'abc',
                        'required': True,
                    },
                ]
            },
        )
        self.asset.deploy(backend='mock', active=True)
        self.asset.assign_perm(perm=PERM_MANAGE_ASSET, user_obj=self.u2)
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

    def _consume_usage(self, user=None, ip=None, mfa=False):
        # returns None if rate limit has been reached
        user = user or self.u1
        ip = ip or IP_1
        request = RequestFactory(REMOTE_ADDR=ip).get('/')
        cache_key = self._get_allauth_cache_key(request=request, user=user, mfa=mfa)
        becca_log(f'in consume usage {cache_key=}')
        if mfa:
            breakpoint()
        return ratelimit.consume(
            request=request,
            action='login_failed',
            key=cache_key,
            limit_get=True,
            app='allauth.account',
        )

    def skip_test_if_not_applicable(self, test_config, change_user):
        requires_pre_login = test_config.boolean_configs.requires_pre_login
        mfa = test_config.boolean_configs.mfa
        if (mfa or requires_pre_login) and change_user:
            pytest.skip(
                'Other users are not rate limited for'
                ' mid-session endpoints or mfa-code failures'
            )

    def initialize_test(self, test_config):
        requires_pre_login = test_config.boolean_configs.requires_pre_login
        requires_cleanup = test_config.boolean_configs.requires_cleanup
        mfa = test_config.boolean_configs.mfa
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
        setattr(test_config, 'asset', self.asset)
        self.skip_test_if_not_applicable(test_config, change_user)
        requires_pre_login, requires_cleanup, mfa = self.initialize_test(test_config)

        current_user = self.u1
        current_ip = IP_1

        # make sure the request is working normally
        response = test_config.request_with_rate_limited_credential(
            client=self.client, username=self.u1.username, ip=current_ip
        )
        test_config.assert_success(response, test_case=self)
        if requires_pre_login or requires_cleanup:
            # start the process over again
            self.client.logout()
        if requires_pre_login:
            test_config.login_with_password(
                client=self.client,
                username=current_user.username,
                ip=current_ip,
                password=PASSWORD,
            )

        with freeze_time(self.now):
            # use up the allotted rate limit
            usage = self._consume_usage(user=current_user, ip=current_ip, mfa=mfa)
            assert usage is not None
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

    @data(*itertools.product(ALL_TEST_CONFIGS, [True, False], [True, False]))
    @unpack
    def test_failed_authentication_consumes_rate(
        self, TestConfig, change_ip, change_user
    ):
        test_config = TestConfig()
        setattr(test_config, 'asset', self.asset)
        self.skip_test_if_not_applicable(test_config, change_user)
        requires_pre_login, requires_cleanup, mfa = self.initialize_test(test_config)

        current_user = self.u1
        current_ip = IP_1

        with freeze_time(self.now):
            response = test_config.request_with_rate_limited_credential(
                client=self.client,
                username=current_user.username,
                ip=IP_1,
                valid_creds=False,
            )
            test_config.assert_credential_failure(response)
        with freeze_time(self.one_second_later):
            if change_user:
                current_user = self.u2
            if change_ip:
                current_ip = IP_2
            usage = self._consume_usage(user=current_user, ip=current_ip, mfa=mfa)
            if change_ip and change_user:
                # a different user at a different ip should not be rate limited
                assert usage is not None
            else:
                # rate limited!
                assert usage is None

    @data(*ALL_TEST_CONFIGS)
    def test_successful_authentication_does_not_consume_rate(self, TestConfig):
        test_config = TestConfig()
        setattr(test_config, 'asset', self.asset)
        _, _, mfa = self.initialize_test(test_config)
        response = test_config.request_with_rate_limited_credential(
            client=self.client, username=self.u1.username, ip=IP_1
        )
        test_config.assert_success(response, test_case=self)
        usage = self._consume_usage(mfa=mfa)
        assert usage is not None

    @data(*ALL_TEST_CONFIGS)
    def test_non_auth_errors_do_not_consume_rate(self, TestConfig):
        test_config = TestConfig()
        if not test_config.boolean_configs.has_other_data:
            pytest.skip('No other data passed to this endpoint')
        setattr(test_config, 'asset', self.asset)
        _, _, mfa = self.initialize_test(test_config)
        response = test_config.request_with_rate_limited_credential(
            client=self.client,
            username=self.u1.username,
            ip=IP_1,
            valid_creds=True,
            bad_data=True,
        )
        assert response.status_code == 400
        usage = self._consume_usage(mfa=mfa)
        assert usage is not None

    @data(
        # key rates, ip rate, expected result
        ('1/5m/key', '1/20m/ip', 20 * 60),
        ('1/5m/key,1/30m/key', '1/20m/ip', 30 * 60),
        (None, '1/20m/ip', 20 * 60),
        ('1/5m/key', None, 5 * 60),
        (None, None, None),
    )
    @unpack
    def test_get_login_failed_retry_after(self, key_rates, ip_rate, expected_result):
        rates = []
        if key_rates:
            rates.append(key_rates)
        if ip_rate:
            rates.append(ip_rate)
        rate_str = ','.join(rates)
        with override_settings(ACCOUNT_RATE_LIMITS={'login_failed': rate_str}):
            assert get_login_failed_retry_after() == expected_result

    @override_settings(ACCOUNT_RATE_LIMITS={'login_failed': '5/2m/ip,5/2m/key'})
    def test_successful_password_reset_clears_rate_limit(self):
        activate_mfa_for_user(user=self.u1, client=self.client)
        self.client.force_login(self.u1)
        with freeze_time(self.now):
            # use up the allotted rate limit
            for _ in range(4):
                # any password reset, whether it used mfa, should clear both
                # the mfa rate and the password rate, so we check both here rather
                # than splitting the test up with ddt
                a1 = self._consume_usage(user=self.u1, ip=IP_1, mfa=True)
                a2 = self._consume_usage(user=self.u1, ip=IP_1, mfa=False)
                becca_log(f'\n{a1=}, {a2=}')
        # we should only have one more usage before we are rate limited
        last_usage_mfa = self._consume_usage(user=self.u1, ip=IP_1, mfa=True)
        last_usage_no_mfa = self._consume_usage(user=self.u1, ip=IP_1, mfa=False)
        assert self._consume_usage(mfa=True) is None
        assert self._consume_usage(mfa=False) is None
        # rollback the last 2 entries so we can do a password reset
        last_usage_mfa.rollback()
        last_usage_no_mfa.rollback()

        with freeze_time(self.one_second_later):
            with TestCase.captureOnCommitCallbacks(execute=True):
                response = self.client.patch(
                    path=reverse('currentuser-detail'),
                    data={'current_password': PASSWORD, 'new_password': 'new_password'},
                    content_type='application/json',
                    REMOTE_ADDR=IP_1
                )
                assert response.status_code == 200
        assert self._consume_usage(user=self.u1, ip=IP_1, mfa=True) is not None
        assert self._consume_usage(user=self.u1, ip=IP_1, mfa=False) is not None



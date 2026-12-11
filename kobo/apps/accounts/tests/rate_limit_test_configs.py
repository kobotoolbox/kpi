import base64
from dataclasses import dataclass
from typing import Protocol

from django.urls import reverse
from django_digest.test import Client as DigestClient
from oauth2_provider.models import Application
from requests import Response
from rest_framework import status

from kobo.apps.accounts.tests.mixins import (
    PASSWORD,
    AllauthMfaMixin,
    HeadlessLoginMixin,
    KpiRestEndpointMixin,
    RestEndpointMixin,
    TemplatedLoginMixin,
)
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.main.models import UserProfile
from kpi.models import AuthorizedApplication


@dataclass(frozen=True)
class RateLimitedTestBooleanConfigs:
    headless: bool = True
    requires_cleanup: bool = (
        False  # for endpoints that raise 409s if done twice in a row
    )
    requires_pre_login: bool = (
        False  # for mid-session endpoints that check password or mfa code
    )
    mfa: bool = False


# don't use abstract classes since we fill in a lot of required methods with mixins
class BaseRateLimitedTestConfig(Protocol):
    boolean_configs: RateLimitedTestBooleanConfigs

    def assert_credential_failure(self, response): ...
    def assert_rate_limited(self, response): ...
    def assert_success(self, response, **kwargs): ...

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ) -> Response: ...


# Authentication classes that use passwords: basic, digest
class BasicAuthTestConfig(RestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ):
        password = PASSWORD if use_correct_credential else f'{PASSWORD}bad'
        credentials = base64.b64encode(
            bytes(f'{username}:{password}', 'utf-8')
        ).decode()
        return client.get(
            reverse('currentuser-detail'),
            HTTP_AUTHORIZATION=f'Basic {credentials}',
            REMOTE_ADDR=ip,
        )


class DigestAuthTestConfig(RestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ):
        password = PASSWORD if use_correct_credential else f'{PASSWORD}bad'
        user = User.objects.get(username=username)
        user_profile, _ = UserProfile.objects.get_or_create(user=user)
        client = DigestClient()
        client.set_authorization(username, password, method='Digest')
        return client.get(reverse('form-list'), REMOTE_ADDR=ip)


# Authentication endpoints that use passwords: authorizedApplication, oauth
class AuthorizedApplicationTestConfig(RestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ):
        password = PASSWORD if use_correct_credential else f'{PASSWORD}bad'
        app: AuthorizedApplication = AuthorizedApplication(name='Auth app')
        app.save()
        header = {'HTTP_AUTHORIZATION': f'Token {app.key}'}
        return client.post(
            reverse('authorized-application-authenticate-user'),
            REMOTE_ADDR=ip,
            **header,
            data={'username': username, 'password': password},
        )


class Oauth2TestConfig(RestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        response_data = response.json()
        assert response_data['error'] == 'invalid_grant'
        assert response_data['error_description'] == 'Invalid credentials given.'

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ):
        password = PASSWORD if use_correct_credential else f'{PASSWORD}bad'
        user = User.objects.get(username=username)
        oauth_client, _ = Application.objects.get_or_create(
            authorization_grant_type=Application.GRANT_PASSWORD,
            user=user,
            name='Test',
            client_type=Application.CLIENT_PUBLIC,
            client_secret='ClientSecret',
        )
        header_credentials = base64.b64encode(
            f'{oauth_client.client_id}:ClientSecret'.encode()
        ).decode()
        header = {'HTTP_AUTHORIZATION': f'Basic {header_credentials}'}
        request_data = {
            'username': username,
            'password': password,
            'grant_type': Application.GRANT_PASSWORD,
        }
        return client.post(
            reverse('oauth2_provider:token'),
            data=request_data,
            **header,
            REMOTE_ADDR=ip,
        )


# Login flows. Templated or headless, with or without mfa
class TemplatedLoginTestConfig(TemplatedLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(headless=False)

    def assert_credential_failure(self, response):
        self.assert_failure(response, '__all__', 'username_password_mismatch')

    def assert_rate_limited(self, response):
        self.assert_failure(response, '__all__', 'too_many_login_attempts')

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ) -> Response:
        password = PASSWORD if use_correct_credential else f'{PASSWORD}bad'
        return self.login_with_password(client, username, ip, password)


class HeadlessLoginTestConfig(HeadlessLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(requires_cleanup=True)

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'username_password_mismatch')

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ) -> Response:
        password = PASSWORD if use_correct_credential else f'{PASSWORD}bad'
        return self.login_with_password(client, username, ip, password)


class HeadlessLoginWithMfaTestConfig(AllauthMfaMixin, HeadlessLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(requires_pre_login=True, mfa=True)
    url_name = 'headless:browser:mfa:authenticate'

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'incorrect_code')


class TemplatedLoginWithMfaTestConfig(AllauthMfaMixin, TemplatedLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(
        requires_pre_login=True, mfa=True, headless=False
    )
    url_name = 'mfa_authenticate'

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'code', 'incorrect_code')

    def assert_rate_limited(self, response):
        self.assert_failure(response, 'code', 'too_many_login_attempts')


# additional flows that require credentials:
# adding emails, changing passwords, regenerating codes
class ChangePasswordTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()
    url = reverse('currentuser-detail')
    default_request_data = {'new_password': PASSWORD}
    use_patch = True


class ChangePasswordMfaUserTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(mfa=True)
    url = reverse('currentuser-detail')
    default_request_data = {'new_password': PASSWORD}
    use_patch = True


class AddEmailTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()
    url = reverse('emailaddress-list')
    default_request_data = {'email': 'new@example.com'}


class AddEmailMfaUserTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(mfa=True)
    url = reverse('emailaddress-list')
    default_request_data = {'email': 'new@example.com'}


class RegenerateCodesTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(mfa=True)
    url = reverse('mfa-regenerate', args=['app'])
    default_request_data = {'email': 'new@example.com'}
    mfa_code_key = 'code'


ALL_TEST_CONFIGS = [
    AuthorizedApplicationTestConfig,
    BasicAuthTestConfig,
    DigestAuthTestConfig,
    Oauth2TestConfig,
    HeadlessLoginTestConfig,
    TemplatedLoginTestConfig,
    HeadlessLoginWithMfaTestConfig,
    TemplatedLoginWithMfaTestConfig,
    ChangePasswordTestConfig,
    ChangePasswordMfaUserTestConfig,
    AddEmailTestConfig,
    AddEmailMfaUserTestConfig,
    RegenerateCodesTestConfig,
]

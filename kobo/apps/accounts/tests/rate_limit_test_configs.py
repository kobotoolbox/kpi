import base64
from collections import ChainMap
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

from django.conf import settings
from django.test import override_settings
from django.urls import reverse
from django_digest.test import Client as DigestClient
from oauth2_provider.models import Application
from requests import Response
from rest_framework import status

from kobo.apps.accounts.tests.mixins import (
    PASSWORD,
    AllauthMfaMixin,
    ChangePasswordEndpointMixin,
    HeadlessLoginMixin,
    KpiRestEndpointMixin,
    OpenRosaEndpointMixin,
    RestEndpointMixin,
    TemplatedLoginMixin,
)
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.main.models import UserProfile
from kpi.models import Asset, AuthorizedApplication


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
    has_other_data: bool = True


@contextmanager
def force_authentication_class(authentication_class):
    with override_settings(
        REST_FRAMEWORK=ChainMap(
            {'DEFAULT_AUTHENTICATION_CLASSES': [authentication_class]},
            settings.REST_FRAMEWORK,
        )
    ):
        with override_settings(
            OPENROSA_REST_FRAMEWORK=ChainMap(
                {'DEFAULT_AUTHENTICATION_CLASSES': [authentication_class]},
                settings.REST_FRAMEWORK,
            )
        ):
            yield


# don't use abstract classes since we fill in a lot of required methods with mixins
class BaseRateLimitedTestConfig(Protocol):
    boolean_configs: RateLimitedTestBooleanConfigs
    asset: Asset

    def assert_credential_failure(self, response): ...
    def assert_rate_limited(self, response): ...
    def assert_success(self, response, **kwargs): ...

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ) -> Response: ...


# Authentication classes that use passwords: basic, digest, https basic
class HttpsOnlyBasicAuthTestConfig(RestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        with force_authentication_class(
            'kobo.apps.openrosa.libs.authentication.HttpsOnlyBasicAuthentication'
        ):
            password = PASSWORD if valid_creds else f'{PASSWORD}bad'
            credentials = base64.b64encode(
                bytes(f'{username}:{password}', 'utf-8')
            ).decode()
            data = {'name': 'Hook', 'endpoint': 'http://external.service.local/'}
            if bad_data:
                del data['endpoint']
            return client.post(
                path=reverse('api_v2:hook-list', kwargs={'uid_asset': self.asset.uid}),
                data=data,
                HTTP_AUTHORIZATION=f'Basic {credentials}',
                REMOTE_ADDR=ip,
            )


class DigestAuthTestConfig(OpenRosaEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        user = User.objects.get(username=username)
        user_profile, _ = UserProfile.objects.get_or_create(user=user)
        client = DigestClient()
        client.set_authorization(username, password, method='Digest')
        return self.add_submission(ip=ip, client=client, bad_data=bad_data, headers={})


class BasicAuthTestConfig(OpenRosaEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        credentials = base64.b64encode(
            bytes(f'{username}:{password}', 'utf-8')
        ).decode()
        auth_header = {'HTTP_AUTHORIZATION': f'Basic {credentials}'}
        with force_authentication_class('kpi.authentication.BasicAuthentication'):
            return self.add_submission(
                ip=ip, client=client, bad_data=bad_data, headers=auth_header
            )


# Authentication endpoints that use passwords: authorizedApplication, oauth
class AuthorizedApplicationTestConfig(RestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(has_other_data=False)

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def request_with_rate_limited_credential(
        self,
        client,
        username,
        ip,
        valid_creds=True,
        **kwargs,
    ):
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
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
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        user = User.objects.get(username=username)
        grant_type = 'bad' if bad_data else Application.GRANT_PASSWORD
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
            'grant_type': grant_type,
        }
        return client.post(
            reverse('oauth2_provider:token'),
            data=request_data,
            **header,
            REMOTE_ADDR=ip,
        )


# Login flows. Templated or headless, with or without mfa
class TemplatedLoginTestConfig(TemplatedLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(
        headless=False, has_other_data=False
    )

    def assert_credential_failure(self, response):
        self.assert_failure(response, '__all__', 'username_password_mismatch')

    def assert_rate_limited(self, response):
        self.assert_failure(response, '__all__', 'too_many_login_attempts')

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, **kwargs
    ) -> Response:
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        return self.login_with_password(client, username, ip, password)


class HeadlessLoginTestConfig(HeadlessLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(
        requires_cleanup=True, has_other_data=False
    )

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'username_password_mismatch')

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, **kwargs
    ) -> Response:
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        return self.login_with_password(client, username, ip, password)


class HeadlessLoginWithMfaTestConfig(AllauthMfaMixin, HeadlessLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(
        requires_pre_login=True, mfa=True, has_other_data=False
    )
    url_name = 'headless:browser:mfa:authenticate'

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'incorrect_code')


class TemplatedLoginWithMfaTestConfig(AllauthMfaMixin, TemplatedLoginMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(
        requires_pre_login=True, mfa=True, headless=False, has_other_data=False
    )
    url_name = 'mfa_authenticate'

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'code', 'incorrect_code')

    def assert_rate_limited(self, response):
        self.assert_failure(response, 'code', 'too_many_login_attempts')


# additional flows that require credentials:
# adding emails, changing passwords, regenerating codes
class ChangePasswordTestConfig(ChangePasswordEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()


class ChangePasswordMfaUserTestConfig(ChangePasswordEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(mfa=True)


class AddEmailTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs()
    url = reverse('emailaddress-list')
    default_request_data = {'email': 'new@example.com'}
    bad_request_data = {'email': 'not_an_email'}


class AddEmailMfaUserTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(mfa=True)
    url = reverse('emailaddress-list')
    default_request_data = {'email': 'new@example.com'}
    bad_request_data = {'email': 'not_an_email'}


class RegenerateCodesTestConfig(KpiRestEndpointMixin):
    boolean_configs = RateLimitedTestBooleanConfigs(mfa=True, has_other_data=False)
    url = reverse('mfa-regenerate', args=['app'])
    mfa_code_key = 'code'


ALL_TEST_CONFIGS = [
    AuthorizedApplicationTestConfig,
    BasicAuthTestConfig,
    HttpsOnlyBasicAuthTestConfig,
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

from allauth.account.adapter import get_adapter
from django.conf import settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token

from kobo.apps.accounts.mfa.tests.utils import get_mfa_code_for_user
from kobo.apps.kobo_auth.shortcuts import User

PASSWORD = 'a-Sufficiently-Long-Passphrase-42'


def get_mfa_code(username, correct=True):
    mfa_code = get_mfa_code_for_user(User.objects.get(username=username))
    if not correct:
        mfa_code = str(int(mfa_code) + 1)
    return mfa_code


class RestEndpointMixin:
    def assert_rate_limited(self, response):
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    def assert_success(self, response, **kwargs):
        return response.status_code < 400


class AllauthMfaMixin:
    # for tests hitting /account/mfa_authenticate
    # or /api/v2/allauth/browser/v1/auth/2fa/authenticate
    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ):
        mfa_code = get_mfa_code(username, correct=use_correct_credential)
        request_kwargs = {
            'path': reverse(self.url_name),
            'data': {'code': mfa_code},
            'REMOTE_ADDR': ip,
        }
        if self.boolean_configs.headless:
            request_kwargs['content_type'] = 'application/json'
        return client.post(**request_kwargs)


class KpiRestEndpointMixin(RestEndpointMixin):
    # any non-allauth or oauth endpoint that validates credentials from the
    # request body
    url: str
    default_request_data: dict
    use_patch: bool = False
    mfa_code_key = 'mfa_code'

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        response_key = (
            self.mfa_code_key if self.boolean_configs.mfa else 'current_password'
        )
        response_value = response.json()[response_key]
        # sometimes errors get nested in lists, sometimes they dont, we dont really care
        if isinstance(response_value, list):
            response_value = response_value[0]
        if self.boolean_configs.mfa:
            assert 'invalid code' in response_value.lower()
        else:
            assert response_value == 'Incorrect current password.'

    def login_with_password(self, client, username, ip, password):
        client.force_login(User.objects.get(username=username))

    def request_with_rate_limited_credential(
        self, client, username, ip, use_correct_credential=True
    ):
        mfa = self.boolean_configs.mfa
        request_data = {
            **self.default_request_data,
            'current_password': (
                PASSWORD if (mfa or use_correct_credential) else f'{PASSWORD}bad'
            ),
        }
        if mfa:
            request_data[self.mfa_code_key] = get_mfa_code(
                username, correct=use_correct_credential
            )
        request_kwargs = {
            'path': self.url,
            'data': request_data,
            'content_type': 'application/json',
            'REMOTE_ADDR': ip,
        }
        user = User.objects.get(username=username)
        token, _ = Token.objects.get_or_create(user=user)
        request_kwargs['HTTP_AUTHORIZATION'] = f'Token {token.key}'
        if self.use_patch:
            return client.patch(**request_kwargs)
        return client.post(**request_kwargs)


class HeadlessLoginMixin(RestEndpointMixin):
    # for tests hitting /api/v2/allauth/browser/v1/auth/login
    def assert_failure(self, response, allauth_error_code):
        assert response.status_code == 400
        assert response.json()['errors'][0]['code'] == allauth_error_code

    def assert_rate_limited(self, response):
        self.assert_failure(response, 'too_many_login_attempts')

    def login_with_password(self, client, username, ip, password):
        return client.post(
            reverse('headless:browser:account:login'),
            data={'username': username, 'password': password},
            REMOTE_ADDR=ip,
            content_type='application/json',
        )


class TemplatedLoginMixin:
    # for tests hitting /account/login

    def assert_failure(self, response, field, allauth_error_code):
        form = response.context_data['form']
        assert not form.is_valid()
        errors = form.errors
        error_message = get_adapter().error_messages[allauth_error_code]
        assert errors[field] == [error_message]

    def assert_success(self, response, **kwargs):
        test_case = kwargs.pop('test_case')
        test_case.assertRedirects(
            response=response, expected_url=reverse(settings.LOGIN_REDIRECT_URL)
        )

    def login_with_password(self, client, username, ip, password):
        return client.post(
            reverse('kobo_login'),
            data={'login': username, 'password': password},
            REMOTE_ADDR=ip,
        )

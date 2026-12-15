import base64
import uuid
from collections import ChainMap
from contextlib import contextmanager

from allauth.account.models import EmailAddress
from allauth.core.internal.ratelimit import parse_duration
from constance.test import override_config
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token

from kobo.apps.accounts.constants import ALLAUTH_RATE_LIMIT_ERROR_CODE
from kobo.apps.accounts.mfa.tests.utils import get_mfa_code_for_user
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.xform_instance_parser import add_uuid_prefix
from kobo.apps.openrosa.apps.main.models import UserProfile
from kpi.constants import PERM_MANAGE_ASSET
from kpi.models import Asset

PASSWORD = 'a-Sufficiently-Long-Passphrase-42'
RATE_LIMIT_DURATION = '2m'


def get_mfa_code(username, correct=True):
    mfa_code = get_mfa_code_for_user(User.objects.get(username=username))
    if not correct:
        mfa_code = str(int(mfa_code) + 1)
    return mfa_code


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


class AllauthMfaMixin:
    # for tests hitting /api/v2/allauth/browser/v1/auth/2fa/authenticate
    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, **kwargs
    ):
        mfa_code = get_mfa_code(username, correct=valid_creds)
        request_kwargs = {
            'path': reverse(self.url_name),
            'data': {'code': mfa_code},
            'REMOTE_ADDR': ip,
        }
        if self.simple_configs.headless:
            request_kwargs['content_type'] = 'application/json'
        return client.post(**request_kwargs)


class RequiresAssetMixin:
    def setup_asset(self, u1, u2):
        self.asset = Asset.objects.create(
            owner=u1,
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
        self.asset.assign_perm(perm=PERM_MANAGE_ASSET, user_obj=u2)


class RestEndpointMixin:

    def assert_rate_limited(self, response):
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        rate_limit_as_float = parse_duration(RATE_LIMIT_DURATION)
        assert response.headers['Retry-After'] == '%d' % rate_limit_as_float

    def assert_success(self, response):
        assert response.status_code < 400


class HeadlessLoginMixin(RestEndpointMixin):
    # for tests hitting /api/v2/allauth/browser/v1/auth/login
    def assert_failure(self, response, allauth_error_code):
        assert response.status_code == 400
        assert response.json()['errors'][0]['code'] == allauth_error_code

    def assert_rate_limited(self, response):
        super().assert_rate_limited(response)
        assert response.json()['errors'][0]['code'] == ALLAUTH_RATE_LIMIT_ERROR_CODE

    def initialize_test(self, u1: User, u2: User):
        # verify users so a successful login returns 200 instead of 401
        EmailAddress.objects.create(
            user=u1, email=u1.email, primary=True, verified=True
        )
        EmailAddress.objects.create(
            user=u2, email=u2.email, primary=True, verified=True
        )

    def login_with_password(self, client, username, ip, password):
        return client.post(
            reverse('headless:browser:account:login'),
            data={'username': username, 'password': password},
            REMOTE_ADDR=ip,
            content_type='application/json',
        )


class KpiRestEndpointMixin(RestEndpointMixin):
    # any non-authentication endpoint that validates credentials from the
    # request body
    url: str
    default_request_data = {}
    use_patch: bool = False
    mfa_code_key = 'mfa_code'
    bad_request_data = {}

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        response_key = (
            self.mfa_code_key if self.simple_configs.mfa else 'current_password'
        )
        response_value = response.json()[response_key]
        # sometimes errors get nested in lists, sometimes they dont, we dont really care
        if isinstance(response_value, list):
            response_value = response_value[0]
        if self.simple_configs.mfa:
            assert 'invalid code' in response_value.lower()
        else:
            assert response_value == 'Incorrect current password.'

    def login_with_password(self, client, username, ip, password):
        client.force_login(User.objects.get(username=username))

    def make_request(self, client, user, ip, request_data):
        request_kwargs = {
            'path': self.url,
            'data': request_data,
            'content_type': 'application/json',
            'REMOTE_ADDR': ip,
        }
        token, _ = Token.objects.get_or_create(user=user)
        request_kwargs['HTTP_AUTHORIZATION'] = f'Token {token.key}'
        if self.use_patch:
            return client.patch(**request_kwargs)
        return client.post(**request_kwargs)

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        user = User.objects.get(username=username)
        base_data = self.bad_request_data if bad_data else self.default_request_data
        mfa = self.simple_configs.mfa
        request_data = {
            **base_data,
            'current_password': (
                PASSWORD if (mfa or valid_creds) else f'{PASSWORD}bad'
            ),
        }
        if mfa:
            request_data[self.mfa_code_key] = get_mfa_code(
                username, correct=valid_creds
            )
        return self.make_request(
            client=client, user=user, ip=ip, request_data=request_data
        )


class LegacyDownloadMixin(RequiresAssetMixin):
    def get_endpoint_kwargs(self, bad_data=False):
        return {}

    def initialize_test(self, u1: User, u2: User):
        self.setup_asset(u1, u2)
        # RestrictedAccessMiddleware returns 403 for authenticated users without
        # a UserProfile; create profiles so middleware passes through to the view.
        UserProfile.objects.get_or_create(user=u1)
        UserProfile.objects.get_or_create(user=u2)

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
            endpoint_kwargs = self.get_endpoint_kwargs(bad_data=bad_data)
            method = self.get_method()
            response = client.get(
                reverse(method, kwargs=endpoint_kwargs),
                HTTP_AUTHORIZATION=f'Basic {credentials}',
                REMOTE_ADDR=ip,
                data={'callback': 'whatever'},
                follow=True,
            )
            return response


class OpenRosaEndpointMixin(RestEndpointMixin, RequiresAssetMixin):
    def add_submission_via_post(self, ip, headers, client, bad_data=False):
        submission_dict = {
            'q1': 'a1',
            'meta': {'instanceID': add_uuid_prefix(str(uuid.uuid4()))},
            'formhub': {'uuid': self.asset.deployment.xform.uuid},
        }
        if bad_data:
            del submission_dict['meta']

        return client.post(
            reverse('submissions'),
            REMOTE_ADDR=ip,
            data={'submission': submission_dict},
            content_type='application/json',
            **headers,
        )

    def initialize_test(self, u1: User, u2: User):
        self.setup_asset(u1, u2)


class ChangePasswordEndpointMixin(KpiRestEndpointMixin):
    url = reverse('currentuser-detail')
    default_request_data = {'new_password': PASSWORD}
    bad_request_data = {'new_password': 'short'}
    use_patch = True

    @override_config(ENABLE_PASSWORD_MINIMUM_LENGTH_VALIDATION=True)
    @override_config(MINIMUM_PASSWORD_LENGTH=10)
    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        return super().request_with_rate_limited_credential(
            client, username, ip, valid_creds, bad_data
        )

    def reset_password(self, client, user, ip, password):
        request_data = {'new_password': password, 'current_password': PASSWORD}
        if self.simple_configs.mfa:
            request_data[self.mfa_code_key] = get_mfa_code(user.username)
        with TestCase.captureOnCommitCallbacks(execute=True):
            return self.make_request(
                client=client,
                user=user,
                ip=ip,
                request_data=request_data,
            )

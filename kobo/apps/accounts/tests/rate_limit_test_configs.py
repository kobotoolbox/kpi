import base64
import os
import uuid
from dataclasses import dataclass
from typing import Protocol

from django.core.files.base import ContentFile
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
    LegacyDownloadMixin,
    OpenRosaEndpointMixin,
    RequiresAssetMixin,
    RestEndpointMixin,
    force_authentication_class,
)
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.models import XForm
from kobo.apps.openrosa.apps.logger.views import download_jsonform, download_xlsform
from kobo.apps.openrosa.apps.main.models import UserProfile
from kobo.apps.openrosa.apps.viewer.models.export import Export
from kobo.apps.openrosa.apps.viewer.views import (
    briefcase_attachment_url,
    export_download,
)
from kobo.apps.openrosa.libs.utils.logger_tools import publish_xls_form
from kpi.models import Asset, AuthorizedApplication


@dataclass(frozen=True)
class RateLimitedTestSimpleConfigs:
    headless: bool = True
    requires_cleanup: bool = (
        False  # for endpoints that raise 409s if done twice in a row
    )
    requires_pre_login: bool = (
        False  # for mid-session endpoints that check password or mfa code
    )
    mfa: bool = False
    has_other_data: bool = True
    data_failure_code: int = 400


# don't use abstract classes since we fill in a lot of required methods with mixins
class BaseRateLimitedTestConfig(Protocol):
    simple_configs: RateLimitedTestSimpleConfigs
    asset: Asset

    def assert_credential_failure(self, response): ...
    def assert_rate_limited(self, response): ...
    def assert_success(self, response): ...
    def initialize_test(self, u1: User, u2: User): ...

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ) -> Response: ...


class BasicAuthTestConfig(OpenRosaEndpointMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs()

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
            return self.add_submission_via_post(
                ip=ip, client=client, bad_data=bad_data, headers=auth_header
            )


class DigestAuthTestConfig(OpenRosaEndpointMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def initialize_test(self, u1: User, u2: User):
        super().initialize_test(u1, u2)
        UserProfile.objects.create(user=u1)
        UserProfile.objects.create(user=u2)

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        client = DigestClient()
        client.set_authorization(username, password, method='Digest')
        return self.add_submission_via_post(
            ip=ip, client=client, bad_data=bad_data, headers={}
        )


class HttpsOnlyBasicAuthTestConfig(
    RestEndpointMixin, RequiresAssetMixin, BaseRateLimitedTestConfig
):
    simple_configs = RateLimitedTestSimpleConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def initialize_test(self, u1: User, u2: User):
        self.setup_asset(u1, u2)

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


# Authentication endpoints that use passwords: authorizedApplication, oauth
class AuthorizedApplicationTestConfig(RestEndpointMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs(has_other_data=False)

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def initialize_test(self, u1: User, u2: User):
        self.app: AuthorizedApplication = AuthorizedApplication(name='Auth app')
        self.app.save()

    def request_with_rate_limited_credential(
        self,
        client,
        username,
        ip,
        valid_creds=True,
        bad_data=False,
    ):
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        header = {'HTTP_AUTHORIZATION': f'Token {self.app.key}'}
        return client.post(
            reverse('authorized-application-authenticate-user'),
            REMOTE_ADDR=ip,
            **header,
            data={'username': username, 'password': password},
        )


class Oauth2TestConfig(RestEndpointMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs()

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        response_data = response.json()
        assert response_data['error'] == 'invalid_grant'
        assert response_data['error_description'] == 'Invalid credentials given.'

    def initialize_test(self, u1: User, u2: User):
        oauth_client, _ = Application.objects.get_or_create(
            authorization_grant_type=Application.GRANT_PASSWORD,
            user=u1,
            name='Test',
            client_type=Application.CLIENT_PUBLIC,
            client_secret='ClientSecret',
        )
        oauth_client_2, _ = Application.objects.get_or_create(
            authorization_grant_type=Application.GRANT_PASSWORD,
            user=u2,
            name='Test',
            client_type=Application.CLIENT_PUBLIC,
            client_secret='ClientSecret',
        )
        self.oauth_clients = {
            u1.username: oauth_client,
            u2.username: oauth_client_2,
        }

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ):
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        grant_type = 'bad' if bad_data else Application.GRANT_PASSWORD
        oauth_client = self.oauth_clients[username]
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


# Allauth flows (login, reauthentication)
class HeadlessLoginTestConfig(HeadlessLoginMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs(
        requires_cleanup=True, has_other_data=False
    )

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'username_password_mismatch')

    def request_with_rate_limited_credential(
        self, client, username, ip, valid_creds=True, bad_data=False
    ) -> Response:
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        return self.login_with_password(client, username, ip, password)


class HeadlessLoginWithMfaTestConfig(
    AllauthMfaMixin, HeadlessLoginMixin, BaseRateLimitedTestConfig
):
    simple_configs = RateLimitedTestSimpleConfigs(
        requires_pre_login=True, mfa=True, has_other_data=False
    )
    url_name = 'headless:browser:mfa:authenticate'

    def assert_credential_failure(self, response):
        self.assert_failure(response, 'incorrect_code')

class HeadlessReauthenticationTestConfig(BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs(requires_pre_login=True, has_other_data=False)

    def login_with_password(self, client, username, ip, password):
        return client.force_login(User.objects.get(username=username))
    def request_with_rate_limited_credential(self, client, username, ip, valid_creds=True,bad_data=False) -> Response:
        password = PASSWORD if valid_creds else f'{PASSWORD}bad'
        return client.post(
            path=reverse('headless:browser:account:reauthenticate'),
            data={'password': password},
            content_type='application/json',
        )
    def assert_credential_failure(self, response):
        assert response.status_code == 400
        assert response.json()['errors'][0]['password'] == 'Invalid password'
    def assert_rate_limited(self, response):
        breakpoint()
        assert response.status_code == 400
        assert response.json()['errors'][0]['code'] == 'Invalid password'
    def assert_success(self, response):
        assert response.status_code == 200


# additional flows that require credentials:
# adding emails, changing passwords
class AddEmailTestConfig(KpiRestEndpointMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs()
    url = reverse('emailaddress-list')
    default_request_data = {'email': 'new@example.com'}
    bad_request_data = {'email': 'not_an_email'}


class AddEmailWithMfaTestConfig(KpiRestEndpointMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs(mfa=True)
    url = reverse('emailaddress-list')
    default_request_data = {'email': 'new@example.com'}
    bad_request_data = {'email': 'not_an_email'}


class ChangePasswordTestConfig(ChangePasswordEndpointMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs()


class ChangePasswordWithMfaTestConfig(
    ChangePasswordEndpointMixin, BaseRateLimitedTestConfig
):
    simple_configs = RateLimitedTestSimpleConfigs(mfa=True)


# Endpoints that call helper_auth_helper directly (mostly legacy downloads)
# Note: legacy downloads never return 400s, only 404s or 403s
class BriefcaseAttachmentTestConfig(
    LegacyDownloadMixin, OpenRosaEndpointMixin, BaseRateLimitedTestConfig
):
    simple_configs = RateLimitedTestSimpleConfigs(data_failure_code=404)

    def get_endpoint_kwargs(self, bad_data=False):
        return {'att_uid': 'nonsense' if bad_data else self.attachment.uid}

    def get_method(self):
        return briefcase_attachment_url

    def initialize_test(self, u1: User, u2: User):
        super().initialize_test(u1, u2)
        user_profile, _ = UserProfile.objects.get_or_create(user=u1)
        user_profile, _ = UserProfile.objects.get_or_create(user=u2)
        submission_uuid = str(uuid.uuid4())
        submission = {
            'q1': 'yellow_rectangle.png',
            '_uuid': submission_uuid,
            '_attachments': [
                {
                    'id': 1,
                    'filename': 'yellow_rectangle.png',
                    'mimetype': 'image/png',
                    'question_xpath': 'q1',
                },
            ],
            '_submitted_by': self.asset.owner.username,
        }
        self.asset.deployment.mock_submissions([submission])
        self.attachment = self.asset.deployment.get_attachment(
            submission_id_or_uuid=submission_uuid,
            user=self.asset.owner,
            xpath='q1',
        )


class DownloadJsonTestConfig(LegacyDownloadMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs(data_failure_code=404)

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def get_endpoint_kwargs(self, bad_data=False):
        return {
            'username': self.asset.owner.username,
            'id_string': 'bad' if bad_data else self.asset.uid,
        }

    def get_method(self):
        return download_jsonform


class DownloadXlsTestConfig(LegacyDownloadMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs(data_failure_code=404)

    def assert_credential_failure(self, response):
        # redirects to browser login (ie '/' with an anonymous user)
        # cant use assertRedirect here because it actually redirects to '/#/..', which
        # is a browser-only route, so test the resolved route directly
        assert response.resolver_match.url_name == 'kpi-root'
        assert response._request.user.is_anonymous

    def get_endpoint_kwargs(self, bad_data=False):
        return {
            'username': self.asset.owner.username,
            'id_string': 'bad' if bad_data else self.asset.uid,
        }

    def get_method(self):
        return download_xlsform

    def initialize_test(self, u1: User, u2: User):
        super().initialize_test(u1, u2)
        path = os.path.join(os.path.dirname(__file__), 'fixtures', 'exp.xlsx')
        with open(path, 'rb') as f:
            xls_file = ContentFile(f.read(), name=f'{self.asset.uid}.xlsx')
        publish_xls_form(xls_file, self.asset.owner, id_string=self.asset.uid)


class ExportDownloadTestConfig(LegacyDownloadMixin, BaseRateLimitedTestConfig):
    simple_configs = RateLimitedTestSimpleConfigs(data_failure_code=404)

    def assert_credential_failure(self, response):
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def get_endpoint_kwargs(self, bad_data=False):
        return {
            'username': self.asset.owner.username,
            'id_string': 'bad' if bad_data else self.asset.uid,
            'export_type': Export.CSV_EXPORT,
            'filename': self.export.filename,
        }

    def get_method(self):
        return export_download

    def initialize_test(self, u1: User, u2: User):
        super().initialize_test(u1, u2)
        xform = XForm.objects.get(kpi_asset_uid=self.asset.uid)
        self.export, _ = Export.objects.get_or_create(
            xform=xform, filename='filename.csv'
        )


ALL_TEST_CONFIGS = [
    # AddEmailTestConfig,
    # AddEmailWithMfaTestConfig,
    # AuthorizedApplicationTestConfig,
    # BasicAuthTestConfig,
    # BriefcaseAttachmentTestConfig,
    # ChangePasswordTestConfig,
    # ChangePasswordWithMfaTestConfig,
    # DigestAuthTestConfig,
    # DownloadJsonTestConfig,
    # DownloadXlsTestConfig,
    # ExportDownloadTestConfig,
    # HeadlessLoginTestConfig,
    # HeadlessLoginWithMfaTestConfig,
    # HttpsOnlyBasicAuthTestConfig,
    # Oauth2TestConfig,
    HeadlessReauthenticationTestConfig,
]

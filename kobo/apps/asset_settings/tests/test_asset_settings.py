from django.test import TransactionTestCase
from django.urls import reverse
from rest_framework import status

from kobo.apps.asset_settings.models import UserAssetSettings
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.project_views.models.project_view import ProjectView
from kpi.constants import PERM_VIEW_ASSET
from kpi.models import Asset


# Plain TestCase runs each test inside an atomic() block, so a test that intentionally
# produces an IntegrityError inside a request, then tries to hit the db after the
# request is finished, produces TransactionManagementErrors
class AssetSettingsTestCase(TransactionTestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(username='test', password='test')
        self.asset = Asset.objects.create(owner=self.user, name='An Asset', content={})
        self.asset_settings = UserAssetSettings.objects.create(
            user=self.user,
            asset=self.asset,
            display_type='data-table',
            settings={'some': 'data'},
        )
        self.client.raise_request_exception = False
        self.client.force_login(self.user)

    def check_response(self, response, obj, expected_status=status.HTTP_200_OK):
        assert response.status_code == expected_status
        as_json = response.json()
        assert as_json['display_type'] == obj.display_type
        assert as_json['settings'] == obj.settings
        assert as_json['asset_uid'] == obj.asset.uid

    def make_request(
        self, user=None, asset=None, display_type='data-table', payload=None
    ):
        user = user or self.user
        current_user_pk = self.client.session.get('_auth_user_id')
        self.client.force_login(user)
        asset = asset or self.asset
        request_method = self.client.get if payload is None else self.client.put
        request_kwargs = {
            'path': reverse(
                'assetsettings-detail',
                kwargs={'uid_asset': asset.uid, 'display_type': display_type},
            ),
            'content_type': 'application/json',
        }
        if payload is not None:
            request_kwargs['data'] = payload
        response = request_method(**request_kwargs)
        self.client.logout()
        try:
            obj = UserAssetSettings.objects.get(
                user=user, asset=asset, display_type=display_type
            )
        except UserAssetSettings.DoesNotExist:
            obj = None
        if current_user_pk:
            self.client.force_login(User.objects.get(pk=current_user_pk))
        return response, obj

    def test_get_asset_setting(self):
        response, _ = self.make_request()
        self.check_response(response, self.asset_settings)

    def test_get_nonexistent_asset_setting_with_permission_creates_new(self):
        response, new_obj = self.make_request(display_type='new-type')
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)
        assert (
            UserAssetSettings.objects.filter(
                user=self.user, asset=self.asset, display_type='new-type'
            ).count()
            == 1
        )

    def test_get_404s_without_view_permission(self):
        u2 = User.objects.create_user(username='u2')
        self.client.raise_request_exception = False
        response, new_obj = self.make_request(user=u2)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert new_obj is None

    def test_update_asset_setting(self):
        response, _ = self.make_request(
            payload={'settings': {'something': 'different'}}
        )
        self.asset_settings.refresh_from_db()
        assert self.asset_settings.settings == {'something': 'different'}
        self.check_response(response, self.asset_settings)

    def test_create_asset_setting(self):
        response, new_obj = self.make_request(
            display_type='new-type', payload={'settings': {'something': 'new'}}
        )
        assert new_obj.display_type == 'new-type'
        assert new_obj.settings == {'something': 'new'}
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

    def test_cannot_change_display_type(self):
        old_type = self.asset_settings.display_type
        response, _ = self.make_request(payload={'settings': {}, 'display_type': 'new'})
        self.asset_settings.refresh_from_db()
        assert self.asset_settings.display_type == old_type

    def test_create_404s_without_view_permission(self):
        u2 = User.objects.create_user(username='u2')
        self.client.raise_request_exception = False
        response, new_obj = self.make_request(user=u2)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert new_obj is None

    def test_create_with_view_permission(self):
        u2 = User.objects.create_user(username='u2')
        self.asset.assign_perm(perm=PERM_VIEW_ASSET, user_obj=u2)
        response, new_obj = self.make_request(
            user=u2,
            display_type='new-type',
            payload={'settings': {'something': 'new'}},
        )
        assert new_obj.display_type == 'new-type'
        assert new_obj.settings == {'something': 'new'}
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

    def test_create_for_project_view_asset(self):
        u2 = User.objects.create_user(username='u2')
        self.asset.settings.update(
            {'country': [{'value': 'ZAF', 'label': 'South Africa'}]}
        )
        self.asset.save()
        pv = ProjectView.objects.create(
            name='Test', countries='ZAF, USA', permissions=[PERM_VIEW_ASSET]
        )
        pv.users.add(u2)
        response, new_obj = self.make_request(
            user=u2,
            display_type='new-type',
            payload={'settings': {'something': 'new'}},
        )
        assert new_obj.display_type == 'new-type'
        assert new_obj.settings == {'something': 'new'}
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

    def test_overly_long_display_type(self):
        response, _ = self.make_request(display_type='hello' * 100)
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json().get('display_type') is not None
        response, _ = self.make_request(
            display_type='hello' * 100, payload={'settings': {}}
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json().get('display_type') is not None

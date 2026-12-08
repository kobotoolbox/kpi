from django.urls import reverse
from rest_framework import status

from kobo.apps.asset_settings.models import UserAssetSettings
from kobo.apps.kobo_auth.shortcuts import User
from kpi.models import Asset
from kpi.tests.base_test_case import BaseTestCase


class AssetSettingsTestCase(BaseTestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(username='test', password='test')
        self.asset = Asset.objects.create(owner=self.user, name='An Asset', content={})
        self.asset_settings = UserAssetSettings.objects.create(
            user=self.user,
            asset=self.asset,
            display_type='data-table',
            display_settings={'some': 'data'},
        )
        self.client.force_login(self.user)

    def check_response(self, response, obj, expected_status=status.HTTP_200_OK):
        assert response.status_code == expected_status
        as_json = response.json()
        assert as_json['display_type'] == obj.display_type
        assert as_json['display_settings'] == obj.display_settings
        assert as_json['asset_uid'] == obj.asset.uid

    def create_via_post(
        self, user=None, asset=None, display_type='data-table', display_settings=None
    ):
        user = user or self.user
        current_user_pk = self.client.session.get('_auth_user_id')
        self.client.force_login(user)
        asset = asset or self.asset
        display_settings = display_settings or {}
        post_data = {
            'display_type': display_type,
            'display_settings': display_settings,
        }
        response = self.client.post(
            reverse('assetsettings-list', kwargs={'uid_asset': asset.uid}),
            data=post_data,
            format='json',
        )
        self.client.logout()
        try:
            new_obj = UserAssetSettings.objects.get(
                user=user, asset=asset, display_type=display_type
            )
        except UserAssetSettings.DoesNotExist:
            new_obj = None
        if current_user_pk:
            self.client.force_login(User.objects.get(pk=current_user_pk))
        return response, new_obj

    def test_get_asset_setting(self):
        response = self.client.get(
            reverse(
                'assetsettings-detail',
                kwargs={'display_type': 'data-table', 'uid_asset': self.asset.uid},
            )
        )
        self.check_response(response, self.asset_settings)

    def test_update_asset_setting(self):
        new_data = {'something': 'different'}
        response = self.client.patch(
            reverse(
                'assetsettings-detail',
                kwargs={'display_type': 'data-table', 'uid_asset': self.asset.uid},
            ),
            data={'display_settings': new_data},
            format='json',
        )
        self.asset_settings.refresh_from_db()
        assert self.asset_settings.display_settings == {'something': 'different'}
        self.check_response(response, self.asset_settings)

    def test_create_asset_setting(self):
        response, new_obj = self.create_via_post(
            display_type='new-type', display_settings={'something': 'new'}
        )
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

    def test_delete_asset_setting(self):
        UserAssetSettings.objects.create(
            user=self.user,
            asset=self.asset,
            display_type='new',
            display_settings={'some': 'thing'},
        )
        assert (
            UserAssetSettings.objects.filter(user=self.user, display_type='new').count()
            == 1
        )
        response = self.client.delete(
            reverse(
                'assetsettings-detail',
                kwargs={'display_type': 'new', 'uid_asset': self.asset.uid},
            )
        )
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert (
            UserAssetSettings.objects.filter(user=self.user, display_type='new').count()
            == 0
        )

    def test_cannot_change_display_type(self):
        old_type = self.asset_settings.display_type
        self.client.patch(
            reverse(
                'assetsettings-detail',
                kwargs={'display_type': 'data-table', 'uid_asset': self.asset.uid},
            ),
            data={'display_settings': {}, 'display_type': 'new'},
            format='json',
        )
        self.asset_settings.refresh_from_db()
        assert self.asset_settings.display_type == old_type

    def test_create_404s_without_view_permission(self):
        u2 = User.objects.create_user(username='u2')
        a2 = Asset.objects.create(owner=u2, name='New', content={})
        response, new_obj = self.create_via_post(user=self.user, asset=a2)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert new_obj is None

    def test_create_with_view_submission_permission(self):
        u2 = User.objects.create_user(username='u2')
        a2 = Asset.objects.create(owner=u2, name='New', content={})
        a2.assign_perm(perm='view_submissions', user_obj=self.user)
        response, new_obj = self.create_via_post(
            user=self.user,
            asset=a2,
            display_type='new-type',
            display_settings={'something': 'new'},
        )
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

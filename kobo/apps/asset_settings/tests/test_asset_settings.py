from django.test import TransactionTestCase
from django.urls import reverse
from rest_framework import status

from kobo.apps.asset_settings.models import UserAssetSettings
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.project_views.models.project_view import ProjectView
from kpi.constants import PERM_VIEW_ASSET
from kpi.models import Asset


# Plain TestCase runs each test inside an atomic() block, so a test that produces
# an IntegrityError inside a request then tries to hit the db after the
# request is finished produces TransactionManagementErrors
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

    def create_via_post(
        self, user=None, asset=None, display_type='data-table', settings=None
    ):
        user = user or self.user
        current_user_pk = self.client.session.get('_auth_user_id')
        self.client.force_login(user)
        asset = asset or self.asset
        settings = settings or {}
        post_data = {
            'display_type': display_type,
            'settings': settings,
        }
        response = self.client.post(
            reverse('assetsettings-list', kwargs={'uid_asset': asset.uid}),
            data=post_data,
            content_type='application/json',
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
            data={'settings': new_data},
            content_type='application/json',
        )
        self.asset_settings.refresh_from_db()
        assert self.asset_settings.settings == {'something': 'different'}
        self.check_response(response, self.asset_settings)

    def test_create_asset_setting(self):
        response, new_obj = self.create_via_post(
            display_type='new-type', settings={'something': 'new'}
        )
        assert new_obj.display_type == 'new-type'
        assert new_obj.settings == {'something': 'new'}
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

    def test_delete_asset_setting(self):
        UserAssetSettings.objects.create(
            user=self.user,
            asset=self.asset,
            display_type='new',
            settings={'some': 'thing'},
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
            data={'settings': {}, 'display_type': 'new'},
            content_type='application/json',
        )
        self.asset_settings.refresh_from_db()
        assert self.asset_settings.display_type == old_type

    def test_create_404s_without_view_permission(self):
        u2 = User.objects.create_user(username='u2')
        response, new_obj = self.create_via_post(user=u2)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert new_obj is None

    def test_create_with_view_permission(self):
        u2 = User.objects.create_user(username='u2')
        self.asset.assign_perm(perm=PERM_VIEW_ASSET, user_obj=u2)
        response, new_obj = self.create_via_post(
            user=u2,
            asset=self.asset,
            display_type='new-type',
            settings={'something': 'new'},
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
        response, new_obj = self.create_via_post(
            user=u2,
            display_type='new-type',
            settings={'something': 'new'},
        )
        assert new_obj.display_type == 'new-type'
        assert new_obj.settings == {'something': 'new'}
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

    def test_duplicate_asset_and_display_type(self):
        self.create_via_post(display_type='duplicate')
        response, _ = self.create_via_post(display_type='duplicate')
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        as_json = response.json()
        assert 'already exists' in as_json['__all__'][0]

    def test_display_type_must_be_alphanumeric(self):
        response, new_obj = self.create_via_post(display_type='bad/')
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert new_obj is None

from django.urls import reverse
from rest_framework import status

from kobo.apps.display_settings.models import UserDisplaySettings
from kobo.apps.kobo_auth.shortcuts import User
from kpi.tests.base_test_case import BaseTestCase


class DisplaySettingsTestCase(BaseTestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(username='test', password='test')
        self.display_settings = UserDisplaySettings.objects.create(
            user=self.user, display_type='data-table', display_settings={'some': 'data'}
        )
        self.client.force_login(self.user)

    def check_response(self, response, obj, expected_status=status.HTTP_200_OK):
        assert response.status_code == expected_status
        as_json = response.json()
        assert as_json['display_type'] == obj.display_type
        assert as_json['display_settings'] == obj.display_settings

    def test_get_display_setting(self):
        response = self.client.get(
            reverse('displaysettings-detail', kwargs={'display_type': 'data-table'})
        )
        self.check_response(response, self.display_settings)

    def test_update_display_setting(self):
        new_data = {'something': 'different'}
        response = self.client.patch(
            reverse('displaysettings-detail', kwargs={'display_type': 'data-table'}),
            data={'display_settings': new_data},
            format='json',
        )
        self.display_settings.refresh_from_db()
        assert self.display_settings.display_settings == {'something': 'different'}
        self.check_response(response, self.display_settings)

    def test_create_display_setting(self):
        new_data = {
            'display_type': 'new-type',
            'display_settings': {'something': 'new'},
        }
        response = self.client.post(
            reverse('displaysettings-list'), data=new_data, format='json'
        )
        new_obj = UserDisplaySettings.objects.get(
            user=self.user, display_type='new-type'
        )
        self.check_response(response, new_obj, expected_status=status.HTTP_201_CREATED)

    def test_delete_display_setting(self):
        UserDisplaySettings.objects.create(
            user=self.user, display_type='new', display_settings={'some': 'thing'}
        )
        assert (
            UserDisplaySettings.objects.filter(
                user=self.user, display_type='new'
            ).count()
            == 1
        )
        response = self.client.delete(
            reverse('displaysettings-detail', kwargs={'display_type': 'new'})
        )
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert (
            UserDisplaySettings.objects.filter(
                user=self.user, display_type='new'
            ).count()
            == 0
        )

    def test_cannot_change_display_type(self):
        old_type = self.display_settings.display_type
        self.client.patch(
            reverse('displaysettings-detail', kwargs={'display_type': 'data-table'}),
            data={'display_settings': {}, 'display_type': 'new'},
            format='json',
        )
        self.display_settings.refresh_from_db()
        assert self.display_settings.display_type == old_type

    def test_cannot_change_user(self):
        new_user = User.objects.create_user(username='new')
        self.client.patch(
            reverse('displaysettings-detail', kwargs={'display_type': 'data-table'}),
            data={'display_settings': {}, 'user': new_user.pk},
            format='json',
        )
        self.display_settings.refresh_from_db()
        assert self.display_settings.user == self.user

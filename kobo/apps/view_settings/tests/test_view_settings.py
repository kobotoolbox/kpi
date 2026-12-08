from django.test import TestCase, Client
from django.urls import reverse
from rest_framework import status

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.view_settings.models import UserViewSettings


class ViewSettingsTestCase(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(username='test', password='test')
        self.view_settings = UserViewSettings.objects.create(
            user=self.user,
            view_type='data-table',
            view_settings={'some': 'data'}
        )
        self.user_url = reverse('user-kpi-detail', kwargs={'username': self.user.username})
        self.client = Client()
        self.client.force_login(self.user)

    def test_get_view_setting(self):
        response = self.client.get(reverse('view-settings-detail', kwargs={'view_type': 'data-table'}))
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            'user': self.user_url,
            'view_type': 'data-table',
            'view_settings': {'some': 'data'}
        }
    def test_update_view_setting(self):
        new_data = {'something': 'different'}
        response = self.client.patch(reverse('view-settings-detail', kwargs={'view_type': 'data-table'}), data=new_data)
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            'user': self.user_url,
            'view_type': 'data-table',
            'view_settings': {'something': 'different'}
        }
    def test_create_view_setting(self):
            new_data = {'view_type':'new-type', 'view_settings': {'something': 'new'}}
            response = self.client.post(reverse('view-settings-list'),data=new_data)
            assert response.status_code == status.HTTP_201_CREATED
            assert response.json() == {
                'user': self.user_url,
                'view_type': 'data-table',
                'view_settings': {'something': 'different'}
            }

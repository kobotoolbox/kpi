from django.test import TestCase, Client
from django.urls import reverse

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
        self.client = Client()
        self.client.force_login(self.user)
    def test_get_view_setting(self):
        response = self.client.get(reverse('view-settings-detail', kwargs={'view_type': 'data-table'}))
        assert response.json() == {'view_settings': {'some': 'data'}}

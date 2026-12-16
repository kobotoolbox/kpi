from ddt import data, ddt
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from rest_framework import status

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.main.models import UserProfile

REPORT_URL_NAMES = (
    'continued_usage_report',
    'countries_report',
    'domains_report',
    'forms_by_submissions_count',
    'media_storage_report',
    'user_details_report',
    'user_statistics_report',
    'users_report',
)


@ddt
class SuperuserReportAccessTestCase(TestCase):
    """
    Only superusers get the reports. Anybody else who is signed in gets a 403,
    as sending them to log in can't help someone already signed in
    """

    def setUp(self):
        self.user = User.objects.create_user(username='someuser')
        self.superuser = User.objects.create_superuser(
            username='superuser', email='su@example.com'
        )
        # Without a validated password, `RestrictedAccessMiddleware` refuses
        # them first
        for user in (self.user, self.superuser):
            UserProfile.objects.create(user=user, validated_password=True)

    @data(*REPORT_URL_NAMES)
    def test_report_refuses_signed_in_user_who_is_not_superuser(self, url_name):
        self.client.force_login(self.user)

        response = self.client.get(reverse(f'superuser_stats:{url_name}'))

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert 'data-error-code="403"' in response.content.decode()

    @data(*REPORT_URL_NAMES)
    def test_report_sends_signed_out_user_to_log_in(self, url_name):
        url = reverse(f'superuser_stats:{url_name}')

        response = self.client.get(url)

        assert response.status_code == status.HTTP_302_FOUND
        assert response['Location'] == f'{settings.LOGIN_URL}?next={url}'

    def test_retrieve_report_lets_superuser_through(self):
        # A report that was never generated: past the check, the view says 404
        self.client.force_login(self.superuser)

        response = self.client.get(
            f"{reverse('superuser_stats:users_report')}missing.csv"
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_retrieve_report_refuses_signed_in_user_who_is_not_superuser(self):
        self.client.force_login(self.user)

        response = self.client.get(
            f"{reverse('superuser_stats:users_report')}missing.csv"
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert 'data-error-code="403"' in response.content.decode()

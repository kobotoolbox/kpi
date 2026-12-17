from django.test import SimpleTestCase
from django.urls import Resolver404, resolve

from kpi.utils.spectacular_processing import merge_allauth_headless_schema

HEADLESS_URL = '/api/v2/allauth/browser/v1'
UNUSED_HEADLESS_URLS = (
    '/api/v2/allauth/app/v1/auth/session',
    f'{HEADLESS_URL}/account/phone',
    f'{HEADLESS_URL}/auth/code/confirm',
    f'{HEADLESS_URL}/auth/email/verify/resend',
    f'{HEADLESS_URL}/auth/phone/verify',
    f'{HEADLESS_URL}/auth/phone/verify/resend',
    f'{HEADLESS_URL}/auth/provider/token',
    f'{HEADLESS_URL}/auth/sessions',
    f'{HEADLESS_URL}/config',
)


class UnusedHeadlessRoutesTestCase(SimpleTestCase):
    """
    allauth's headless routes that the frontend does not call are neither
    served nor documented
    """

    def test_unused_routes_are_not_documented(self):
        paths = merge_allauth_headless_schema(
            {'paths': {}}, generator=None, request=None, public=True
        )['paths']

        # The routes the frontend calls are still documented
        assert f'{HEADLESS_URL}/auth/login' in paths
        assert paths.keys().isdisjoint(UNUSED_HEADLESS_URLS)

    def test_unused_routes_are_not_served(self):
        for url in UNUSED_HEADLESS_URLS:
            with self.subTest(url=url), self.assertRaises(Resolver404):
                resolve(url)

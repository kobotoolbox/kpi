import multiprocessing
import os
from collections import defaultdict
from functools import partial
from unittest.mock import patch

import pytest
import requests
import simplejson as json
from constance.test import override_config
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.test.client import Client
from django.test.testcases import LiveServerTestCase
from django.test.utils import override_settings
from django.urls import reverse
from django_digest.test import DigestAuth
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import force_authenticate

from kobo.apps.data_collectors.models import DataCollector, DataCollectorGroup
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.api.tests.viewsets.test_abstract_viewset import (
    TestAbstractViewSet,
)
from kobo.apps.openrosa.apps.api.viewsets.xform_submission_api import XFormSubmissionApi
from kobo.apps.openrosa.apps.logger.models import Attachment
from kobo.apps.openrosa.apps.main import tests as main_tests
from kobo.apps.openrosa.apps.main.models import UserProfile
from kobo.apps.openrosa.libs.permissions import assign_perm
from kobo.apps.openrosa.libs.tests.mixins.request_mixin import RequestMixin
from kobo.apps.openrosa.libs.utils import logger_tools
from kobo.apps.openrosa.libs.utils.logger_tools import (
    OpenRosaResponseNotAllowed,
    OpenRosaTemporarilyUnavailable,
    check_submission_permissions,
)
from kobo.apps.organizations.constants import UsageType
from kpi.constants import PERM_ADD_SUBMISSIONS
from kpi.tests.utils.fuzzy_int import FuzzyInt


class TestXFormSubmissionApi(TestAbstractViewSet):
    def setUp(self):
        super().setUp()
        self.view = XFormSubmissionApi.as_view({'head': 'create', 'post': 'create'})
        self.publish_xls_form()

    def test_head_response(self):
        request = self.factory.head('/submission')
        response = self.view(request)
        self.assertEqual(response.status_code, 401)
        auth = DigestAuth('bob', 'bobbob')
        request = self.factory.head('/submission', **auth(request.META, response))
        response = self.view(request)
        self.validate_openrosa_head_response(response)

    def test_anonymous_submission_for_mixed_case_username(self):
        self.user.username = 'RW003765'
        self.user.save(update_fields=['username'])
        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])

        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json',
        )
        with open(path, 'rb') as f:
            data = json.loads(f.read())

        request = self.factory.post('/submission', data, format='json')
        request.user = AnonymousUser()
        response = self.view(request, username=self.user.username)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_query_counts(self):
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json')
        with open(path, 'rb') as f:
            data = json.loads(f.read())
            request = self.factory.post('/submission', data, format='json')
            response = self.view(request)

            # redo the request since it was consumed
            request = self.factory.post('/submission', data, format='json')
            auth = DigestAuth('bob', 'bobbob')
            request.META.update(auth(request.META, response))
            expected_queries = FuzzyInt(39, 45)
            # In stripe-enabled environments usage limit enforcement
            # requires additional queries
            # TODO: Constance adds three extra queries when checking
            # USAGE_LIMIT_ENFORCEMENT variable. But we use caching
            # so should find a way to keep that out of this count
            if settings.STRIPE_ENABLED:
                # But because of cache, sometimes goes down to 58
                expected_queries = FuzzyInt(57, 90)
            with self.assertNumQueries(expected_queries):
                self.view(request)

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    def test_over_limit_submission_rejection_anonymous(self):
        """
        Ensure submissions by an anonymous user are rejected if asset owner
        is over their storage or submission limit
        """
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json',
        )
        with open(path, 'rb') as f:
            self.xform.require_auth = False
            self.xform.save(update_fields=['require_auth'])
            data = json.loads(f.read())

            mock_balances = {
                UsageType.STORAGE_BYTES: None,
                UsageType.SUBMISSION: {
                    'exceeded': True,
                },
            }
            with patch(
                'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances',  # noqa: E501
                return_value=mock_balances,
            ):
                request = self.factory.post('/submission', data, format='json')
                request.user = AnonymousUser()
                response = self.view(request, username=self.user.username)
                self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)

            mock_balances = {
                UsageType.STORAGE_BYTES: {
                    'exceeded': True,
                },
                UsageType.SUBMISSION: None,
            }
            with patch(
                'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances',  # noqa: E501
                return_value=mock_balances,
            ):
                request = self.factory.post('/submission', data, format='json')
                request.user = AnonymousUser()
                response = self.view(request, username=self.user.username)
                self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    @patch(
        'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances'  # noqa: E501
    )
    def test_over_limit_submission_rejection_authenticated(self, mock_usage):
        """
        Ensure submissions by an authenticated user are rejected if asset owner
        is over their storage or submission limit and that check_exceeded_limits
        is run.
        """
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json',
        )
        with open(path, 'rb') as f:
            data = json.loads(f.read())
            request = self.factory.post('/submission', data, format='json')
            response = self.view(request)
            self.assertEqual(response.status_code, 401)

            mock_balances = {
                UsageType.STORAGE_BYTES: None,
                UsageType.SUBMISSION: {
                    'exceeded': True,
                },
            }
            mock_usage.return_value = mock_balances
            with patch(
                'kobo.apps.openrosa.libs.utils.logger_tools.check_exceeded_limits',
                return_value={},
            ) as patched:
                request = self.factory.post('/submission', data, format='json')
                auth = DigestAuth('bob', 'bobbob')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                patched.assert_called_once_with(
                    self.user, [UsageType.SUBMISSION, UsageType.STORAGE_BYTES]
                )
                self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)

            mock_balances = {
                UsageType.STORAGE_BYTES: {
                    'exceeded': True,
                },
                UsageType.SUBMISSION: None,
            }
            mock_usage.return_value = mock_balances
            with patch(
                'kobo.apps.openrosa.libs.utils.logger_tools.check_exceeded_limits',
                return_value={},
            ) as patched:
                request = self.factory.post('/submission', data, format='json')
                response = self.view(request)
                self.assertEqual(response.status_code, 401)
                request = self.factory.post('/submission', data, format='json')
                auth = DigestAuth('bob', 'bobbob')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                patched.assert_called_once_with(
                    self.user, [UsageType.SUBMISSION, UsageType.STORAGE_BYTES]
                )
                self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    @patch(
        'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances'  # noqa: E501
    )
    @patch('kobo.apps.stripe.utils.limit_enforcement._get_usage_balances')
    def test_over_limit_rejection_counts_on_fresh_usage(
        self, mock_fresh_usage, mock_cached_usage
    ):
        """
        Ensure a rejected submission records exceeded-limit counters from fresh
        usage, not from the cached balances that triggered the rejection
        """
        from kobo.apps.stripe.models import ExceededLimitCounter

        mock_cached_usage.return_value = {
            UsageType.STORAGE_BYTES: {'exceeded': True},
            UsageType.SUBMISSION: None,
        }
        # e.g. the owner deleted attachments after the balances were cached
        mock_fresh_usage.return_value = {
            UsageType.STORAGE_BYTES: {'exceeded': False},
            UsageType.SUBMISSION: None,
        }
        for usage_type in (UsageType.SUBMISSION, UsageType.STORAGE_BYTES):
            cache.delete(f'{self.user.id}_checked_exceeded_{usage_type}_limit')
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json',
        )
        with open(path, 'rb') as f:
            data = json.loads(f.read())

        request = self.factory.post('/submission', data, format='json')
        response = self.view(request)
        self.assertEqual(response.status_code, 401)
        request = self.factory.post('/submission', data, format='json')
        auth = DigestAuth('bob', 'bobbob')
        request.META.update(auth(request.META, response))
        response = self.view(request, username=self.user.username)

        self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)
        mock_fresh_usage.assert_called_once()
        assert not ExceededLimitCounter.objects.exists()

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    def test_disable_limit_enforcement(self):
        """
        Ensure submissions by an authenticated user are rejected if asset owner
        is over their storage or submission limit
        """
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json',
        )
        with open(path, 'rb') as f:
            data = json.loads(f.read())
            request = self.factory.post('/submission', data, format='json')
            response = self.view(request)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

            mock_balances = {
                UsageType.STORAGE_BYTES: {
                    'exceeded': True,
                },
                UsageType.SUBMISSION: {
                    'exceeded': True,
                },
            }
            with override_config(USAGE_LIMIT_ENFORCEMENT=False):
                with patch(
                    'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances',  # noqa: E501
                    return_value=mock_balances,
                ):
                    request = self.factory.post('/submission', data, format='json')
                    auth = DigestAuth('bob', 'bobbob')
                    request.META.update(auth(request.META, response))
                    response = self.view(request, username=self.user.username)
                    self.assertEqual(response.status_code, status.HTTP_201_CREATED)

            with patch(
                'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances',  # noqa: E501
                return_value=mock_balances,
            ):
                request = self.factory.post('/submission', data, format='json')
                response = self.view(request)
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
                request = self.factory.post('/submission', data, format='json')
                auth = DigestAuth('bob', 'bobbob')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                self.assertEqual(response.status_code, status.HTTP_402_PAYMENT_REQUIRED)

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    @override_settings(
        CACHES={'default': {'BACKEND': 'django.core.cache.backends.dummy.DummyCache'}}
    )
    @override_config(USAGE_LIMIT_ENFORCEMENT=False)
    def test_service_calculator_call_once_per_submission(self):
        """
        Ensure we don't call the ServiceUsageCalculator more than once per request
        """

        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])
        client = Client()
        client.login(username='bob', password='bobbob')

        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            s,
            media_file,
        )
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(
                f,
                'media_file',
                media_file,
                'image/jpg',
                os.path.getsize(path),
                None,
            )
            submission_path = os.path.join(
                self.main_directory,
                'fixtures',
                'transportation',
                'instances',
                s,
                s + '.xml',
            )
            with patch(
                'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances'  # noqa: E501
            ) as patched_balances:
                with open(submission_path) as sf:
                    data = {'xml_submission_file': sf, 'media_file': f}
                    response = client.post('/bob/submission', data)
                    assert response.status_code == status.HTTP_201_CREATED
                    patched_balances.assert_called_once()

    def test_post_submission_anonymous(self):

        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])

        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            s,
            media_file,
        )
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(
                f,
                'media_file',
                media_file,
                'image/jpg',
                os.path.getsize(path),
                None,
            )
            submission_path = os.path.join(
                self.main_directory,
                'fixtures',
                'transportation',
                'instances',
                s,
                s + '.xml',
            )
            with open(submission_path) as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post(
                    f'/{self.user.username}/submission', data
                )
                request.user = AnonymousUser()

                response = self.view(request, username=self.user.username)
                self.assertContains(
                    response, 'Successful submission', status_code=201
                )
                self.assertTrue(response.has_header('X-OpenRosa-Version'))
                self.assertTrue(
                    response.has_header('X-OpenRosa-Accept-Content-Length')
                )
                self.assertTrue(response.has_header('Date'))
                self.assertEqual(
                    response['Content-Type'], 'text/xml; charset=utf-8'
                )
                self.assertEqual(
                    response['Location'],
                    f'http://testserver/{self.user.username}/submission',
                )

    def test_post_attachments_with_invisible_characters_persist(self):

        path = os.path.join(
            settings.OPENROSA_APP_DIR,
            'apps',
            'main',
            'tests',
            'fixtures',
            'transportation',
            'transportation_with_attachment.xls',
        )
        self.publish_xls_form(path=path)

        xml_path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            'transport_with_attachment',
            'transport_with_attachment_w_invisible_characters.xml',
        )
        media_file_path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            'transport_with_attachment',
            'test narrow.png',
        )

        with open(media_file_path, 'rb') as media_file:
            self._make_submission(xml_path, media_file=media_file)

        self.client.force_login(self.user)

        att = Attachment.objects.get(
            instance__root_uuid='3105b549-0f4e-4f3c-9eb2-470f25febf86'
        )
        assert att.media_file_basename == 'test narrow.png'

    def test_post_submission_authenticated(self):
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(self.main_directory, 'fixtures',
                            'transportation', 'instances', s, media_file)
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(f, 'media_file', media_file, 'image/jpg',
                                     os.path.getsize(path), None)

            submission_path = os.path.join(
                self.main_directory, 'fixtures',
                'transportation', 'instances', s, s + '.xml')

            with open(submission_path, 'rb') as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post('/submission', data)
                response = self.view(request)
                self.assertEqual(response.status_code, 401)

                # rewind the file and redo the request since they were
                # consumed
                sf.seek(0)
                f.seek(0)
                request = self.factory.post('/submission', data)
                auth = DigestAuth('bob', 'bobbob')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                self.assertContains(response, 'Successful submission',
                                    status_code=201)
                self.assertTrue(response.has_header('X-OpenRosa-Version'))
                self.assertTrue(
                    response.has_header('X-OpenRosa-Accept-Content-Length'))
                self.assertTrue(response.has_header('Date'))
                self.assertEqual(response['Content-Type'],
                                 'text/xml; charset=utf-8')
                self.assertEqual(response['Location'],
                                 'http://testserver/submission')

    def test_post_submission_with_long_filename(self):
        # KoboCollect names `xml_submission_file` after the form title, so a
        # long title produces a long filename. It used to overflow the parser's
        # base64-encoded filename past Django's 255-char cap on `file.name`,
        # corrupting it and raising during decode -> HTTP 500 (DEV-1856).
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        media_path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            s,
            media_file,
        )
        long_filename = 'a' * 220 + '.xml'
        with open(media_path, 'rb') as mf:
            mf = InMemoryUploadedFile(
                mf,
                'media_file',
                media_file,
                'image/jpg',
                os.path.getsize(media_path),
                None,
            )

            submission_path = os.path.join(
                self.main_directory,
                'fixtures',
                'transportation',
                'instances',
                s,
                s + '.xml',
            )

            with open(submission_path, 'rb') as sf:
                xml_file = InMemoryUploadedFile(
                    sf,
                    'xml_submission_file',
                    long_filename,
                    'text/xml',
                    os.path.getsize(submission_path),
                    None,
                )
                data = {'xml_submission_file': xml_file, 'media_file': mf}
                request = self.factory.post('/submission', data)
                response = self.view(request)
                self.assertEqual(response.status_code, 401)

                sf.seek(0)
                mf.seek(0)
                request = self.factory.post('/submission', data)
                auth = DigestAuth('bob', 'bobbob')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                self.assertContains(response, 'Successful submission', status_code=201)

    def test_post_submission_uuid_other_user_username_not_provided(self):
        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        self._create_user_profile(alice_data)
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(self.main_directory, 'fixtures',
                            'transportation', 'instances', s, media_file)
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(f, 'media_file', media_file, 'image/jpg',
                                     os.path.getsize(path), None)
            path = os.path.join(
                self.main_directory, 'fixtures',
                'transportation', 'instances', s, s + '.xml')
            path = self._add_uuid_to_submission_xml(path, self.xform)

            with open(path, 'rb') as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post('/submission', data)
                response = self.view(request)
                self.assertEqual(response.status_code, 401)

                # rewind the file and redo the request since they were
                # consumed
                sf.seek(0)
                request = self.factory.post('/submission', data)
                auth = DigestAuth('alice', 'alicealice')
                request.META.update(auth(request.META, response))
                response = self.view(request)
                self.assertEqual(response.status_code, 403)

    def test_post_submission_authenticated_json(self):
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json')
        with open(path, 'rb') as f:
            data = json.loads(f.read())
            request = self.factory.post('/submission', data, format='json')
            response = self.view(request)
            self.assertEqual(response.status_code, 401)

            # redo the request since it were consumed
            request = self.factory.post('/submission', data, format='json')
            auth = DigestAuth('bob', 'bobbob')
            request.META.update(auth(request.META, response))

            response = self.view(request)
            self.assertContains(response, 'Successful submission',
                                status_code=201)
            self.assertTrue(response.has_header('X-OpenRosa-Version'))
            self.assertTrue(
                response.has_header('X-OpenRosa-Accept-Content-Length'))
            self.assertTrue(response.has_header('Date'))
            self.assertEqual(response['Content-Type'],
                             'application/json')
            self.assertEqual(response['Location'],
                             'http://testserver/submission')

    def test_post_submission_authenticated_bad_json(self):
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission_bad.json')
        with open(path) as f:
            data = json.loads(f.read())
            request = self.factory.post('/submission', data, format='json')
            response = self.view(request)
            self.assertEqual(response.status_code, 401)

            request = self.factory.post('/submission', data, format='json')
            auth = DigestAuth('bob', 'bobbob')
            request.META.update(auth(request.META, response))
            response = self.view(request)
            rendered_response = response.render()
            self.assertTrue('error' in rendered_response.data)
            self.assertTrue(
                rendered_response.data['error'].startswith(
                    'Instance ID is required'
                )
            )
            self.assertTrue(rendered_response.status_code == 400)
            self.assertTrue(rendered_response.has_header('X-OpenRosa-Version'))
            self.assertTrue(
                rendered_response.has_header('X-OpenRosa-Accept-Content-Length'))
            self.assertTrue(rendered_response.has_header('Date'))
            self.assertEqual(rendered_response['Content-Type'],
                             'application/json')
            self.assertEqual(rendered_response['Location'],
                             'http://testserver/submission')

    def test_post_submission_require_auth(self):
        count = Attachment.objects.count()
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(self.main_directory, 'fixtures',
                            'transportation', 'instances', s, media_file)
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(f, 'media_file', media_file, 'image/jpg',
                                     os.path.getsize(path), None)
            submission_path = os.path.join(
                self.main_directory, 'fixtures',
                'transportation', 'instances', s, s + '.xml')

            with open(submission_path) as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post('/submission', data)
                response = self.view(request)
                self.assertEqual(response.status_code, 401)
                response = self.view(request, username=self.user.username)
                self.assertEqual(response.status_code, 401)

                # rewind the file and redo the request since they were
                # consumed
                sf.seek(0)
                request = self.factory.post('/submission', data)
                auth = DigestAuth('bob', 'bobbob')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                self.assertContains(response, 'Successful submission',
                                    status_code=201)
                self.assertEqual(count + 1, Attachment.objects.count())
                self.assertTrue(response.has_header('X-OpenRosa-Version'))
                self.assertTrue(
                    response.has_header('X-OpenRosa-Accept-Content-Length'))
                self.assertTrue(response.has_header('Date'))
                self.assertEqual(response['Content-Type'],
                                 'text/xml; charset=utf-8')
                self.assertEqual(response['Location'],
                                 'http://testserver/submission')

    def test_post_submission_require_auth_anonymous_user(self):
        count = Attachment.objects.count()
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(self.main_directory, 'fixtures',
                            'transportation', 'instances', s, media_file)
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(f, 'media_file', media_file, 'image/jpg',
                                     os.path.getsize(path), None)
            submission_path = os.path.join(
                self.main_directory, 'fixtures',
                'transportation', 'instances', s, s + '.xml')
            with open(submission_path) as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post('/submission', data)
                response = self.view(request)
                self.assertEqual(response.status_code, 401)
                response = self.view(request, username=self.user.username)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(count, Attachment.objects.count())

    def test_post_submission_require_auth_other_user(self):

        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        self._create_user_profile(alice_data)

        count = Attachment.objects.count()
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(self.main_directory, 'fixtures',
                            'transportation', 'instances', s, media_file)
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(f, 'media_file', media_file, 'image/jpg',
                                     os.path.getsize(path), None)
            submission_path = os.path.join(
                self.main_directory, 'fixtures',
                'transportation', 'instances', s, s + '.xml')
            with open(submission_path) as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post('/submission', data)
                response = self.view(request)
                self.assertEqual(response.status_code, 401)
                response = self.view(request, username=self.user.username)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(count, Attachment.objects.count())

                # rewind the file and redo the request since they were
                # consumed
                sf.seek(0)
                request = self.factory.post('/submission', data)
                auth = DigestAuth('alice', 'alicealice')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                self.assertContains(response, 'Access denied', status_code=403)

    def test_post_submission_require_auth_data_entry_role(self):

        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        alice_profile = self._create_user_profile(alice_data)

        assign_perm(PERM_ADD_SUBMISSIONS, alice_profile.user, self.xform.asset)

        count = Attachment.objects.count()
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(self.main_directory, 'fixtures',
                            'transportation', 'instances', s, media_file)
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(f, 'media_file', media_file, 'image/jpg',
                                     os.path.getsize(path), None)
            submission_path = os.path.join(
                self.main_directory, 'fixtures',
                'transportation', 'instances', s, s + '.xml')
            with open(submission_path) as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post('/submission', data)
                response = self.view(request)
                self.assertEqual(response.status_code, 401)
                response = self.view(request, username=self.user.username)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(count, Attachment.objects.count())

                # rewind the file and redo the request since they were
                # consumed
                sf.seek(0)
                request = self.factory.post('/submission', data)
                auth = DigestAuth('alice', 'alicealice')
                request.META.update(auth(request.META, response))
                response = self.view(request, username=self.user.username)
                self.assertContains(response, 'Successful submission',
                                    status_code=201)

    def test_post_submission_json_without_submission_key(self):
        data = {'id': 'transportation_2011_07_25'}
        request = self.factory.post('/submission', data, format='json')
        response = self.view(request)
        self.assertEqual(response.status_code, 401)

        # redo the request since it's been consumed
        request = self.factory.post('/submission', data, format='json')
        auth = DigestAuth('bob', 'bobbob')
        request.META.update(auth(request.META, response))
        response = self.view(request)
        self.assertContains(response, 'No submission key provided.', status_code=400)

    def test_submission_account_inactive(self):
        """
        Verify that submissions are blocked when the owning user has
        `is_active = False`
        """
        self.xform.user.is_active = False
        self.xform.user.save()

        # No need auth for this test
        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])

        s = self.surveys[0]
        username = self.user.username
        submission_path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            s,
            s + '.xml',
        )
        with open(submission_path) as sf:
            request = self.factory.post(
                f'/{username}/submission', {'xml_submission_file': sf}
            )
            request.user = AnonymousUser()

            # Ensure that submissions are not accepted since the owning user is
            # inactive
            response = self.view(request, username=username)
            self.assertEqual(
                response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED
            )
            self.assertTrue(isinstance(response, OpenRosaResponseNotAllowed))

    def test_submission_blocking_flag(self):
        # Ensure that 'submissions_suspended' flag on user profile and
        # `pending_transfer` flag on xform block submissions
        self.xform.user.profile.submissions_suspended = True
        self.xform.user.profile.save()

        # No need auth for this test
        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])

        s = self.surveys[0]
        username = self.user.username
        media_file = '1335783522563.jpg'
        path = os.path.join(self.main_directory, 'fixtures',
                            'transportation', 'instances', s, media_file)

        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(f, 'media_file', media_file, 'image/jpg',
                                     os.path.getsize(path), None)
            submission_path = os.path.join(
                self.main_directory, 'fixtures',
                'transportation', 'instances', s, s + '.xml')
            with open(submission_path) as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                request = self.factory.post(
                    f'/{username}/submission', data
                )
                request.user = AnonymousUser()
                response = self.view(request, username=username)

                # check to make sure the `submission_suspended` flag stops the submission
                self.assertEqual(
                    response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE
                )
                self.assertTrue(
                    isinstance(response, OpenRosaTemporarilyUnavailable)
                )

                # Files have been read during previous request, bring back
                # their pointer position to zero to submit again.
                sf.seek(0)
                f.seek(0)

                # check that users can submit data again when flag is removed
                self.xform.user.profile.submissions_suspended = False
                self.xform.user.profile.save()
                self.xform.pending_transfer = True
                self.xform.save()

                request = self.factory.post(
                    f'/{username}/submission', data
                )
                response = self.view(request, username=username)
                self.assertEqual(
                    response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE
                )

                self.xform.pending_transfer = False
                self.xform.save()

                sf.seek(0)
                f.seek(0)

                request = self.factory.post(
                    f'/{username}/submission', data
                )
                response = self.view(request, username=username)
                self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_submission_customizable_confirmation_message(self):
        s = 'transport_with_custom_attribute'
        media_file = '1335783522563.jpg'
        xml_files = [
            'transport_with_custom_attribute_01',
            'transport_with_custom_attribute_02',
            'transport_with_no_custom_attribute'
        ]

        path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            s,
            media_file,
        )
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(
                f,
                'media_file',
                media_file,
                'image/jpg',
                os.path.getsize(path),
                None,
            )
            for xml_file in xml_files:
                submission_path = os.path.join(
                    self.main_directory,
                    'fixtures',
                    'transportation',
                    'instances',
                    s,
                    xml_file + '.xml',
                )
                with open(submission_path) as sf:
                    data = {'xml_submission_file': sf, 'media_file': f}
                    request = self.factory.post('/submission', data)
                    response = self.view(request)
                    self.assertEqual(response.status_code, 401)

                    # rewind the file and redo the request since they were
                    # consumed
                    sf.seek(0)
                    f.seek(0)
                    request = self.factory.post('/submission', data)
                    auth = DigestAuth('bob', 'bobbob')
                    request.META.update(auth(request.META, response))
                    response = self.view(request, username=self.user.username)
                    if xml_file == 'transport_with_custom_attribute_01':
                        self.assertContains(
                            response, 'Custom submit message', status_code=201
                        )
                    elif xml_file == 'transport_with_custom_attribute_02':
                        self.assertContains(
                            response, 'Successful submission.', status_code=201
                        )
                    elif xml_file == (
                        'transport_with_custom_attribute_and_different_root'
                    ):
                        self.assertContains(
                            response, 'Custom submit message', status_code=201
                        )
                    else:
                        self.assertContains(
                            response, 'Successful submission.', status_code=201
                        )

    @patch('kobo.apps.data_collectors.signals.set_data_collector_enketo_links')
    def test_submission_data_collector(self, _):
        dcg = DataCollectorGroup.objects.create(name='DCG')
        dcg.assets.add(self.xform.asset)
        dc = DataCollector.objects.create(name='DC', group=dcg)
        count = Attachment.objects.count()
        s = self.surveys[0]
        media_file = '1335783522563.jpg'
        path = os.path.join(
            self.main_directory,
            'fixtures',
            'transportation',
            'instances',
            s,
            media_file,
        )
        with open(path, 'rb') as f:
            f = InMemoryUploadedFile(
                f, 'media_file', media_file, 'image/jpg', os.path.getsize(path), None
            )
            submission_path = os.path.join(
                self.main_directory,
                'fixtures',
                'transportation',
                'instances',
                s,
                s + '.xml',
            )
            f = InMemoryUploadedFile(
                f, 'media_file', media_file, 'image/jpg', os.path.getsize(path), None
            )
            submission_path = self._add_uuid_to_submission_xml(
                submission_path, self.xform
            )

            with open(submission_path) as sf:
                data = {'xml_submission_file': sf, 'media_file': f}
                url = reverse('submissions', kwargs={'token': dc.token})
                response = self.client.post(url, data=data)
                self.assertContains(response, 'Successful submission', status_code=201)
                self.assertEqual(count + 1, Attachment.objects.count())
                self.assertTrue(response.has_header('X-OpenRosa-Version'))
                self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
                self.assertTrue(response.has_header('Date'))
                self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')
                self.assertEqual(
                    response['Location'],
                    f'http://testserver/collector/{dc.token}/submission',
                )

    def test_digest_auth_allows_submission_on_username_endpoint(self):
        """
        Test that Digest authentication works correctly on the
        `/<username>/submission` endpoint when the xform requires auth
        """
        username = self.user.username

        # Ensure that POST to `/<username>/submission` fails without auth
        request = self.factory.post(f'/{username}/submission')
        response = self.view(request, username=username)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        # Ensure that POST to `/<username>/submission` with Digest auth
        s = self.surveys[0]
        submission_path = os.path.join(
            self.main_directory, 'fixtures',
            'transportation', 'instances', s, s + '.xml'
        )
        with open(submission_path) as sf:
            request = self.factory.post(f'/{username}/submission', data={})
            response = self.view(request, username=username)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

            data = {'xml_submission_file': sf}

            request = self.factory.post(f'/{username}/submission', data)
            auth = DigestAuth('bob', 'bobbob')
            request.META.update(auth(request.META, response))

            response = self.view(request, username=username)
            self.assertContains(
                response, 'Successful submission', status_code=status.HTTP_201_CREATED
            )

    def test_head_and_post_behavior_for_username_endpoint(self):
        """
        Test that HEAD requests to `/<username>/submission` return 204 and that
        anonymous POSTs work when the xform does not require auth.

        KoboCollect performs an initial HEAD probe to confirm the endpoint is
        reachable. This HEAD request must return 204. After that, an anonymous
        POST containing the XML payload should succeed with a 201 response.
        """
        username = self.user.username
        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])

        # HEAD request to `/<username>/submission` must return 204
        head_req = self.factory.head(f'/{username}/submission')
        head_resp = self.view(head_req, username=username)
        self.assertEqual(head_resp.status_code, status.HTTP_204_NO_CONTENT)

        # Anonymous POST with actual xml payload must succeed
        s = self.surveys[0]
        submission_path = os.path.join(
            self.main_directory, 'fixtures',
            'transportation', 'instances', s, s + '.xml'
        )
        with open(submission_path, 'rb') as sf:
            data = {'xml_submission_file': sf}
            request = self.factory.post(f'/{username}/submission', data)
            request.user = AnonymousUser()
            response = self.view(request, username=username)
            self.assertContains(
                response, 'Successful submission', status_code=201
            )


class ConcurrentSubmissionTestCase(RequestMixin, LiveServerTestCase):
    """
    Inherit from LiveServerTestCase to be able to test concurrent requests
    to submission endpoint in different transactions (and different processes).
    Otherwise, DB is populated only on the first request but still empty on
    subsequent ones.
    """

    def setUp(self):
        self.user = User.objects.create_user(
            username='bob', password='bob', email='bob@columbia.edu'
        )
        self.token, _ = Token.objects.get_or_create(user=self.user)
        UserProfile.objects.get_or_create(user=self.user)

    def publish_xls_form(self):
        path = os.path.join(
            settings.OPENROSA_APP_DIR,
            'apps',
            'main',
            'tests',
            'fixtures',
            'transportation',
            'transportation.xls',
        )

        with open(path, 'rb') as f:
            xls_file = ContentFile(f.read(), name='transportation.xls')

        self.xform = logger_tools.publish_xls_form(xls_file, self.user)

    # FIXME Find a way to avoid constance db calls interfering with
    # `get_instance_lock()`. Currently, we set STRIPE_ENABLED to false here
    # to avoid constance being called at all in `create_instance()``
    @override_settings(STRIPE_ENABLED=False)
    @pytest.mark.skipif(
        settings.SKIP_TESTS_WITH_CONCURRENCY,
        reason='GitLab does not seem to support multi-processes'
    )
    def test_post_concurrent_same_submissions(self):
        DUPLICATE_SUBMISSIONS_COUNT = 2  # noqa

        self.publish_xls_form()
        username = 'bob'
        survey = 'transport_2011-07-25_19-05-49'
        results = defaultdict(int)

        with multiprocessing.Pool() as pool:
            for result in pool.map(
                partial(
                    submit_data,
                    live_server_url=self.live_server_url,
                    survey_=survey,
                    username_=username,
                    token_=self.token.key
                ),
                range(DUPLICATE_SUBMISSIONS_COUNT),
            ):
                results[result] += 1

        assert results[status.HTTP_201_CREATED] == 1
        assert results[status.HTTP_423_LOCKED] == DUPLICATE_SUBMISSIONS_COUNT - 1


def submit_data(identifier, survey_, username_, live_server_url, token_):
    """
    Submit data to live server.

    It has to be outside `ConcurrentSubmissionTestCase` class to be pickled by
    `multiprocessing.Pool().map()`.
    """
    media_file = '1335783522563.jpg'
    main_directory = os.path.dirname(main_tests.__file__)
    path = os.path.join(
        main_directory,
        'fixtures',
        'transportation',
        'instances',
        survey_,
        media_file,
    )
    with open(path, 'rb') as f:
        f = InMemoryUploadedFile(
            f,
            'media_file',
            media_file,
            'image/jpg',
            os.path.getsize(path),
            None,
        )
        submission_path = os.path.join(
            main_directory,
            'fixtures',
            'transportation',
            'instances',
            survey_,
            f'{survey_}.xml',
        )
        with open(submission_path) as sf:
            files = {'xml_submission_file': sf, 'media_file': f}
            headers = {'Authorization': f'Token {token_}'}
            response = requests.post(
                f'{live_server_url}/{username_}/submission',
                files=files,
                headers=headers
            )
            return response.status_code


class TestSuperuserSubmissionRestriction(TestAbstractViewSet):
    """
    Superusers are blocked from submitting data by default (DEV-32). The guard
    lives in `check_submission_permissions`, the single chokepoint every
    submission path goes through, so it is exercised directly here.
    """

    def setUp(self):
        super().setUp()
        self.publish_xls_form()
        self.superuser = User.objects.create_superuser(
            'superadmin', 'superadmin@example.com', 'superadmin'
        )

    def _request_for(self, user):
        request = self.factory.post('/submission')
        request.user = user
        return request

    def test_superuser_blocked_by_default(self):
        # `require_auth` form: the superuser guard must fire before the usual
        # owner/permission checks.
        with self.assertRaises(PermissionDenied):
            check_submission_permissions(self._request_for(self.superuser), self.xform)

    def test_superuser_blocked_on_anonymous_form(self):
        # Even forms that accept anonymous submissions must reject superusers,
        # which is why the guard sits before the `require_auth` early-return.
        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])
        with self.assertRaises(PermissionDenied):
            check_submission_permissions(self._request_for(self.superuser), self.xform)

    @override_settings(ALLOW_SUPERUSER_SUBMISSIONS=True)
    def test_superuser_allowed_when_opted_in(self):
        # With the opt-in flag on, the superuser guard no longer raises. Use an
        # anonymous-submission form so no later owner/permission check trips.
        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])
        # Should not raise.
        check_submission_permissions(self._request_for(self.superuser), self.xform)

    def test_regular_user_not_blocked(self):
        # A non-superuser owner submitting to their own form is unaffected.
        check_submission_permissions(self._request_for(self.user), self.xform)

    def test_anonymous_submission_still_allowed(self):
        # Anonymous submissions to public forms keep working.
        self.xform.require_auth = False
        self.xform.save(update_fields=['require_auth'])
        check_submission_permissions(self._request_for(AnonymousUser()), self.xform)

    def test_superuser_gets_403_through_submission_endpoint(self):
        # End-to-end guard: a superuser submitting through the real endpoint
        # must get a 403 OpenRosa response, proving the exception is mapped to
        # the right protocol response and not only raised in isolation.
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            '..',
            'fixtures',
            'transport_submission.json',
        )
        with open(path, 'rb') as f:
            data = json.loads(f.read())

        request = self.factory.post('/submission', data, format='json')
        force_authenticate(request, user=self.superuser)
        view = XFormSubmissionApi.as_view({'post': 'create'})
        response = view(request, username=self.user.username)

        # The OpenRosa error handler flattens every PermissionDenied to a
        # generic "Access denied" body, so assert on the mapped response rather
        # than the guard's internal message.
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn('Access denied', response.data['error'])

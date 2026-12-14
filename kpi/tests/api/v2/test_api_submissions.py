import copy
import json
import os
import random
import string
import unittest
import uuid
from datetime import datetime
from unittest import mock
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest
import responses
from constance.test import override_config
from ddt import data, ddt, unpack
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django_digest.test import Client as DigestClient
from freezegun import freeze_time
from mongomock.collection import Collection
from pymongo.errors import ExecutionTimeout
from rest_framework import status

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import ProjectHistoryLog
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.exceptions import InstanceIdMissingError
from kobo.apps.openrosa.apps.logger.models.instance import Instance
from kobo.apps.openrosa.apps.logger.utils.instance import (
    add_validation_status_to_instance,
)
from kobo.apps.openrosa.apps.logger.xform_instance_parser import (
    add_uuid_prefix,
    remove_uuid_prefix,
)
from kobo.apps.openrosa.apps.main.models.user_profile import UserProfile
from kobo.apps.openrosa.apps.viewer.models import ParsedInstance
from kobo.apps.openrosa.libs.utils.common_tags import (
    DATE_MODIFIED,
    META_FORM_VERSIONS,
    META_ROOT_UUID,
    MONGO_STRFTIME,
)
from kobo.apps.openrosa.libs.utils.logger_tools import dict2xform
from kobo.apps.organizations.constants import UsageType
from kobo.apps.project_ownership.utils import create_invite
from kobo.apps.subsequences.models import QuestionAdvancedFeature, SubmissionSupplement
from kpi.constants import (
    ASSET_TYPE_SURVEY,
    PERM_ADD_SUBMISSIONS,
    PERM_CHANGE_ASSET,
    PERM_CHANGE_SUBMISSIONS,
    PERM_DELETE_SUBMISSIONS,
    PERM_PARTIAL_SUBMISSIONS,
    PERM_VALIDATE_SUBMISSIONS,
    PERM_VIEW_ASSET,
    PERM_VIEW_SUBMISSIONS,
    SUBMISSION_FORMAT_TYPE_JSON,
    SUBMISSION_FORMAT_TYPE_XML,
)
from kpi.models import Asset, AssetSnapshot
from kpi.tests.base_test_case import BaseTestCase
from kpi.tests.utils.fuzzy_int import FuzzyInt
from kpi.tests.utils.mixins import (
    SubmissionDeleteTestCaseMixin,
    SubmissionEditTestCaseMixin,
    SubmissionValidationStatusTestCaseMixin,
    SubmissionViewTestCaseMixin,
)
from kpi.tests.utils.mock import (
    enketo_edit_instance_response,
    enketo_edit_instance_response_with_root_name_validation,
    enketo_edit_instance_response_with_uuid_validation,
    enketo_view_instance_response,
)
from kpi.tests.utils.transaction import immediate_on_commit
from kpi.tests.utils.xml import get_form_and_submission_tag_names
from kpi.urls.router_api_v2 import URL_NAMESPACE as ROUTER_URL_NAMESPACE
from kpi.utils.mongo_helper import MongoHelper
from kpi.utils.object_permission import get_anonymous_user
from kpi.utils.xml import (
    edit_submission_xml,
    fromstring_preserve_root_xmlns,
    xml_tostring,
)


def dict2xform_with_namespace(submission: dict, xform_id_string: str) -> str:
    xml_string = dict2xform(submission, xform_id_string)
    xml_root = fromstring_preserve_root_xmlns(xml_string)
    xml_root.set('xmlns', 'http://opendatakit.org/submissions')
    return xml_tostring(xml_root)


class BaseSubmissionTestCase(BaseTestCase):
    """
    Force JSON to test the API by specifying `format` (GET requests)
    or `HTTP_ACCEPT` (other requests)
    """

    fixtures = ['test_data']

    URL_NAMESPACE = ROUTER_URL_NAMESPACE

    def setUp(self):
        self.client.login(username='someuser', password='someuser')
        self.someuser = User.objects.get(username='someuser')
        self.anotheruser = User.objects.get(username='anotheruser')
        self.unknownuser = User.objects.create(username='unknownuser')
        UserProfile.objects.create(user=self.unknownuser)

        content_source_asset = Asset.objects.get(id=1)
        self.asset = Asset.objects.create(
            content=content_source_asset.content,
            owner=self.someuser,
            asset_type='survey',
        )

        self.asset.deploy(backend='mock', active=True)
        self.asset.save()

        self.asset.deployment.set_namespace(self.URL_NAMESPACE)
        self.submission_list_url = reverse(
            self._get_endpoint('submission-list'),
            kwargs={'uid_asset': self.asset.uid, 'format': 'json'},
        )
        self._deployment = self.asset.deployment

    def _add_submissions(self, other_fields: dict = None):
        letters = string.ascii_letters
        submissions = []
        v_uid = self.asset.latest_deployed_version.uid
        self.submissions_submitted_by_someuser = []
        self.submissions_submitted_by_unknownuser = []
        self.submissions_submitted_by_anotheruser = []

        submitted_by_choices = ['unknownuser', 'someuser', 'anotheruser']
        for submitted_by in submitted_by_choices:
            for i in range(2):
                uuid_ = uuid.uuid4()
                submission = {
                    '__version__': v_uid,
                    'q1': ''.join(random.choice(letters) for letter in range(10)),
                    'q2': ''.join(random.choice(letters) for letter in range(10)),
                    'meta/instanceID': f'uuid:{uuid_}',
                    '_uuid': str(uuid_),
                    '_submitted_by': submitted_by,
                }
                if other_fields is not None:
                    submission.update(**other_fields)

                submissions.append(submission)

        self.asset.deployment.mock_submissions(submissions)

        self.submissions_submitted_by_unknownuser = submissions[0:2]
        self.submissions_submitted_by_someuser = submissions[2:4]
        self.submissions_submitted_by_anotheruser = submissions[4:6]
        self.submissions = submissions

    def _create_other_project_with_submissions(self):
        """
        Create a second deployed project owned by `anotheruser` with its own
        submissions and return the list of its PostgreSQL `Instance` ids.
        """
        content_source_asset = Asset.objects.get(id=1)
        other_asset = Asset.objects.create(
            content=content_source_asset.content,
            owner=self.anotheruser,
            asset_type='survey',
        )
        other_asset.deploy(backend='mock', active=True)
        v_uid = other_asset.latest_deployed_version.uid
        submissions = []
        for i in range(2):
            uuid_ = uuid.uuid4()
            submissions.append(
                {
                    '__version__': v_uid,
                    'q1': 'foreign',
                    'meta/instanceID': f'uuid:{uuid_}',
                    '_uuid': str(uuid_),
                    '_submitted_by': 'anotheruser',
                }
            )
        other_asset.deployment.mock_submissions(submissions)
        return list(
            Instance.objects.filter(
                xform__kpi_asset_uid=other_asset.uid
            ).values_list('id', flat=True)
        )


class BulkDeleteSubmissionsApiTests(
    SubmissionDeleteTestCaseMixin, BaseSubmissionTestCase
):

    # TODO, Add tests with ids and query

    def setUp(self):
        super().setUp()

        self._add_submissions()
        self.submission_list_url = reverse(
            self._get_endpoint('submission-list'),
            kwargs={'uid_asset': self.asset.uid, 'format': 'json'},
        )
        self.submission_bulk_url = reverse(
            self._get_endpoint('submission-bulk'),
            kwargs={
                'uid_asset': self.asset.uid,
            },
        )

    @override_config(PROJECT_OWNERSHIP_AUTO_ACCEPT_INVITES=True)
    def test_delete_submissions_after_transfer(self):
        """
        someuser has transfered the project to anotheruser
        someuser can delete anotheruser's project data after transfer
        """
        # Transfer the project to anotheruser
        with immediate_on_commit():
            create_invite(
                self.someuser,
                self.anotheruser,
                [self.asset],
                'Invite'
            )
        self.asset.refresh_from_db()
        assert self.asset.owner == self.anotheruser

        self._delete_submissions()

    def test_delete_submissions_as_owner(self):
        """
        someuser is the project owner
        someuser can delete their own data
        """
        self._delete_submissions()

    def test_delete_submissions_as_anonymous(self):
        """
        someuser is the project owner.
        The project is not shared publicly.
        anonymous cannot view someuser's data, therefore cannot delete it.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        data = {'payload': {'confirm': True}}
        response = self.client.delete(self.submission_bulk_url,
                                      data=data,
                                      format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_not_shared_submissions_as_anotheruser(self):
        """
        someuser is the project owner.
        The project is not shared with anyone.
        anotheruser cannot view someuser's data, therefore cannot delete it.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        data = {'payload': {'confirm': True}}
        response = self.client.delete(self.submission_bulk_url,
                                      data=data,
                                      format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_shared_submissions_as_anotheruser(self):
        """
        someuser is the project owner.
        The project is shared with anotheruser.
        anotheruser can delete someuser's data.
        """

        self.asset.assign_perm(self.anotheruser, PERM_DELETE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        data = {'payload': {'confirm': True}}

        response = self.client.delete(self.submission_bulk_url,
                                      data=data,
                                      format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.data['count'], 0)

    def test_cannot_delete_submissions_of_another_project(self):
        """
        someuser owns `self.asset`. They must not be able to delete the
        submissions of another project by passing foreign ids to their own
        project bulk-delete endpoint. The request is rejected (400) and the
        foreign data is left untouched.
        """
        foreign_ids = self._create_other_project_with_submissions()
        assert len(foreign_ids) == 2

        self.client.force_login(self.someuser)
        data = {'payload': {'submission_ids': foreign_ids}}
        response = self.client.delete(
            self.submission_bulk_url, data=data, format='json'
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

        # The foreign submissions must still exist
        assert (
            Instance.objects.filter(id__in=foreign_ids).count() == len(foreign_ids)
        )

    def test_delete_submissions_rejects_whole_batch_if_one_id_is_foreign(self):
        """
        A batch mixing someuser's own ids with a foreign id must be rejected
        entirely (strict): none of the submissions — own or foreign — are
        deleted.
        """
        foreign_ids = self._create_other_project_with_submissions()
        own_ids = list(
            Instance.objects.filter(
                xform__kpi_asset_uid=self.asset.uid
            ).values_list('id', flat=True)
        )
        assert own_ids and foreign_ids

        self.client.force_login(self.someuser)
        data = {'payload': {'submission_ids': own_ids[:1] + foreign_ids[:1]}}
        response = self.client.delete(
            self.submission_bulk_url, data=data, format='json'
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

        # Nothing was deleted: both the own and the foreign submissions remain
        assert Instance.objects.filter(id__in=own_ids).count() == len(own_ids)
        assert (
            Instance.objects.filter(id__in=foreign_ids).count() == len(foreign_ids)
        )

        # No phantom DELETE_SUBMISSION audit log entries for the rejected batch
        assert not ProjectHistoryLog.objects.filter(
            object_id=self.asset.id, action=AuditAction.DELETE_SUBMISSION
        ).exists()

    def test_delete_all_allowed_submissions_with_partial_perms_as_anotheruser(self):
        """
        someuser is the project owner.
        anotheruser has partial permissions and can view and delete their own
        submitted data

        Test that anotheruser can delete all their data at once and if they do,
        only delete their data.
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_DELETE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        # Allow anotheruser to delete their own data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Delete only submissions submitted by anotheruser
        data = {'payload': {'confirm': True}}
        response = self.client.delete(self.submission_bulk_url,
                                      data=data,
                                      format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.data['count'], 0)

        # Ensure anotheruser only deleted their submissions
        # Log in as the owner of the project: `someuser`. They can retrieve all
        # submissions
        self.login_as_other_user('someuser', 'someuser')
        response = self.client.get(self.submission_list_url, {'format': 'json'})

        unknown_submission_ids = [
            sub['_id'] for sub in self.submissions_submitted_by_unknownuser
        ]
        someuser_submission_ids = [
            sub['_id'] for sub in self.submissions_submitted_by_someuser
        ]
        submission_ids = [sub['_id'] for sub in response.data['results']]
        not_anotheruser_submission_ids = [
            int(id_) for id_ in (unknown_submission_ids + someuser_submission_ids)
        ]
        # Results should contain only data submitted by unknown and someuser
        self.assertEqual(
            sorted(not_anotheruser_submission_ids),
            sorted(submission_ids)
        )

    def test_delete_some_allowed_submissions_with_partial_perms_as_anotheruser(self):
        """
        someuser is the project owner.
        anotheruser has partial permissions and can view and delete their own
        submitted data

        Test that anotheruser can delete part of their data
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_DELETE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        # Allow anotheruser to delete their own data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try first submission submitted by unknown
        submissions = self.submissions_submitted_by_unknownuser
        data = {'payload': {'submission_ids': [submissions[0]['_id']]}}
        response = self.client.delete(
            self.submission_bulk_url, data=data, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try second submission submitted by anotheruser
        count = self._deployment.calculated_submission_count(self.anotheruser)
        assert count == 2
        submissions = self.submissions_submitted_by_anotheruser
        data = {
            'payload': {
                'submission_ids': [submissions[0]['_id']],
            }
        }
        response = self.client.delete(
            self.submission_bulk_url, data=data, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.data['count'], count - 1)

    def test_cant_delete_view_only_submissions_with_partial_perms_as_anotheruser(self):
        """
        someuser is the owner of the project
        anotheruser is allowed to view someuser's data and delete their own data

        Test that anotheruser cannot delete someuser's data
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_VIEW_SUBMISSIONS: [{'_submitted_by': 'someuser'}],
            # view_submission is implied
            PERM_DELETE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        # Allow anotheruser to delete their own data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try to view all submissions
        viewable_submissions = (
            self.submissions_submitted_by_anotheruser
            + self.submissions_submitted_by_someuser
        )
        viewable_submission_ids = [int(sub['_id']) for sub in viewable_submissions]
        response = self.client.get(self.submission_list_url, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response_ids = [int(sub['_id']) for sub in response.data['results']]
        self.assertEqual(sorted(response_ids), sorted(viewable_submission_ids))

        # Try to delete all viewable submissions
        data = {
            'payload': {
                'submission_ids': viewable_submission_ids
            }
        }
        response = self.client.delete(self.submission_bulk_url,
                                      data=data,
                                      format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try to delete someuser's data
        data = {
            'payload': {
                'submission_ids': [
                    sub['_id'] for sub in self.submissions_submitted_by_someuser
                ]
            }
        }
        response = self.client.delete(self.submission_bulk_url,
                                      data=data,
                                      format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class SubmissionApiTests(SubmissionDeleteTestCaseMixin, BaseSubmissionTestCase):

    def setUp(self):
        super().setUp()
        self._add_submissions()

    def test_cannot_create_submission(self):
        """
        someuser is the owner of the project.
        The project is not shared publicly.
        anotheruser has view access on someuser's data

        Test that no one can create submissions (with KPI endpoint)
        """
        submission = {
            'q1': 'a5',
            'q2': 'a6',
        }
        # Owner
        response = self.client.post(self.submission_list_url, data=submission)
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

        # Shared
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.post(self.submission_list_url, data=submission)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Anonymous
        self.client.logout()
        response = self.client.post(self.submission_list_url, data=submission)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_query_counts_for_list_submissions(self):
        # query count differs when stripe is enabled/disabled.
        # The first request also reads the content of the deployed version,
        # which is not in the attachment xpath cache yet
        with self.assertNumQueries(FuzzyInt(19, 21)):
            # regular
            self.client.get(self.submission_list_url, {'format': 'json'})
        with self.assertNumQueries(FuzzyInt(17, 19)):
            # with params
            self.client.get(
                self.submission_list_url,
                {
                    'format': 'json',
                    'start': 1,
                    'limit': 5,
                    'sort': '{"q1": -1}',
                    'fields': '["q1", "_submitted_by"]',
                    'query': '{"_submitted_by": {'
                             '  "$in": '
                             '    ["unknownuser", "someuser", "anotheruser"]'
                             ' }'
                             '}',
                },
            )

    def test_query_count_does_not_increase_with_more_submissions(self):
        # Fill the attachment xpath cache first, so that every request below
        # finds it in the same state and only the number of submissions changes
        self.client.get(self.submission_list_url, {'format': 'json'})
        with CaptureQueriesContext(connection) as context:
            self.client.get(self.submission_list_url, {'format': 'json'})
        count = context.final_queries - context.initial_queries
        # add a few submissions
        self._add_submissions()
        with self.assertNumQueries(FuzzyInt(count - 1, count)):
            self.client.get(self.submission_list_url, {'format': 'json'})
        # get second page
        with self.assertNumQueries(FuzzyInt(count - 1, count)):
            self.client.get(
                self.submission_list_url, {
                    'format': 'json',
                    'start': 6,
                    'limit': 5
                }
            )

    def test_list_submissions_as_owner(self):
        """
        someuser is the owner of the project.
        They can list their own data
        """
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response_ids = [r['_id'] for r in response.data.get('results')]
        submissions_ids = [s['_id'] for s in self.submissions]
        self.assertEqual(sorted(response_ids), sorted(submissions_ids))

    def test_list_submissions_as_owner_with_params(self):
        """
        someuser is the owner of the project.
        They can list their own data and they can narrow down the results with
        params
        """
        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'start': 1,
                'limit': 5,
                'sort': '{"q1": -1}',
                'fields': '["q1", "_submitted_by"]',
                'query': '{"_submitted_by": {'
                         '  "$in": '
                         '    ["unknownuser", "someuser", "anotheruser"]'
                         ' }'
                         '}',
            },
        )
        # ToDo add more assertions. E.g. test whether sort, limit, start really work
        self.assertEqual(len(response.data['results']), 5)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_list_submissions_limit(self):
        """
        someuser is the owner of the project.
        Test that hard-coded maximum limit cannot be exceeded by user's requests.
        """

        limit = settings.MAX_API_PAGE_SIZE
        excess = 10
        asset = Asset.objects.create(
            name='Lots of submissions',
            owner=self.asset.owner,
            content={'survey': [{'label': 'q', 'type': 'integer'}]},
        )
        asset.deploy(backend='mock', active=True)
        asset.deployment.set_namespace(self.URL_NAMESPACE)
        latest_version_uid = asset.latest_deployed_version.uid
        submissions = [
            {
                '__version__': latest_version_uid,
                'q': i,
            } for i in range(limit + excess)
        ]
        asset.deployment.mock_submissions(submissions)
        submission_list_url = reverse(
            self._get_endpoint('submission-list'),
            kwargs={'uid_asset': asset.uid, 'format': 'json'},
        )

        # Server-wide default limit should apply if no limit specified
        response = self.client.get(submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), settings.DEFAULT_API_PAGE_SIZE)
        # Limit specified in query parameters should not be able to exceed
        # the server-wide limit
        response = self.client.get(
            submission_list_url, {'limit': limit + excess, 'format': 'json'}
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), limit)

    def test_list_submissions_not_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser cannot view someuser's data.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_submissions_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has view access on someuser's data. They can view all
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response_ids = [r['_id'] for r in response.data.get('results')]
        submissions_ids = [s['_id'] for s in self.submissions]
        self.assertEqual(sorted(response_ids), sorted(submissions_ids))

    def test_list_submissions_with_partial_permissions_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has partial view access on someuser's project.
        They can view only the data they submitted to someuser's project.
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_VIEW_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        self.asset.assign_perm(self.anotheruser, PERM_PARTIAL_SUBMISSIONS,
                               partial_perms=partial_perms)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # User `anotheruser` should only see submissions where `submitted_by`
        # is filled in and equals to `anotheruser`
        viewable_submission_count = len(self.submissions_submitted_by_anotheruser)
        self.assertTrue(response.data.get('count') == viewable_submission_count)
        for submission in response.data['results']:
            self.assertTrue(submission['_submitted_by'] == 'anotheruser')

    def test_list_submissions_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared publicly.
        anonymous cannot view someuser's data.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_submissions_asset_publicly_shared_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is shared publicly.
        anonymous can view someuser's data
        """
        self.client.logout()
        anonymous_user = get_anonymous_user()
        self.asset.assign_perm(anonymous_user, PERM_VIEW_SUBMISSIONS)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_list_submissions_asset_publicly_shared_as_authenticated_user(self):
        """
        someuser is the owner of the project.
        The project is shared publicly.
        anotheruser has view access on someuser's project.
        Test if anotheruser can see someuser's data

        See https://github.com/kobotoolbox/kpi/issues/2698
        """

        anonymous_user = get_anonymous_user()
        self.client.force_login(self.anotheruser)

        # Give the user who will access the public data--without any explicit
        # permission assignment--their own asset. This is needed to expose a
        # flaw in `ObjectPermissionMixin.__get_object_permissions()`
        Asset.objects.create(name='i own it', owner=self.anotheruser)

        # `self.asset` is owned by `someuser`; `anotheruser` has no
        # explicitly-granted access to it
        self.asset.assign_perm(anonymous_user, PERM_VIEW_SUBMISSIONS)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.asset.remove_perm(anonymous_user, PERM_VIEW_SUBMISSIONS)

    def test_list_subs_asset_publicly_shared_and_shared_with_user_as_anotheruser(self):
        """
        Running through behaviour described in issue kpi/#2870 where an asset
        that has been publicly shared and then explicity shared with a user, the
        user has lower permissions than an anonymous and is therefore
        unable to view submission data.
        """

        self.client.force_login(self.anotheruser)
        anonymous_user = get_anonymous_user()

        assert not self.asset.has_perm(self.anotheruser, PERM_VIEW_ASSET)
        assert PERM_VIEW_ASSET not in self.asset.get_perms(self.anotheruser)
        assert not self.asset.has_perm(self.anotheruser, PERM_CHANGE_ASSET)
        assert PERM_CHANGE_ASSET not in self.asset.get_perms(self.anotheruser)

        self.asset.assign_perm(self.anotheruser, PERM_CHANGE_ASSET)

        assert self.asset.has_perm(self.anotheruser, PERM_VIEW_ASSET)
        assert PERM_VIEW_ASSET in self.asset.get_perms(self.anotheruser)
        assert self.asset.has_perm(self.anotheruser, PERM_CHANGE_ASSET)
        assert PERM_CHANGE_ASSET in self.asset.get_perms(self.anotheruser)

        assert not self.asset.has_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        assert PERM_VIEW_SUBMISSIONS not in self.asset.get_perms(
            self.anotheruser
        )

        self.asset.assign_perm(anonymous_user, PERM_VIEW_SUBMISSIONS)

        assert self.asset.has_perm(self.anotheruser, PERM_VIEW_ASSET)
        assert PERM_VIEW_ASSET in self.asset.get_perms(self.anotheruser)

        assert self.asset.has_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        assert PERM_VIEW_SUBMISSIONS in self.asset.get_perms(self.anotheruser)

        # resetting permissions of asset
        self.asset.remove_perm(self.anotheruser, PERM_VIEW_ASSET)
        self.asset.remove_perm(self.anotheruser, PERM_CHANGE_ASSET)
        self.asset.remove_perm(anonymous_user, PERM_VIEW_ASSET)
        self.asset.remove_perm(anonymous_user, PERM_VIEW_SUBMISSIONS)

    def test_list_query_elem_match(self):
        """
        Ensure query is able to filter on an array
        """
        submission = copy.deepcopy(self.submissions_submitted_by_someuser[0])
        del submission['_id']
        uuid_ = str(uuid.uuid4())
        submission['meta/instanceID'] = f'uuid:{uuid_}'
        submission['_uuid'] = str(uuid_)
        group = 'group_lx4sf58'
        question = 'q3'
        submission[group] = [
            {
                f'{group}/{question}': 'whap.gif',
            },
            {
                f'{group}/{question}': 'whop.gif',
            },
        ]

        self.asset.deployment.mock_submissions([submission])

        data = {
            'query': f'{{"{group}":{{"$elemMatch":{{"{group}/{question}":{{"$exists":true}}}}}}}}',  # noqa: E501
            'format': 'json',
        }
        response = self.client.get(self.submission_list_url, data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        if isinstance(response.data, list):
            response_count = len(response.data)
        else:
            response_count = response.data.get('count')
        self.assertEqual(response_count, 1)

    def test_list_submissions_count_is_capped(self):
        """
        Test that the count is exact up to `API_LIMITED_COUNT_MAX` and 'many'
        past it, in JSON and in XML
        """
        xml_url = reverse(
            self._get_endpoint('submission-list'),
            kwargs={'uid_asset': self.asset.uid, 'format': 'xml'},
        )

        with override_settings(API_LIMITED_COUNT_MAX=6):
            response = self.client.get(self.submission_list_url, {'format': 'json'})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data['count'], 6)
            response = self.client.get(xml_url)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertIn('<count>6</count>', response.content.decode())

        with override_settings(API_LIMITED_COUNT_MAX=5):
            response = self.client.get(self.submission_list_url, {'format': 'json'})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data['count'], 'many')
            self.assertEqual(len(response.data['results']), 6)
            response = self.client.get(xml_url)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertIn('<count>many</count>', response.content.decode())

    def test_list_submissions_count_unknown_on_timeout(self):
        """
        Test that a count exceeding its time limit is reported as 'unknown'
        instead of failing the request
        """
        timeout = ExecutionTimeout('operation exceeded time limit', 50)
        with mock.patch.object(Collection, 'count_documents', side_effect=timeout):
            response = self.client.get(self.submission_list_url, {'format': 'json'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 'unknown')
        self.assertEqual(len(response.data['results']), 6)
        self.assertIsNone(response.data['next'])

    def test_list_submissions_ignores_skip_count(self):
        """
        Test that clients cannot turn off the count with `skip_count`
        """
        response = self.client.get(
            self.submission_list_url, {'format': 'json', 'skip_count': 1}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 6)

    def test_list_submissions_count_uses_limited_count_settings(self):
        """
        Test that the count stops after `API_LIMITED_COUNT_MAX + 1` documents
        and uses `API_LIMITED_COUNT_TIMEOUT` as its time limit when it is set
        """
        with mock.patch.object(
            Collection,
            'count_documents',
            autospec=True,
            side_effect=Collection.count_documents,
        ) as count_documents:
            with override_settings(API_LIMITED_COUNT_TIMEOUT=500):
                response = self.client.get(self.submission_list_url, {'format': 'json'})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data['count'], 6)
            count_documents.assert_called_once()
            kwargs = count_documents.call_args.kwargs
            self.assertEqual(kwargs['maxTimeMS'], 500)
            self.assertEqual(kwargs['limit'], settings.API_LIMITED_COUNT_MAX + 1)

            # Default (0) falls back to the regular query time limit
            count_documents.reset_mock()
            response = self.client.get(self.submission_list_url, {'format': 'json'})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            count_documents.assert_called_once()
            self.assertEqual(
                count_documents.call_args.kwargs['maxTimeMS'],
                MongoHelper.get_max_time_ms(),
            )

    def test_list_submissions_next_link_does_not_depend_on_count(self):
        """
        Test that `next` is set on every page but the last one, whether the
        count is 'many' or exact, and that the extra row fetched to detect a
        next page is not returned
        """

        def get_page(start: int, limit: int) -> dict:
            response = self.client.get(
                self.submission_list_url,
                {'format': 'json', 'start': start, 'limit': limit},
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            return response.data

        def get_next_start(page: dict) -> int:
            query_params = parse_qs(urlparse(page['next']).query)
            return int(query_params['start'][0])

        submission_ids = sorted(s['_id'] for s in self.submissions)

        with override_settings(API_LIMITED_COUNT_MAX=1):
            pages = [get_page(start, 2) for start in (0, 2, 4)]

        self.assertEqual(pages[0]['count'], 'many')
        self.assertEqual(get_next_start(pages[0]), 2)
        self.assertEqual(get_next_start(pages[1]), 4)
        self.assertIsNone(pages[2]['next'])
        for page in pages:
            self.assertEqual(len(page['results']), 2)
        page_ids = sorted(r['_id'] for page in pages for r in page['results'])
        self.assertEqual(page_ids, submission_ids)

        pages = [get_page(start, 3) for start in (0, 3)]
        self.assertEqual(pages[0]['count'], 6)
        self.assertEqual(get_next_start(pages[0]), 3)
        self.assertIsNone(pages[1]['next'])
        page_ids = sorted(r['_id'] for page in pages for r in page['results'])
        self.assertEqual(page_ids, submission_ids)

    def test_list_submissions_page_and_offset_params(self):
        """
        Test that `page`/`page_size` and the `offset` alias return the rows
        their links describe, and that an invalid `start` is still rejected
        """
        submission_ids = sorted(s['_id'] for s in self.submissions)

        def get(params: dict) -> dict:
            response = self.client.get(
                self.submission_list_url, {'format': 'json', **params}
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            return response.data

        page = get({'page': 2, 'page_size': 2})
        self.assertEqual([s['_id'] for s in page['results']], submission_ids[2:4])
        self.assertIn('start=4', page['next'])

        page = get({'page': 3, 'page_size': 2})
        self.assertEqual([s['_id'] for s in page['results']], submission_ids[4:6])
        self.assertIsNone(page['next'])

        page = get({'offset': 2, 'limit': 2})
        self.assertEqual([s['_id'] for s in page['results']], submission_ids[2:4])

        response = self.client.get(
            self.submission_list_url, {'format': 'json', 'start': 'abc'}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_list_submissions_xml_empty_page(self):
        """
        Test that an XML page without submissions still has a `results` node
        """
        xml_url = reverse(
            self._get_endpoint('submission-list'),
            kwargs={'uid_asset': self.asset.uid, 'format': 'xml'},
        )
        response = self.client.get(xml_url, {'query': '{"_submitted_by": "nobody"}'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('<results></results>', response.content.decode())

    def test_retrieve_submission_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can view one of their submission.
        """
        submission = self.submissions_submitted_by_someuser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['_id'], submission['_id'])

    def test_retrieve_submission_by_uuid(self):
        """
        someuser is the owner of the project.
        someuser can view one of their submission.
        """
        submission = self.submissions[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_uuid'],
            },
        )

        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['_id'], submission['_id'])

    def test_retrieve_submission_by_root_uuid(self):
        """
        someuser is the owner of the project.
        someuser can view one of their submission.
        """

        submission = settings.MONGO_DB.instances.find_one(
            {'_id': self.submissions[0]['_id']}
        )

        # fake edit
        old_uuid = submission['meta/instanceID']
        submission['meta/deprecatedID'] = old_uuid
        submission['meta/rootUuid'] = old_uuid
        submission['meta/instanceID'] = 'foo:bar'
        submission['_uuid'] = 'foo:bar'
        MongoHelper.replace_one(submission)

        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['meta/rootUuid'],
            },
        )

        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['_id'], submission['_id'])
        self.assertEqual(response.data['_uuid'], 'foo:bar')
        self.assertEqual(response.data['meta/rootUuid'], old_uuid)

    def test_retrieve_submission_not_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has no access to someuser's data
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_retrieve_submission_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has view access to someuser's data.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['_id'], submission['_id'])

    def test_retrieve_submission_with_partial_permissions_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has partial view access to someuser's data.
        They can only see their own data.
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_VIEW_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try first submission submitted by unknown
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        # Try second submission submitted by another
        submission = self.submissions_submitted_by_anotheruser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_delete_submission_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can delete their own data.
        """
        submission = self.submissions_submitted_by_someuser[0]
        self._delete_submission(submission)

    def test_delete_not_existing_submission_as_owner(self):
        """
        someuser is the owner of the project.
        someuser should receive a 404 if they try to delete a non-existing
        submission.
        """
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': 9999,
            },
        )
        response = self.client.delete(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_submission_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared publicly.
        anonymous cannot view someuser's data, therefore they cannot delete it
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        submission = self.submissions_submitted_by_someuser[0]

        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )

        response = self.client.delete(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_submission_not_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anynone.
        anotheruser cannot view someuser's data, therefore they cannot delete it.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )

        response = self.client.delete(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_submission_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has view access to someuser's data.
        anotheruser can view someuser's data but they cannot delete it.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.delete(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # `another_user` should not be able to delete with 'change_submissions'
        # permission.
        self.asset.assign_perm(self.anotheruser, PERM_CHANGE_SUBMISSIONS)
        response = self.client.delete(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Let's assign them 'delete_submissions'. Everything should be ok then!
        self.asset.assign_perm(self.anotheruser, PERM_DELETE_SUBMISSIONS)
        response = self.client.delete(url, headers={'accept': 'application/json'})
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(response.data['count'], len(self.submissions) - 1)

    def test_delete_submission_with_partial_perms_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has partial access to someuser's data.
        anotheruser can only view/delete their data.
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_DELETE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        # Allow anotheruser to view/delete their own data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try first submission submitted by unknown
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.delete(
            url, content_type='application/json', headers={'accept': 'application/json'}
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try second submission submitted by anotheruser
        anotheruser_submission_count = len(self.submissions_submitted_by_anotheruser)
        submission = self.submissions_submitted_by_anotheruser[0]
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.delete(
            url, content_type='application/json', headers={'accept': 'application/json'}
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        self.assertEqual(
            response.data['count'], anotheruser_submission_count - 1
        )

    @unittest.skip('TODO: refactor attachments so that this test passes')
    def test_attachments_rewrite(self):
        """
        Test:
        - xpath detections for repeated group, nested group and non-latin
          characters at the same
        - attachment endpoints related to KPI domain name
        """
        content = {
            'survey': [
                {
                    'name': 'group_ec9yq67',
                    'type': 'begin_group',
                    '$kuid': 'zo3lt68',
                    'label': ['3 levels'],
                    'required': False,
                },
                {
                    'name': 'group_dq8as25',
                    'type': 'begin_repeat',
                    '$kuid': 'mg3vt38',
                    'label': ['Repeated group - Upper level'],
                    'required': False,
                },
                {
                    'name': 'group_xt0za80',
                    'type': 'begin_repeat',
                    '$kuid': 'pp7xz89',
                    'label': ['Repeated group - Nested'],
                    'required': False,
                },
                {
                    'type': 'image',
                    '$kuid': 'ra2ti71',
                    'label': ['my_attachment'],
                    'required': False,
                },
                {'type': 'end_repeat', '$kuid': '/pp7xz89'},
                {'type': 'end_repeat', '$kuid': '/mg3vt38'},
                {'type': 'end_group', '$kuid': '/zo3lt68'},
            ],
            'settings': {},
            'translated': ['label'],
            'translations': [None],
        }

        asset = Asset.objects.create(
            content=content,
            owner=self.anotheruser,
            asset_type=ASSET_TYPE_SURVEY,
        )

        asset.deploy(backend='mock', active=True)
        asset.save()  # create version
        v_uid = asset.latest_deployed_version.uid

        submission = {
            '__version__': v_uid,
            '_xform_id_string': asset.uid,
            'formhub/uuid': 'formhub-uuid',
            '_uuid': 'submission-uuid',
            'group_ec9yq67/group_dq8as25': [
                {
                    'group_ec9yq67/group_dq8as25/group_xt0za80': [
                        {
                            'group_ec9yq67/group_dq8as25/group_xt0za80/my_attachment':
                                'IMG_4266-11_38_22.jpg'
                        },
                        {
                            'group_ec9yq67/group_dq8as25/group_xt0za80/my_attachment':
                                'كوبو-رائع-10_7_41.jpg'
                        },
                    ]
                },
                {
                    'group_ec9yq67/group_dq8as25/group_xt0za80': [
                        {
                            'group_ec9yq67/group_dq8as25/group_xt0za80/my_attachment':
                                'Screenshot 2024-02-14 at 18.31.39-11_38_35.jpg'
                        }
                    ]
                },
            ],
            '_attachments': [
                {
                    'download_url': 'http://kc.testserver/1.jpg',
                    'download_large_url': 'http://kc.testserver/1.jpg',
                    'download_medium_url': 'http://kc.testserver/1.jpg',
                    'download_small_url': 'http://kc.testserver/1.jpg',
                    'mimetype': 'image/jpeg',
                    'filename': os.path.join(
                        'anotheruser',
                        'attachments',
                        'formhub-uuid',
                        'submission-uuid',
                        'IMG_4266-11_38_22.jpg'
                    ),
                    'instance': 1,
                    'xform': 1,
                    'id': 1,
                },
                {
                    'download_url': 'http://kc.testserver/2.jpg',
                    'download_large_url': 'http://kc.testserver/2.jpg',
                    'download_medium_url': 'http://kc.testserver/2.jpg',
                    'download_small_url': 'http://kc.testserver/2.jpg',
                    'mimetype': 'image/jpeg',
                    'filename': os.path.join(
                        'anotheruser',
                        'attachments',
                        'formhub-uuid',
                        'submission-uuid',
                        'كوبو-رايع-10_7_41.jpg'
                    ),
                    'instance': 1,
                    'xform': 1,
                    'id': 2,
                },
                {
                    'download_url': 'http://kc.testserver/3.jpg',
                    'download_large_url': 'http://kc.testserver/3.jpg',
                    'download_medium_url': 'http://kc.testserver/3.jpg',
                    'download_small_url': 'http://kc.testserver/3.jpg',
                    'mimetype': 'image/jpeg',
                    'filename': os.path.join(
                        'anotheruser',
                        'attachments',
                        'formhub-uuid',
                        'submission-uuid',
                        'Screenshot_2024-02-14_at_18.31.39-11_38_35.jpg'
                    ),
                    'instance': 1,
                    'xform': 1,
                    'id': 3,
                },
            ],
        }

        asset.deployment.mock_submissions([submission])
        asset.deployment.set_namespace(self.URL_NAMESPACE)

        self.client.force_login(self.anotheruser)
        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': asset.uid,
                'pk': submission['_id'],
            },
        )

        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        attachments = response.data['_attachments']

        expected_question_xpaths = [
            'group_ec9yq67/group_dq8as25[1]/group_xt0za80[1]/my_attachment',
            'group_ec9yq67/group_dq8as25[1]/group_xt0za80[2]/my_attachment',
            'group_ec9yq67/group_dq8as25[2]/group_xt0za80[1]/my_attachment'
        ]

        submission_id = submission['_id']
        attachment_0_uid = attachments[0]['uid']
        attachment_1_uid = attachments[1]['uid']
        attachment_2_uid = attachments[2]['uid']

        expected_new_download_urls = [
            'http://testserver/api/v2/assets/'
            + asset.uid
            + f'/data/{submission_id}/attachments/{attachment_0_uid}/?format=json',
            'http://testserver/api/v2/assets/'
            + asset.uid
            + f'/data/{submission_id}/attachments/{attachment_1_uid}/?format=json',
            'http://testserver/api/v2/assets/'
            + asset.uid
            + f'/data/{submission_id}/attachments/{attachment_2_uid}/?format=json',
        ]

        for idx, attachment in enumerate(attachments):
            assert attachment['download_url'] == expected_new_download_urls[idx]
            assert attachment['question_xpath'] == expected_question_xpaths[idx]

    def test_inject_requires_properties_if_not_present(self):
        """
        Ensure `meta/rootUUid` and `_validation_status` are present in API response
        even if not present (e.g. like old submissions)
        """
        # remove "meta/rootUuid" from MongoDB
        submission = self.submissions_submitted_by_someuser[0]
        mongo_document = settings.MONGO_DB.instances.find_one(
            {'_id': submission['_id']}
        )
        root_uuid = mongo_document.pop(META_ROOT_UUID)
        settings.MONGO_DB.instances.update_one(
            {'_id': submission['_id']},
            {'$unset': {META_ROOT_UUID: root_uuid, '_validation_status': None}},
        )

        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        assert response.data['_id'] == submission['_id']
        assert META_ROOT_UUID in response.data
        assert '_validation_status' in response.data
        assert response.data[META_ROOT_UUID] == root_uuid
        assert response.data['_validation_status'] == {}

    def test_supplement_fallback_to_instance_id(self):
        """
        If a submission is missing `meta/rootUuid` in MongoDB, the `supplement`
        endpoint should fallback to `meta/instanceID` (`_uuid`) and still retrieve the
        supplement.
        """
        submission = self.submissions_submitted_by_someuser[0]
        QuestionAdvancedFeature.objects.create(
            asset=self.asset,
            question_xpath='q1',
            action='manual_transcription',
            params=[{'language': 'en'}],
        )

        mongo_document = settings.MONGO_DB.instances.find_one(
            {'_id': submission['_id']}
        )
        root_uuid = mongo_document.pop(META_ROOT_UUID)
        settings.MONGO_DB.instances.update_one(
            {'_id': submission['_id']},
            {'$unset': {META_ROOT_UUID: root_uuid}},
        )

        supplement_data = {
            'q1': {
                'manual_transcription': {
                    '_versions': [
                        {
                            '_data': {'language': 'en', 'value': 'Bonjour'},
                        }
                    ],
                },
            },
            '_version': '20250820',
        }
        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=remove_uuid_prefix(submission['_uuid']),
            content=supplement_data,
        )

        url = reverse(
            self._get_endpoint('submission-supplement'),
            kwargs={
                'uid_asset': self.asset.uid,
                'root_uuid': submission['_uuid'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['_version'], '20250820')

    def test_submitted_by_persists_after_user_deletion(self):
        # Simulate old submissions that don't have `submitted_by`
        ParsedInstance.objects.filter(instance__user=self.anotheruser).update(
            submitted_by=None
        )
        self.anotheruser.delete()
        for submission in self.submissions_submitted_by_anotheruser:
            url = reverse(
                self._get_endpoint('submission-detail'),
                kwargs={
                    'uid_asset': self.asset.uid,
                    'pk': submission['_id'],
                },
            )
            response = self.client.get(url)
            assert response.status_code == status.HTTP_200_OK
            assert response.data['_submitted_by'] == 'anotheruser'

    def test_get_data_with_failed_transcription_no_value(self):
        """
        When a transcription fails (e.g., no audio attachment), the stored
        data may not have a 'value' field. Reading this data should not
        crash with a 500 error.
        """

        QuestionAdvancedFeature.objects.create(
            asset=self.asset,
            question_xpath='q1',  # q1 is not an audio question, but works for tests
            action='automatic_google_transcription',
            params=[{'language': 'fr'}],
        )
        # Create a mock submission supplement with no 'value' field
        failed_transcription_data = {
            'q1': {
                'automatic_google_transcription': {
                    '_dateCreated': '2026-01-11T01:29:00.908261Z',
                    '_dateModified': '2026-01-11T01:29:00.908261Z',
                    '_versions': [
                        {
                            '_data': {
                                'language': 'en',
                                'status': 'failed',
                                'error': 'Any error',
                            },
                            '_dateCreated': '2026-01-11T01:29:00.908261Z',
                            '_uuid': '08668365-c922-48ea-9f0e-26935ca2755e',
                        }
                    ],
                }
            },
            '_version': '20250820',
        }

        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=self.submissions[0]['_uuid'],
            content=failed_transcription_data,
        )
        data_url = reverse(self._get_endpoint('submission-list'), args=[self.asset.uid])
        response = self.client.get(data_url, format='json')
        assert response.status_code == status.HTTP_200_OK

    def test_simplified_supplemental_detail_for_delete(self):

        # q1 is not an audio question in the asset, but works fine for this test anyway.
        QuestionAdvancedFeature.objects.create(
            asset=self.asset,
            question_xpath='q1',  # q1 is not an audio question, but works for tests
            action='automatic_google_transcription',
            params=[{'language': 'fr'}],
        )
        QuestionAdvancedFeature.objects.create(
            asset=self.asset,
            question_xpath='q1',
            action='manual_transcription',
            params=[{'language': 'fr'}],
        )
        # Create a mock submission supplement with the following scenario:
        # - Question has been manually transcribed
        # - Question has been automatically transcribed
        # - Manual transcription has been deleted
        transcription_data = {
            'q1': {
                'automatic_google_transcription': {
                    '_dateCreated': '2026-01-11T01:29:00.908261Z',
                    '_dateModified': '2026-01-11T01:29:00.908261Z',
                    '_versions': [
                        {
                            '_data': {
                                'language': 'fr',
                                'status': 'completed',
                                'value': 'Bonjour le monde!',
                            },
                            '_dateAccepted': '2026-01-11T01:29:00.908261Z',
                            '_dateCreated': '2026-01-11T01:29:00.908261Z',
                            '_uuid': '08668365-c922-48ea-9f0e-26935ca2755e',
                        }
                    ],
                },
                'manual_transcription': {
                    '_dateCreated': '2026-01-10T01:29:00.908261Z',
                    '_dateModified': '2026-01-11T01:30:00.908261Z',
                    '_versions': [
                        {
                            '_data': {
                                'language': 'en',
                                'value': None,
                            },
                            '_dateCreated': '2026-01-11T01:30:00.908261Z',
                            '_uuid': '2222222-2222-2222-2222-222222222222',
                        },
                        {
                            '_data': {'language': 'en', 'value': 'Bonjour la foule!'},
                            '_dateCreated': '2026-01-10T01:29:00.908261Z',
                            '_dateAccepted': '2026-01-10T01:29:00.908261Z',
                            '_uuid': '1111111-1111-1111-1111-111111111111',
                        },
                    ],
                },
            },
            '_version': '20250820',
        }

        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=self.submissions[0]['_uuid'],
            content=transcription_data,
        )
        data_url = reverse(self._get_endpoint('submission-list'), args=[self.asset.uid])
        response = self.client.get(data_url, format='json')
        assert response.status_code == status.HTTP_200_OK
        # The manual deletion is newer than the accepted automatic transcription,
        # so the transcript is omitted instead of falling back to the automatic one
        assert (
            'transcript'
            not in response.data['results'][0]['_supplementalDetails']['q1']
        )

    def test_simplified_supplemental_detail_for_acceptance(self):

        # q1 is not an audio question in the asset, but works fine for this test anyway.
        QuestionAdvancedFeature.objects.create(
            asset=self.asset,
            question_xpath='q1',  # q1 is not an audio question, but works for tests
            action='automatic_google_transcription',
            params=[{'language': 'fr'}],
        )
        QuestionAdvancedFeature.objects.create(
            asset=self.asset,
            question_xpath='q1',
            action='manual_transcription',
            params=[{'language': 'fr'}],
        )
        # Create a mock submission supplement with the following scenario:
        # - Question has been manually transcribed
        # - Question has been automatically transcribed
        # - Manual transcription has been deleted
        transcription_data = {
            'q1': {
                'automatic_google_transcription': {
                    '_dateCreated': '2026-01-11T01:29:00.908261Z',
                    '_dateModified': '2026-01-11T01:29:00.908261Z',
                    '_versions': [
                        {
                            '_data': {
                                'language': 'fr',
                                'status': 'completed',
                                'value': 'Bonjour le monde!',
                            },
                            '_dateCreated': '2026-01-11T01:29:00.908261Z',
                            '_uuid': '08668365-c922-48ea-9f0e-26935ca2755e',
                        }
                    ],
                },
                'manual_transcription': {
                    '_dateCreated': '2026-01-10T01:29:00.908261Z',
                    '_dateModified': '2026-01-10T01:29:00.908261Z',
                    '_versions': [
                        {
                            '_data': {'language': 'en', 'value': 'Bonjour la foule!'},
                            '_dateCreated': '2026-01-10T01:29:00.908261Z',
                            '_dateAccepted': '2026-01-10T01:29:00.908261Z',
                            '_uuid': '1111111-1111-1111-1111-111111111111',
                        }
                    ],
                },
            },
            '_version': '20250820',
        }

        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=self.submissions[0]['_uuid'],
            content=transcription_data,
        )
        data_url = reverse(self._get_endpoint('submission-list'), args=[self.asset.uid])
        response = self.client.get(data_url, format='json')
        assert response.status_code == status.HTTP_200_OK
        # The automatic transcription is newer but unaccepted (pending), so it
        # beats the older accepted manual transcription
        transcript = (
            response.data['results'][0]['_supplementalDetails']['q1']['transcript']
        )
        assert transcript.get('pendingReview') is True
        assert transcript['value'] == ''

        transcription_data['q1']['automatic_google_transcription']['_versions'][0][
            '_dateAccepted'
        ] = '2026-01-11T01:29:00.908261Z'

        SubmissionSupplement.objects.filter(
            asset=self.asset,
            submission_uuid=self.submissions[0]['_uuid'],
        ).update(content=transcription_data)

        data_url = reverse(self._get_endpoint('submission-list'), args=[self.asset.uid])
        response = self.client.get(data_url, format='json')
        assert response.status_code == status.HTTP_200_OK
        assert (
            response.data['results'][0]['_supplementalDetails']['q1']['transcript'][
                'value'
            ]
            == 'Bonjour le monde!'
        )

    def test_list_submissions_include_date_modified(self):
        """
        `_date_modified` must be present in the API response and match the
        PostgreSQL `date_modified` of the submission, while `_submission_time`
        keeps reflecting the creation time
        """
        response = self.client.get(self.submission_list_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK
        instances = Instance.objects.in_bulk([s['_id'] for s in self.submissions])
        assert len(response.data['results']) == len(self.submissions)
        for submission in response.data['results']:
            instance = instances[submission['_id']]
            assert submission[DATE_MODIFIED] == instance.date_modified.strftime(
                MONGO_STRFTIME
            )
            assert submission['_submission_time'] == instance.date_created.strftime(
                MONGO_STRFTIME
            )

    def test_list_submissions_filter_by_date_modified(self):
        """
        `_date_modified` can be used in `query` to narrow down the results to
        submissions modified after (or before) a given time
        """
        submission = self.submissions_submitted_by_someuser[0]
        instance = Instance.objects.get(pk=submission['_id'])
        with freeze_time('2030-01-01 12:00:00'):
            instance.save()
            instance.parsed_instance.update_mongo(asynchronous=False)

        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'query': '{"_date_modified": {"$gt": "2029-12-31T00:00:00"}}',
            },
        )
        assert response.status_code == status.HTTP_200_OK
        assert [r['_id'] for r in response.data['results']] == [submission['_id']]
        assert response.data['results'][0][DATE_MODIFIED] == '2030-01-01T12:00:00+00:00'

        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'query': '{"_date_modified": {"$lt": "2029-12-31T00:00:00"}}',
            },
        )
        assert response.status_code == status.HTTP_200_OK
        response_ids = [r['_id'] for r in response.data['results']]
        assert submission['_id'] not in response_ids
        assert len(response_ids) == len(self.submissions) - 1

    def test_list_submissions_filter_by_date_modified_within_same_second(self):
        """
        `_date_modified` is precise to the second: a submission modified twice
        within the same second keeps the same value. `$gte` must be used with
        the last value received, `$gt` would miss the second modification
        """
        submission = self.submissions_submitted_by_someuser[0]
        instance = Instance.objects.get(pk=submission['_id'])
        with freeze_time('2030-01-01 12:00:00.100000'):
            instance.save()
            instance.parsed_instance.update_mongo(asynchronous=False)

        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'query': json.dumps({'_id': submission['_id']}),
            },
        )
        assert response.status_code == status.HTTP_200_OK
        last_date_modified = response.data['results'][0][DATE_MODIFIED]
        assert last_date_modified == '2030-01-01T12:00:00+00:00'
        assert response.data['results'][0]['_validation_status'] == {}

        with freeze_time('2030-01-01 12:00:00.900000'):
            assert add_validation_status_to_instance(
                self.someuser.username, 'validation_status_approved', instance
            )

        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'query': json.dumps({DATE_MODIFIED: {'$gt': last_date_modified}}),
            },
        )
        assert response.status_code == status.HTTP_200_OK
        assert response.data['results'] == []

        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'query': json.dumps({DATE_MODIFIED: {'$gte': last_date_modified}}),
            },
        )
        assert response.status_code == status.HTTP_200_OK
        assert [r['_id'] for r in response.data['results']] == [submission['_id']]
        assert response.data['results'][0][DATE_MODIFIED] == last_date_modified
        assert (
            response.data['results'][0]['_validation_status']['uid']
            == 'validation_status_approved'
        )

    def test_inject_date_modified_if_not_present(self):
        """
        Submissions written before `_date_modified` was introduced do not have it
        in MongoDB. It must be injected on the fly using `_submission_time`, even
        when `_submission_time` itself is not requested with `fields`
        """
        submission = self.submissions_submitted_by_someuser[0]
        # Such submissions may also have been written before timezone
        # information was added to `_submission_time`
        settings.MONGO_DB.instances.update_one(
            {'_id': submission['_id']},
            {
                '$unset': {DATE_MODIFIED: ''},
                '$set': {'_submission_time': '2020-01-01T12:00:00'},
            },
        )
        assert DATE_MODIFIED not in settings.MONGO_DB.instances.find_one(
            {'_id': submission['_id']}
        )

        url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK
        submission_time = response.data['_submission_time']
        assert submission_time == '2020-01-01T12:00:00+00:00'
        assert response.data[DATE_MODIFIED] == submission_time

        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'query': json.dumps({'_id': submission['_id']}),
                'fields': json.dumps([DATE_MODIFIED]),
            },
        )
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data['results']) == 1
        assert response.data['results'][0][DATE_MODIFIED] == submission_time

    def test_fields_submission_time_does_not_inject_stale_date_modified(self):
        """
        When `fields` requests `_submission_time` without `_date_modified`,
        `_date_modified` must not be injected from `_submission_time`, as doing
        so would return a stale modification timestamp for edited submissions
        """
        submission = self.submissions_submitted_by_someuser[0]
        instance = Instance.objects.get(pk=submission['_id'])
        with freeze_time('2030-01-01 12:00:00'):
            instance.save()
            instance.parsed_instance.update_mongo(asynchronous=False)

        response = self.client.get(
            self.submission_list_url,
            {
                'format': 'json',
                'query': json.dumps({'_id': submission['_id']}),
                'fields': json.dumps(['_submission_time']),
            },
        )
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data['results']) == 1
        assert DATE_MODIFIED not in response.data['results'][0]
        assert response.data['results'][0][
            '_submission_time'
        ] == instance.date_created.strftime(MONGO_STRFTIME)


@ddt
class SubmissionEditApiTests(SubmissionEditTestCaseMixin, BaseSubmissionTestCase):
    """
    Tests for editing submissions.

    WARNING: Tests in this class must work in v1 as well, or else be added to the
    skipped tests in kpi/tests/api/v1/test_api_submissions.py
    """

    def setUp(self):
        super().setUp()

        self._add_submissions()
        self.submission = self.submissions_submitted_by_someuser[0]

        # Several URLs share the same viewname 'submission-enketo-edit' because
        # of aliases. Django returns the last match - which is "/enketo/edit/"
        self.submission_url = reverse(
            self._get_endpoint('submission-enketo-edit'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )
        self.submission_url_legacy = reverse(
            self._get_endpoint('submission-enketo-edit-legacy'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )
        self.submission_redirect_url = reverse(
            self._get_endpoint('submission-enketo-edit-redirect'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )

    @responses.activate
    def test_get_legacy_edit_link_submission_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can retrieve enketo edit link through old API endpoint
        """
        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_edit_instance_response,
            content_type='application/json',
        )

        response = self.client.get(self.submission_url_legacy, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK

        expected_response = {
            'url': f"{settings.ENKETO_URL}/edit/{self.submission['_uuid']}",
            'version_uid': self.asset.latest_deployed_version.uid,
        }
        assert response.data == expected_response

    @responses.activate
    def test_get_edit_link_submission_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can retrieve enketo edit link
        """
        self._get_edit_link()

    @responses.activate
    def test_get_edit_link_with_duplicates_in_content(self):
        self.asset.content = {
            'survey': [
                {'type': 'text', 'label': 'fixture q1', 'name': 'q1', 'kuid': 'abc'},
                {
                    'type': 'text',
                    'label': 'fixture q1 duplicate',
                    'name': 'q1',
                    'kuid': 'def',
                },
            ]
        }

        def force_autoname_no_error(content, **kwargs):
            # simulate old-style autonaming
            content['survey'] = [
                {
                    'type': 'text',
                    'label': ['fixture q1'],
                    'name': 'q1',
                    'kuid': 'abc',
                    '$autoname': 'q1',
                },
                {
                    'type': 'text',
                    'label': ['fixture q1 duplicate'],
                    'name': 'q1',
                    'kuid': 'def',
                    '$autoname': 'q1_001',
                    '$given_name': 'q1',
                },
                {
                    'name': '__version__',
                    'calculation': "'vttkbu4G8hbjC8ST3s8B8S'",
                    'type': 'calculate',
                    '$autoname': '__version__',
                },
            ]

        with mock.patch.object(
            self.asset, '_autoname', side_effect=force_autoname_no_error
        ):
            self.asset.save()
            self.asset.deploy()
        uuid_ = uuid.uuid4()
        submission = {
            'q1': ''.join(random.choice(string.ascii_letters) for letter in range(10)),
            'q1_001': ''.join(
                random.choice(string.ascii_letters) for letter in range(10)
            ),
            'meta/instanceID': f'uuid:{uuid_}',
            '_uuid': str(uuid_),
            '_submitted_by': 'someuser',
        }

        self.asset.deployment.mock_submissions([submission])
        self.submission = submission
        self._get_edit_link()

        # `_get_edit_link()` only proves the endpoint answered 200; the XML the
        # snapshot exposes to Enketo is what actually matters here
        snapshot = AssetSnapshot.objects.filter(asset=self.asset).latest('date_created')
        assert snapshot.details['status'] == 'success'
        assert 'q1_001' in snapshot.xml

    @responses.activate
    def test_get_edit_submission_redirect_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can retrieve enketo edit link
        """
        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_edit_instance_response,
            content_type='application/json',
        )

        response = self.client.get(self.submission_redirect_url, {'format': 'json'})
        assert response.status_code == status.HTTP_302_FOUND
        assert (
            response.url
            == f"{settings.ENKETO_URL}/edit/{self.submission['_uuid']}"
        )

    def test_get_edit_link_submission_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared publicly.
        anonymous cannot view the project, therefore cannot edit data.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        response = self.client.get(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_get_edit_link_submission_not_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser cannot view the project, therefore cannot edit data.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.get(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_cannot_get_edit_link_submission_shared_with_view_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser can only view the project, therefore they cannot edit data.
        someuser's data existence should not be revealed.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.get(self.submission_url, {'format': 'json'})

        # FIXME if anotheruser has view permissions, they should receive a 403
        assert response.status_code == status.HTTP_404_NOT_FOUND

    @responses.activate
    def test_get_edit_link_submission_shared_with_edit_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has 'change_submissions' permissions.
        anotheruser can retrieve enketo edit link
        """
        self.asset.assign_perm(self.anotheruser, PERM_CHANGE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)

        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )

        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_edit_instance_response,
            content_type='application/json',
        )

        response = self.client.get(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK

    @responses.activate
    def test_get_edit_link_with_partial_perms_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has partial permissions on someuser's data
        anotheruser can only view/edit their own data
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_CHANGE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        # Allow anotheruser to edit their own data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try first submission submitted by unknown
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-enketo-edit'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try second submission submitted by anotheruser
        submission = self.submissions_submitted_by_anotheruser[0]
        url = reverse(
            self._get_endpoint('submission-enketo-edit'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )

        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_edit_instance_response,
            content_type='application/json',
        )

        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        expected_response = {
            'url': f"{settings.ENKETO_URL}/edit/{submission['_uuid']}",
            'version_uid': self.asset.latest_deployed_version.uid,
        }
        self.assertEqual(response.data, expected_response)

    @responses.activate
    def test_get_edit_link_response_includes_csrf_cookie(self):
        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_edit_instance_response,
            content_type='application/json',
        )
        response = self.client.get(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK
        # Just make sure the cookie is present and has a non-empty value
        assert settings.ENKETO_CSRF_COOKIE_NAME in response.cookies
        assert response.cookies[settings.ENKETO_CSRF_COOKIE_NAME].value

    def test_edit_submission_with_digest_credentials(self):
        url = reverse(
            self._get_endpoint('assetsnapshot-submission-openrosa'),
            args=(self.asset.snapshot().uid,),
        )
        self.client.logout()
        client = DigestClient()
        req = client.post(url)
        # With no credentials provided, Session Auth and Digest Auth should fail.
        # Thus, a 401 should be returned to give the user the opportunity to login.
        self.assertEqual(req.status_code, status.HTTP_401_UNAUTHORIZED)

        # With correct credentials provided, Session Auth should fail, but
        # Digest Auth should work. But, because 'anotheruser' does not have
        # any permissions on `self.asset` which belongs to 'someuser', a 401
        # should be returned anyway to give the user the opportunity to login
        # with different credentials.
        client.set_authorization('anotheruser', 'anotheruser', 'Digest')
        # Force PartialDigest creation to have match when authenticated is
        # processed.
        self.anotheruser.set_password('anotheruser')
        self.anotheruser.save()

        req = client.post(url)
        self.assertEqual(req.status_code, status.HTTP_401_UNAUTHORIZED)

        # Give anotheruser permissions to edit submissions.
        self.asset.assign_perm(self.anotheruser, PERM_CHANGE_SUBMISSIONS)

        # The purpose of this test is to validate that the authentication works.
        # We do not send a valid XML, therefore it should raise a KeyError
        # if authentication (and permissions) works as expected.
        with pytest.raises(KeyError) as e:
            req = client.post(url)

    def test_edit_submission_with_authenticated_session_but_no_digest(self):
        url = reverse(
            self._get_endpoint('assetsnapshot-submission-openrosa'),
            args=(self.asset.snapshot().uid,),
        )
        self.login_as_other_user('anotheruser', 'anotheruser')
        # Try to edit someuser's submission by anotheruser who has no
        # permissions on someuser's asset.
        req = self.client.post(url)
        self.assertEqual(req.status_code, status.HTTP_401_UNAUTHORIZED)

        # Give anotheruser permissions to edit submissions.
        self.asset.assign_perm(self.anotheruser, PERM_CHANGE_SUBMISSIONS)

        # The purpose of this test is to validate that the authentication works.
        # We do not send a valid XML, therefore it should raise a KeyError
        # if authentication (and permissions) works as expected.
        with pytest.raises(KeyError) as e:
            req = self.client.post(url)

    @responses.activate
    def test_get_multiple_edit_links_and_attempt_submit_edits(self):
        """
        Ensure that opening multiple edits allows for all to be submitted
        without the snapshot being recreated and rejecting any of the edits.
        """
        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_edit_instance_response,
            content_type='application/json',
        )

        # open several submissions for editing and store their submission URLs
        # for POSTing to later
        submission_urls = []
        for _ in range(2):
            submission = self.submissions_submitted_by_someuser[0]
            edit_url = reverse(
                self._get_endpoint('submission-enketo-edit'),
                kwargs={
                    'uid_asset': self.asset.uid,
                    'pk': submission['_id'],
                },
            )
            self.client.get(edit_url, {'format': 'json'})
            url = reverse(
                self._get_endpoint('assetsnapshot-submission-openrosa'),
                args=(self.asset.snapshot().uid,),
            )
            submission_urls.append(url)

        # Post all edits to their submission URLs. There is no valid XML being
        # sent, so we expect a KeyError exception if all is good
        for url in submission_urls:
            with pytest.raises(KeyError) as e:
                res = self.client.post(url)

    @responses.activate
    def test_edit_submission_with_different_root_name(self):

        # Mock Enketo response
        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_edit_instance_response_with_root_name_validation,
            content_type='application/json',
        )

        # Force random name to create a different root name for already submitted
        # data
        self.asset.content['settings']['name'] = 'different_root_name'
        self.asset.content['settings']['id_string'] = 'different_root_name'
        self.asset.save()  # Create a new version
        self.asset.deploy(backend='mock', active=True)

        # Retrieve the submission from MongoDB because self.submission does not match
        # the data returned by the API (e.g., it lacks fields like `meta/rootUuid`).
        json_submission = self.asset.deployment.get_submission(
            self.submission['_id'], self.asset.owner
        )

        xml_submission = self.asset.deployment.get_submission(
            self.submission['_id'], self.asset.owner, SUBMISSION_FORMAT_TYPE_XML
        )

        submission_root_uuid = remove_uuid_prefix(json_submission['meta/rootUuid'])

        # Create a snapshot without specifying the root name. The default root
        # name will be the name saved in the settings of the asset version.
        snapshot = self.asset.snapshot(
            version_uid=self.asset.latest_deployed_version_uid,
            submission_uuid=submission_root_uuid,
        )

        (
            form_root_name,
            submission_root_name,
        ) = get_form_and_submission_tag_names(snapshot.xml, xml_submission)

        # Asset uid should be different from the name stored in settings
        assert self.asset.uid != self.asset.content['settings']['name']
        # submission tag name should equal the asset uid
        assert submission_root_name == self.asset.uid
        # form tag name should equal 'different_root_name'
        # (i.e.: `self.asset.content['settings']['name']`), thus different from
        # submission tag name
        assert form_root_name == self.asset.content['settings']['name']
        assert form_root_name != submission_root_name

        # Enketo will raise the error
        # > "Error trying to parse XML record. Different root nodes"
        # if submission and form root nodes do not match.
        # To avoid this error, the XML of the form is always regenerated with
        # a submission root name on edit.
        # The mock response of Enketo simulates Enketo response and validates
        # that both root nodes match.
        # See `enketo_edit_instance_response_with_root_name_validation()`
        response = self.client.get(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK
        # Validate a new snapshot has been generated for the same criteria
        new_snapshot = self.asset.snapshot(
            version_uid=self.asset.latest_deployed_version_uid,
            submission_uuid=submission_root_uuid,
        )
        assert new_snapshot.pk != snapshot.pk

    @responses.activate
    def test_edit_submission_with_xml_encoding_declaration(self):
        submission = self.submissions[-1]
        submission_xml = self.asset.deployment.get_submissions(
            user=self.asset.owner,
            format_type=SUBMISSION_FORMAT_TYPE_XML,
            submission_ids=[submission['_id']],
        )[0]
        assert submission_xml.startswith('<?xml version="1.0" encoding="utf-8"?>')

        # Get edit endpoint
        edit_url = reverse(
            self._get_endpoint('submission-enketo-edit'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )

        # Set up a mock Enketo response and attempt the edit request
        ee_url = f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        responses.add_callback(
            responses.POST,
            ee_url,
            callback=enketo_edit_instance_response_with_uuid_validation,
            content_type='application/json',
        )
        response = self.client.get(edit_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK

    @responses.activate
    def test_edit_submission_with_xml_missing_uuids(self):
        # Make a new submission without UUIDs
        submission = copy.deepcopy(self.submissions[-1])
        submission['_id'] += 1

        del submission['meta/instanceID']
        del submission['_uuid']

        submission['find_this'] = 'hello!'
        # The form UUID is already omitted by these tests, but fail if that
        # changes in the future
        assert 'formhub/uuid' not in submission.keys()

        # Attempt to mock the submission without UUIDs
        with self.assertRaises(InstanceIdMissingError) as ex:
            self.asset.deployment.mock_submissions([submission], create_uuids=False)

        # Rejecting the submission because it does not have an instance ID
        self.assertEqual(str(ex.exception), 'Could not determine the instance ID')

        # Test the edit flow with a submission that has a UUID
        submission['meta/instanceID'] = 'uuid:9710c729-00a5-41f1-b740-8dd618bb4a49'
        self.asset.deployment.mock_submissions([submission], create_uuids=False)

        # Find and verify the new submission
        submission_xml = self.asset.deployment.get_submissions(
            user=self.asset.owner,
            format_type=SUBMISSION_FORMAT_TYPE_XML,
            query={'find_this': 'hello!'},
        )[0]
        submission_json = self.asset.deployment.get_submissions(
            user=self.asset.owner,
            format_type=SUBMISSION_FORMAT_TYPE_JSON,
            query={'find_this': 'hello!'},
        )[0]

        submission_xml_root = fromstring_preserve_root_xmlns(submission_xml)
        assert submission_json['_id'] == submission['_id']
        assert submission_xml_root.find('./find_this').text == 'hello!'
        assert (
            submission_xml_root.find('./meta/instanceID').text ==   # noqa: W504
            'uuid:9710c729-00a5-41f1-b740-8dd618bb4a49'
        )
        assert submission_xml_root.find('./formhub/uuid') is None

        # Get edit endpoint
        edit_url = reverse(
            self._get_endpoint('submission-enketo-edit'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission_json['_id'],
            },
        )

        # Set up a mock Enketo response and attempt the edit request
        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        responses.add_callback(
            responses.POST,
            ee_url,
            callback=enketo_edit_instance_response_with_uuid_validation,
            content_type='application/json',
        )
        response = self.client.get(edit_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK

    @responses.activate
    def test_get_edit_link_submission_with_latest_asset_deployment(self):
        """
        Check that the submission edit is using the asset version associated
        with the latest **deployed** version.
        """
        original_versions_count = self.asset.asset_versions.count()
        original_deployed_versions_count = self.asset.deployed_versions.count()
        original_deployed_version_uid = self.asset.latest_deployed_version.uid

        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_EDIT_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST,
            ee_url,
            callback=enketo_edit_instance_response,
            content_type='application/json',
        )

        # make a change to the asset content but don't redeploy yet
        self.asset.content['survey'].append(
            {
                'type': 'note',
                'name': 'n',
                'label': ['A new note'],
            }
        )

        self.asset.save()
        assert self.asset.asset_versions.count() == original_versions_count + 1
        assert (
            self.asset.deployed_versions.count()
            == original_deployed_versions_count
        )

        # ensure that the latest deployed version is used for the edit, even if
        # there's a new asset version
        response = self.client.get(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK
        expected_response = {
            'url': f"{settings.ENKETO_URL}/edit/{self.submission['_uuid']}",
            'version_uid': original_deployed_version_uid,
        }
        assert response.data == expected_response

        # redeploy the asset to create a new deployment version
        self.asset.deploy(active=True)
        self.asset.save()
        assert self.asset.asset_versions.count() == original_versions_count + 1
        assert (
            self.asset.deployed_versions.count()
            == original_deployed_versions_count + 1
        )

        # ensure that the newly deployed version is used for editing
        response = self.client.get(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK
        expected_response = {
            'url': f"{settings.ENKETO_URL}/edit/{self.submission['_uuid']}",
            'version_uid': self.asset.latest_deployed_version.uid,
        }
        assert response.data == expected_response

    def test_edit_submission_snapshot_missing(self):
        # use non-existent snapshot id
        url = reverse(
            self._get_endpoint('assetsnapshot-submission-openrosa'),
            args=('12345',),
        )
        client = DigestClient()
        req = client.post(url)
        self.assertEqual(req.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_submission_snapshot_missing_unauthenticated(self):
        # use non-existent snapshot id
        url = reverse(
            self._get_endpoint('assetsnapshot-submission-openrosa'),
            args=('12345',),
        )
        self.client.logout()
        client = DigestClient()
        req = client.post(url)
        self.assertEqual(req.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_submission_with_partial_perms(self):
        # Use Digest authentication; testing SessionAuth is not required.
        # The purpose of this test is to validate partial permissions.
        submission = self.submissions_submitted_by_anotheruser[0]
        submission_json = self.asset.deployment.get_submission(
            submission['_id'], self.asset.owner, format_type='json'
        )
        instance_xml = self.asset.deployment.get_submission(
            submission['_id'], self.asset.owner, format_type='xml'
        )
        xml_parsed = fromstring_preserve_root_xmlns(instance_xml)
        edit_submission_xml(
            xml_parsed,
            self.asset.deployment.SUBMISSION_DEPRECATED_UUID_XPATH,
            submission_json['meta/instanceID'],
        )
        edit_submission_xml(
            xml_parsed,
            self.asset.deployment.SUBMISSION_ROOT_UUID_XPATH,
            submission_json['meta/rootUuid'],
        )
        edit_submission_xml(
            xml_parsed,
            self.asset.deployment.SUBMISSION_CURRENT_UUID_XPATH,
            'foo',
        )
        edited_submission = xml_tostring(xml_parsed)

        url = reverse(
            self._get_endpoint('assetsnapshot-submission-openrosa'),
            args=(self.asset.snapshot().uid,),
        )
        self.client.logout()
        client = DigestClient()
        req = client.post(url)  # Retrieve www-challenge

        client.set_authorization('anotheruser', 'anotheruser', 'Digest')
        self.anotheruser.set_password('anotheruser')
        self.anotheruser.save()
        req = client.post(url)
        self.assertEqual(req.status_code, status.HTTP_401_UNAUTHORIZED)

        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms={
                PERM_VIEW_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
            },
        )
        req = client.post(url)
        self.assertEqual(req.status_code, status.HTTP_401_UNAUTHORIZED)

        # Give anotheruser permissions to edit submissions someuser's data.
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms={
                PERM_CHANGE_SUBMISSIONS: [{'_submitted_by': 'someuser'}]
            },
        )

        data = {'xml_submission_file': ContentFile(edited_submission)}
        response = client.post(url, data)
        # Receive a 403 because we are trying to edit anotheruser's data
        assert response.status_code == status.HTTP_403_FORBIDDEN

        # Give anotheruser permissions to edit submissions their data.
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms={
                PERM_CHANGE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
            },
        )

        data = {'xml_submission_file': ContentFile(edited_submission)}
        response = client.post(url, data)
        assert response.status_code == status.HTTP_201_CREATED

    def test_edit_submission_with_large_uploads(self):
        # Create a project with two optional media questions: one audio and one file
        asset = Asset.objects.create(
            content={
                'survey': [
                    {'type': 'audio', 'label': 'q1', 'required': 'false'},
                    {'type': 'file', 'label': 'q2', 'required': 'false'},
                ]
            },
            owner=self.someuser,
            asset_type='survey',
        )
        asset.deploy(backend='mock', active=True)
        asset.save()

        submission_uuid = str(uuid.uuid4())
        version_uid = asset.latest_deployed_version.uid

        # Simulate one initial submission (without actual media files yet)
        submission = {
            '__version__': version_uid,
            'meta/instanceID': add_uuid_prefix(submission_uuid),
            'q1': 'audio_conversion_test_clip.3gp',
            'q2': 'audio_conversion_test_image.jpg',
            '_submitted_by': 'someuser',
        }
        asset.deployment.mock_submissions([submission])

        # Simulate editing the submission:
        # - fetch the original XML
        # - generate a new snapshot
        # - inject rootUuid and deprecatedID in XML
        instance = Instance.objects.get(root_uuid=remove_uuid_prefix(submission_uuid))
        submission_xml = instance.xml
        submission_json = asset.deployment.get_submission(
            instance.pk, asset.owner, format_type='json'
        )
        xml_parsed = fromstring_preserve_root_xmlns(submission_xml)
        xml_root_node_name = xml_parsed.tag

        snapshot = asset.snapshot(
            regenerate=True,
            version_uid=version_uid,
            submission_uuid=remove_uuid_prefix(submission_json['meta/rootUuid']),
            root_node_name=xml_root_node_name,
        )

        edit_submission_xml(
            xml_parsed, 'meta/deprecatedID', submission_json['meta/instanceID']
        )
        edit_submission_xml(
            xml_parsed, 'meta/rootUuid', submission_json['meta/rootUuid']
        )
        new_submission_uuid = str(uuid.uuid4())
        edit_submission_xml(xml_parsed, 'meta/instanceID', new_submission_uuid)
        edited_submission = xml_tostring(xml_parsed)

        # Submit the edited XML in multiple POSTs, simulating Enketo behavior.
        # Enketo splits large submissions into chunks (max 10 MB per request).
        # Here we simulate that by sending one attachment per request.
        url = reverse(
            self._get_endpoint('assetsnapshot-submission-openrosa'),
            args=(snapshot.uid,),
        )

        attachments = [
            'audio_conversion_test_clip.3gp',
            'audio_conversion_test_image.jpg',
        ]

        for idx, attachment in enumerate(attachments):
            attachment_path = os.path.join(
                settings.BASE_DIR, 'kpi', 'fixtures', 'attachments', attachment
            )
            with open(attachment_path, 'rb') as f:
                data = {'xml_submission_file': ContentFile(edited_submission)}
                files = {attachment: f.read()}
                response = self.client.post(url, data, files=files)

                # The first POST creates the edited submission (201) with one
                # attachment, the second attaches the file to the submission (202).
                assert response.status_code == (
                    status.HTTP_201_CREATED if idx == 0 else status.HTTP_202_ACCEPTED
                )

    def test_edit_submission_without_root_uuid(self):
        # Old submissions may have `root_uuid = None` because this is a relatively new
        # feature. Only recent submissions have their `root_uuid` set at the time of
        # saving.
        # For legacy data, we must fall back to `uuid` when `root_uuid` is null,
        # until long-running migration 0005 has completed and populated missing values.

        root_uuid = remove_uuid_prefix(self.submission['_uuid'])

        instance = Instance.objects.get(root_uuid=root_uuid)

        # Simulate a legacy submission by clearing the root_uuid
        Instance.objects.filter(pk=instance.pk).update(root_uuid=None)

        self._simulate_edit_submission(instance)

    def test_edit_submission_twice(self):
        # Ensure that double edit still work if we use `root_uuid` to identify
        # the edited submission
        self.test_edit_submission_without_root_uuid()
        root_uuid = remove_uuid_prefix(self.submission['_uuid'])
        instance = Instance.objects.get(root_uuid=root_uuid)
        assert 'deprecatedID' in instance.xml
        self._simulate_edit_submission(instance)

    def test_edit_submission_with_newer_version_records_form_versions(self):
        """
        A submission collected with one version and edited while a newer one is
        deployed must end up tagged with both, oldest first.
        """

        original_version_uid = self.asset.latest_deployed_version.uid
        instance = Instance.objects.get(
            root_uuid=remove_uuid_prefix(self.submission['_uuid'])
        )
        # A submission that never spanned two versions carries no lineage
        assert META_FORM_VERSIONS not in self._get_submission(instance)

        self.asset.content['survey'].append(
            {'type': 'note', 'name': 'n', 'label': ['A new note']}
        )
        self.asset.save()
        self.asset.deploy(active=True)
        self.asset.save()
        new_version_uid = self.asset.latest_deployed_version.uid
        assert new_version_uid != original_version_uid

        self._simulate_edit_submission(instance)

        assert self._get_submission(instance)[META_FORM_VERSIONS] == (
            f'{original_version_uid} {new_version_uid}'
        )

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    @override_config(USAGE_LIMIT_ENFORCEMENT=True)
    @mock.patch(
        'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances'  # noqa: E501
    )
    def test_edit_submission_ignores_usage_limit_enforcement(self, mock_usage):
        mock_balances = {
            UsageType.STORAGE_BYTES: {
                'exceeded': True,
            },
            UsageType.SUBMISSION: {
                'exceeded': True,
            },
        }
        mock_usage.return_value = mock_balances
        root_uuid = remove_uuid_prefix(self.submission['_uuid'])
        instance = Instance.objects.get(root_uuid=root_uuid)
        self._simulate_edit_submission(instance)

    def test_submitted_by_persist_after_edit(self):
        root_uuid = remove_uuid_prefix(self.submission['_uuid'])
        instance = Instance.objects.get(root_uuid=root_uuid)
        original_submitted_by = instance.parsed_instance.submitted_by

        # Edit the submission
        self._simulate_edit_submission(instance)

        # Ensure the `_submitted_by` field remains unchanged after edit
        instance.refresh_from_db()
        assert instance.parsed_instance.submitted_by == original_submitted_by

    def test_submitted_by_persists_for_shared_submitter(self):
        """
        Test that the `_submitted_by` field remains correct when:

        1. Share the project with anotheruser
        2. Make anotheruser submit data to the shared project
        3. Delete the submitting user
        4. Edit the submission
        5. Bulk update the same submission
        6. Ensure the `_submitted_by` field remains correct throughout
        the process.
        """
        # 1. Share the project with anotheruser
        self.asset.assign_perm(self.anotheruser, PERM_ADD_SUBMISSIONS)

        # 2. Make anotheruser submit data to the shared project
        submission_uuid = str(uuid.uuid4())
        version_uid = self.asset.latest_deployed_version.uid
        submission = {
            '__version__': version_uid,
            'meta/instanceID': add_uuid_prefix(submission_uuid),
            '_uuid': submission_uuid,
            '_submitted_by': self.anotheruser.username,
            'q1': 'initial value',
        }
        self.asset.deployment.mock_submissions([submission])
        root_uuid = remove_uuid_prefix(submission['_uuid'])
        instance = Instance.objects.get(root_uuid=root_uuid)

        # Simulate old submission that does not have submitted_by stored
        ParsedInstance.objects.filter(instance=instance).update(submitted_by=None)
        deleted_username = self.anotheruser.username

        # 3. Delete the submitting user
        self.anotheruser.delete()

        # After deletion, the submission detail should still show the username
        detail_url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={'uid_asset': self.asset.uid, 'pk': instance.pk},
        )
        response = self.client.get(detail_url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data['_submitted_by'] == deleted_username

        # 4. Edit the submission
        self._simulate_edit_submission(instance)

        # Ensure the edited submission still shows the original submitted_by
        response = self.client.get(detail_url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data['_submitted_by'] == deleted_username

        # Ensure ProjectHistoryLog has the correct submitted_by
        ph_edit = (
            ProjectHistoryLog.objects.filter(
                metadata__submission__root_uuid=instance.root_uuid,
            )
            .order_by('-date_created')
            .first()
        )
        assert ph_edit.metadata['submission']['submitted_by'] == deleted_username

        # 5. Bulk update the same submission
        bulk_url = reverse(
            self._get_endpoint('submission-bulk'),
            kwargs={'uid_asset': self.asset.uid},
        )
        payload = {
            'payload': {
                'submission_ids': [instance.pk],
                'data': {'q1': 'bulk-updated value'},
            }
        }
        response = self.client.patch(bulk_url, data=payload, format='json')
        assert response.status_code == status.HTTP_200_OK

        # Ensure the updated submission still shows the original submitted_by
        response = self.client.get(detail_url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data['_submitted_by'] == deleted_username

        # Ensure ProjectHistoryLog has the correct submitted_by
        ph_bulk = (
            ProjectHistoryLog.objects.filter(
                metadata__submission__root_uuid=instance.root_uuid,
            )
            .order_by('-date_created')
            .first()
        )
        assert ph_bulk.metadata['submission']['submitted_by'] == deleted_username

    @data(
        # Both root_uuid are null
        (True, True),
        # Original root_uuid is null, duplicate has a value
        (True, False),
        # Original root_uuid has a value, duplicate is null
        (False, True),
        # Both root_uuid have values
        (False, False),
    )
    @unpack
    def test_cannot_edit_duplicate_submissions(
        self, orig_root_uuid_is_null, duplicate_root_uuid_is_null
    ):
        """
        Test editing submissions when duplicate instances exist with the same UUID.

        A duplicate submission exists with the same UUID.
        This test covers four scenarios based on the root_uuid values:
        - Both original and duplicate have null root_uuid (legacy submissions)
        - Original has null root_uuid, duplicate has a value
        - Original has a value, duplicate has null root_uuid
        - Both have non-null root_uuid values

        In all cases, attempting to get the edit link should return 409 CONFLICT
        because the system cannot safely determine which submission to edit.
        """

        # Get the current submission's UUID
        submission_uuid = remove_uuid_prefix(self.submission['_uuid'])

        if orig_root_uuid_is_null:
            # Set the original submission's root_uuid to null to simulate legacy data
            Instance.objects.filter(pk=self.submission['_id']).update(root_uuid=None)

        # Create a duplicate instance with the same UUID
        different_root_uuid = str(uuid.uuid4())
        duplicate = Instance.objects.create(
            xml=self.asset.deployment.get_submission(
                self.submission['_id'], self.asset.owner, SUBMISSION_FORMAT_TYPE_XML
            ),
            user=self.someuser,
            xform_id=self.asset.deployment.xform_id,
            uuid=submission_uuid,
            root_uuid=different_root_uuid
        )
        ParsedInstance.objects.create(instance=duplicate)

        if duplicate_root_uuid_is_null:
            # Set the duplicate submission's root_uuid to null to simulate legacy data
            Instance.objects.filter(pk=duplicate.pk).update(root_uuid=None)

        # Verify we have 2 instances with the same UUID
        assert (
            Instance.objects.filter(
                uuid=submission_uuid,
                xform_id=self.asset.deployment.xform_id,
            ).count()
            == 2
        )

        # Attempt to get the edit link - should fail with 409
        submission_edit_link_url = reverse(
            self._get_endpoint('submission-enketo-edit'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )

        response = self.client.get(submission_edit_link_url, {'format': 'json'})
        assert response.status_code == status.HTTP_409_CONFLICT
        assert 'cannot be edited' in response.data['detail']

        # Sanity check! Try with the duplicate - should get the same result
        submission_edit_link_url = reverse(
            self._get_endpoint('submission-enketo-edit'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': duplicate.pk,
            },
        )
        response = self.client.get(submission_edit_link_url, {'format': 'json'})
        assert response.status_code == status.HTTP_409_CONFLICT
        assert 'cannot be edited' in response.data['detail']

    def _get_submission(self, instance: Instance) -> dict:
        """
        Read the submission back through the API, which is what this test is
        about, rather than off the `Instance.json` column.
        """

        response = self.client.get(self.submission_list_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK
        return next(
            submission
            for submission in response.data['results']
            if submission['_id'] == instance.pk
        )


class SubmissionViewApiTests(SubmissionViewTestCaseMixin, BaseSubmissionTestCase):

    def setUp(self):
        super().setUp()
        self._add_submissions()
        self.submission = self.submissions_submitted_by_someuser[0]
        self.submission_view_link_url = reverse(
            self._get_endpoint('submission-enketo-view'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )
        self.submission_view_redirect_url = reverse(
            self._get_endpoint('submission-enketo-view-redirect'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )
        assert 'redirect' in self.submission_view_redirect_url

    @responses.activate
    def test_get_view_link_submission_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can get enketo view link
        """
        self._get_view_link()

    @responses.activate
    def test_get_view_submission_redirect_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can get enketo view link
        """
        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_VIEW_INSTANCE_ENDPOINT}'
        )

        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_view_instance_response,
            content_type='application/json',
        )

        response = self.client.get(
            self.submission_view_redirect_url, {'format': 'json'}
        )
        assert response.status_code == status.HTTP_302_FOUND
        assert (
            response.url
            == f"{settings.ENKETO_URL}/view/{self.submission['_uuid']}"
        )

    def test_get_view_link_submission_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared publicly.
        anonymous cannot view the project, therefore cannot retrieve enketo link.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        response = self.client.get(self.submission_view_link_url, {'format': 'json'})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_cannot_get_view_link_submission_not_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared.
        anotheruser cannot view the project, therefore cannot retrieve enketo link.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.get(self.submission_view_link_url, {'format': 'json'})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    @responses.activate
    def test_get_view_link_submission_shared_with_view_only_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has 'view_submissions' permissions.
        anotheruser can retrieve enketo view link.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)

        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_VIEW_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_view_instance_response,
            content_type='application/json',
        )

        response = self.client.get(self.submission_view_link_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK

    @responses.activate
    def test_get_view_link_with_partial_perms_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has partial view permissions on someuser's data
        anotheruser can only view their own data
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_VIEW_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        # Allow anotheruser to view their own data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try first submission submitted by unknown
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-enketo-view'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )

        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try second submission submitted by anotheruser
        submission = self.submissions_submitted_by_anotheruser[0]
        url = reverse(
            self._get_endpoint('submission-enketo-view'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )

        ee_url = (
            f'{settings.ENKETO_URL}/{settings.ENKETO_VIEW_INSTANCE_ENDPOINT}'
        )
        # Mock Enketo response
        responses.add_callback(
            responses.POST, ee_url,
            callback=enketo_view_instance_response,
            content_type='application/json',
        )

        response = self.client.get(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        expected_response = {
            'url': f"{settings.ENKETO_URL}/view/{submission['_uuid']}",
            'version_uid': self.asset.latest_deployed_version.uid,
        }
        self.assertEqual(response.data, expected_response)


class SubmissionDuplicateBaseApiTests(BaseSubmissionTestCase):

    def setUp(self):
        super().setUp()
        self.asset.advanced_features = {
            'translation': {
                'values': ['q1'],
                'languages': ['tx1', 'tx2'],
            },
            'transcript': {
                'values': ['q1'],
            }
        }
        current_time = datetime.now(tz=ZoneInfo('UTC')).isoformat('T', 'milliseconds')
        self._add_submissions(other_fields={'start': current_time, 'end': current_time})

        self.submission = self.submissions_submitted_by_someuser[0]
        self.submission_url = reverse(
            self._get_endpoint('submission-duplicate'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )

    def _check_duplicate(self, response, submission: dict = None):
        """
        Given `submission`, the source submission, and `response`, as returned
        by a request to duplicate `submission`, verify that the new, duplicate
        submission has the expected attributes
        """
        submission = submission if submission else self.submission
        duplicate_submission = response.data

        expected_next_id = max(sub['_id'] for sub in self.submissions) + 1
        assert submission['_id'] != duplicate_submission['_id']
        assert duplicate_submission['_id'] == expected_next_id

        assert submission['meta/instanceID'] != duplicate_submission['meta/instanceID']
        assert submission['start'] != duplicate_submission['start']
        assert submission['end'] != duplicate_submission['end']


class SubmissionDuplicateWithXMLNamespaceApiTests(SubmissionDuplicateBaseApiTests):

    def setUp(self):
        with mock.patch(
            'kpi.deployment_backends.mock_backend.dict2xform'
        ) as mock_dict2xform:
            mock_dict2xform.side_effect = dict2xform_with_namespace
            super().setUp()

    def test_duplicate_submission_with_xml_namespace(self):

        submission_xml = self.asset.deployment.get_submissions(
            user=self.asset.owner,
            format_type=SUBMISSION_FORMAT_TYPE_XML,
            submission_ids=[self.submission['_id']],
        )[0]
        assert 'xmlns="http://opendatakit.org/submissions"' in submission_xml
        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_201_CREATED
        self._check_duplicate(response)


class SubmissionDuplicateApiTests(
    SubmissionEditTestCaseMixin, SubmissionDuplicateBaseApiTests
):

    def setUp(self):
        super().setUp()

    def test_duplicate_submission_as_owner_allowed(self):
        """
        someuser is the owner of the project.
        someuser is allowed to duplicate their own data
        """
        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_201_CREATED
        self._check_duplicate(response)

    def test_duplicate_submission_with_xml_encoding(self):
        submission_xml = self.asset.deployment.get_submissions(
            user=self.asset.owner,
            format_type=SUBMISSION_FORMAT_TYPE_XML,
            submission_ids=[self.submission['_id']],
        )[0]
        assert submission_xml.startswith('<?xml version="1.0" encoding="utf-8"?>')
        self.test_duplicate_submission_as_owner_allowed()

    def test_duplicate_submission_without_xml_encoding(self):
        submission_xml = self.asset.deployment.get_submissions(
            user=self.asset.owner,
            format_type=SUBMISSION_FORMAT_TYPE_XML,
            submission_ids=[self.submission['_id']],
        )[0]
        assert submission_xml.startswith('<?xml version="1.0" encoding="utf-8"?>')
        Instance.objects.filter(pk=self.submission['_id']).update(
            xml=submission_xml.replace('<?xml version="1.0" encoding="utf-8"?>', '')
        )
        self.test_duplicate_submission_as_owner_allowed()

    def test_duplicate_submission_as_anotheruser_not_allowed(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser has no access to someuser's data and someuser's data existence
        should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_duplicate_submission_as_anonymous_not_allowed(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anonymous has no access to someuser's data and someuser's data existence
        should not be revealed.
        """
        self.client.logout()
        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_cannot_duplicate_submission_as_anotheruser_with_view_perm(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser.
        anotheruser has only view submissions permission, therefore cannot
        edit/duplicate someuser's data.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_duplicate_submission_as_anotheruser_with_change_perm_allowed(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser.
        anotheruser has edit submissions permission. They can edit/duplicate
        someuser's data.
        """
        self.asset.assign_perm(self.anotheruser, PERM_CHANGE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_201_CREATED
        self._check_duplicate(response)

    def test_cannot_duplicate_submission_as_anotheruser_with_view_add_perms(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser.
        anotheruser has view and add submissions permissions.
        Change and Add submission permissions are needed to duplicate.
        They cannot duplicate someuser's data.
        """
        for perm in [PERM_VIEW_SUBMISSIONS, PERM_ADD_SUBMISSIONS]:
            self.asset.assign_perm(self.anotheruser, perm)
        self.client.force_login(self.anotheruser)
        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_duplicate_submission_as_anotheruser_with_partial_perms(self):
        """
        someuser is the owner of the project.
        The project is partially shared with anotheruser.
        anotheruser has partial change submissions permissions.
        They can edit/duplicate their own data only.
        """
        self.client.force_login(self.anotheruser)

        partial_perms = {
            PERM_CHANGE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        # Allow anotheruser to duplicate someuser's data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try first submission submitted by unknown
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-duplicate'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.post(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try second submission submitted by anotheruser
        submission = self.submissions_submitted_by_anotheruser[0]
        url = reverse(
            self._get_endpoint('submission-duplicate'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.post(url, {'format': 'json'})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self._check_duplicate(response, submission)

    def test_duplicate_submission_with_extras(self):
        dummy_extra = {
            '_version': '20250820',
            'q1': {
                'manual_transcription': {
                    '_dateCreated': '2025-01-01T00:00:00Z',
                    '_dateModified': '2025-01-01T00:00:00Z',
                    '_versions': [
                        {
                            '_dateCreated': '2025-01-01T00:00:00Z',
                            '_dateAccepted': '2025-01-01T00:00:00Z',
                            '_data': {
                                'value': 'dummy transcription',
                                'langaugeCode': 'en',
                            },
                            '_uuid': '12345',
                        }
                    ],
                },
                'manual_translation': {
                    '_dateCreated': '2025-01-01T00:00:00Z',
                    '_dateModified': '2025-01-01T00:00:00Z',
                    '_versions': [
                        {
                            '_dateCreated': '2025-01-01T00:00:00Z',
                            '_dateAccepted': '2025-01-01T00:00:00Z',
                            '_data': {
                                'value': 'dummy translation',
                                'langaugeCode': 'xx',
                            },
                            '_uuid': '678910',
                        }
                    ],
                },
            },
        }
        SubmissionSupplement.objects.create(
            submission_uuid=self.submission['_uuid'],
            asset=self.asset,
            content=dummy_extra,
        )
        response = self.client.post(self.submission_url, {'format': 'json'})
        duplicated_submission = response.data
        duplicated_extra = self.asset.submission_extras.filter(
            submission_uuid=duplicated_submission['_uuid']
        ).first()
        assert (
            duplicated_extra.content['q1']['manual_translation']['_versions'][0][
                '_data'
            ]['value']
            == dummy_extra['q1']['manual_translation']['_versions'][0]['_data']['value']
        )
        assert (
            duplicated_extra.content['q1']['manual_transcription']['_versions'][0][
                '_data'
            ]['value']
            == dummy_extra['q1']['manual_transcription']['_versions'][0]['_data'][
                'value'
            ]
        )

    def test_duplicate_edited_submission(self):
        """
        someuser is the owner of the project.
        someuser is allowed to duplicate their own data
        """
        deployment = self.asset.deployment
        instance = Instance.objects.get(root_uuid=self.submission['_uuid'])
        self._simulate_edit_submission(instance)

        submission = deployment.get_submission(instance.pk, self.asset.owner)
        assert deployment.SUBMISSION_DEPRECATED_UUID_XPATH in submission

        response = self.client.post(self.submission_url, {'format': 'json'})
        assert response.status_code == status.HTTP_201_CREATED
        self._check_duplicate(response)

        duplicated_instance = Instance.objects.get(
            root_uuid=remove_uuid_prefix(
                response.data[deployment.SUBMISSION_ROOT_UUID_XPATH]
            )
        )
        # `rootUuid` should be present in MongoDB but different from the source, but
        # should not be present in the duplicated submission XML
        assert (
            submission[deployment.SUBMISSION_ROOT_UUID_XPATH]
            != response.data[deployment.SUBMISSION_ROOT_UUID_XPATH]
        )
        assert 'rootUuid' not in duplicated_instance.xml
        # `deprecatedID` should not be present in MongoDB, neither in the duplicated
        # submission XML
        assert deployment.SUBMISSION_DEPRECATED_UUID_XPATH not in response.data
        assert 'deprecatedID' not in duplicated_instance.xml

    def test_duplicate_submission_attachment_uses_own_root_uuid(self):
        """
        The duplicate's attachment must be stored under a folder named
        after the duplicate's own root_uuid, not the source submission's.
        """
        submission = {
            '__version__': self.asset.latest_deployed_version.uid,
            'q1': 'foo',
            'meta/instanceID': f'uuid:{uuid.uuid4()}',
            '_attachments': [{'filename': 'IMG_4266-11_38_22.jpg'}],
        }
        self.asset.deployment.mock_submissions([submission])

        source_instance = Instance.objects.get(pk=submission['_id'])
        source_attachment = source_instance.attachments.get()
        assert (
            source_attachment.media_file.name.split('/')[-2]
            == source_instance.root_uuid
        )

        url = reverse(
            self._get_endpoint('submission-duplicate'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.post(url, {'format': 'json'})
        assert response.status_code == status.HTTP_201_CREATED

        duplicated_instance = Instance.objects.get(pk=response.data['_id'])
        duplicated_attachment = duplicated_instance.attachments.get()

        assert duplicated_instance.root_uuid != source_instance.root_uuid
        assert (
            duplicated_attachment.media_file.name.split('/')[-2]
            == duplicated_instance.root_uuid
        )
        assert (
            duplicated_attachment.media_file.name != source_attachment.media_file.name
        )


class BulkUpdateSubmissionsApiTests(BaseSubmissionTestCase):

    def setUp(self):
        super().setUp()
        self._add_submissions()
        self.submission_url = reverse(
            self._get_endpoint('submission-bulk'),
            kwargs={
                'uid_asset': self.asset.uid,
            },
        )

        submissions = self.submissions_submitted_by_someuser
        self.updated_submission_data = {
            'submission_ids': [rs['_id'] for rs in submissions],
            'data': {
                'q1': 'Updated value',
                'q_new': 'A new question and value'
            },
        }

        self.submitted_payload = {
            'payload': self.updated_submission_data
        }

    def _check_bulk_update(self, response):
        submission_ids = self.updated_submission_data['submission_ids']
        # Check that the number of ids given matches the number of successful
        assert len(submission_ids) == response.data['successes']

    def test_bulk_update_submissions_allowed_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can bulk update their own data.
        """
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK
        self._check_bulk_update(response)

        # Not really testing the API, but let's validate everything is in place
        # with the ORM, i.e.: instance.xml contains a <meta/rootUuid> node that matches
        # with instance.root_uuid
        instances = Instance.objects.filter(
            pk__in=self.updated_submission_data['submission_ids']
        )
        for instance in instances:
            for result in response.data['results']:
                if result['uuid'] == instance.uuid:
                    assert instance.root_uuid == result['root_uuid']
                    xml_parsed = fromstring_preserve_root_xmlns(instance.xml)
                    root_uuid = xml_parsed.find(
                        self.asset.deployment.SUBMISSION_ROOT_UUID_XPATH
                    )
                    assert root_uuid is not None
                    assert result['root_uuid'] == remove_uuid_prefix(
                        root_uuid.text
                    )
                    break

    def test_bulk_update_submissions_records_form_versions(self):
        """
        A bulk edit performed while a newer version is deployed must tag the
        submissions with both versions, oldest first.
        """

        original_version_uid = self.asset.latest_deployed_version.uid

        self.asset.content['survey'].append(
            {'type': 'note', 'name': 'n', 'label': ['A new note']}
        )
        self.asset.save()
        self.asset.deploy(active=True)
        self.asset.save()
        new_version_uid = self.asset.latest_deployed_version.uid
        assert new_version_uid != original_version_uid

        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK
        self._check_bulk_update(response)

        response = self.client.get(self.submission_list_url, {'format': 'json'})
        assert response.status_code == status.HTTP_200_OK

        edited_ids = self.updated_submission_data['submission_ids']
        edited = [s for s in response.data['results'] if s['_id'] in edited_ids]
        assert len(edited) == len(edited_ids)
        for submission in edited:
            assert submission[META_FORM_VERSIONS] == (
                f'{original_version_uid} {new_version_uid}'
            )

    @pytest.mark.skipif(
        not settings.STRIPE_ENABLED, reason='Requires stripe functionality'
    )
    @override_config(USAGE_LIMIT_ENFORCEMENT=True)
    @mock.patch(
        'kobo.apps.openrosa.libs.utils.logger_tools.ServiceUsageCalculator.get_usage_balances'  # noqa: E501
    )
    def test_bulk_update_submissions_ignores_limit_enforcement(self, mock_usage):
        mock_balances = {
            UsageType.STORAGE_BYTES: {
                'exceeded': True,
            },
            UsageType.SUBMISSION: {
                'exceeded': True,
            },
        }
        mock_usage.return_value = mock_balances
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK
        self._check_bulk_update(response)

    @pytest.mark.skip(
        reason=(
            'Useless with the current implementation of'
            ' MockDeploymentBackend.duplicate_submission()'
        )
    )
    def test_bulk_update_submissions_with_xml_encoding(self):
        submission = self.submissions[
            self.updated_submission_data['submission_ids'][-1]
        ]
        submission_xml = self.asset.deployment.get_submissions(
            user=self.asset.owner,
            format_type=SUBMISSION_FORMAT_TYPE_XML,
            submission_ids=[submission['_id']],
        )[0]
        assert submission_xml.startswith('<?xml version="1.0" encoding="utf-8"?>')
        self.test_bulk_update_submissions_allowed_as_owner()

    @pytest.mark.skip(
        reason=(
            'Useless with the current implementation of'
            ' MockDeploymentBackend.duplicate_submission()'
        )
    )
    def test_bulk_update_submissions_with_xml_namespace(self):
        with mock.patch(
            'kpi.deployment_backends.mock_backend.dict2xform'
        ) as mock_dict2xform:
            mock_dict2xform.side_effect = dict2xform_with_namespace
            submission = self.submissions[
                self.updated_submission_data['submission_ids'][-1]
            ]
            submission_xml = self.asset.deployment.get_submissions(
                user=self.asset.owner,
                format_type=SUBMISSION_FORMAT_TYPE_XML,
                submission_ids=[submission['_id']],
            )[0]
            assert (
                'xmlns="http://opendatakit.org/submissions"' in submission_xml
            )
            self.test_bulk_update_submissions_allowed_as_owner()

    def test_cannot_bulk_update_submissions_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser cannot access someuser's data.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_cannot_bulk_update_submissions_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anonymous cannot access someuser's data.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_cannot_bulk_update_submissions_as_anotheruser_with_view_perm(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser
        anotheruser can only view someuser's data, therefore they cannot bulk
        update someuser's data
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_bulk_update_submissions_as_anotheruser_with_change_perm(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser
        anotheruser can edit view someuser's data
        """
        self.asset.assign_perm(self.anotheruser, PERM_CHANGE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK
        self._check_bulk_update(response)

    def test_bulk_update_submissions_as_anotheruser_with_partial_perms(self):
        """
        someuser is the owner of the project.
        The project is partially shared with anotheruser
        anotheruser can only edit their own data.
        """
        self.client.force_login(self.anotheruser)

        # Allow anotheruser to update their own data
        partial_perms = {
            PERM_CHANGE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }

        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )

        # Try to update all submissions, but anotheruser is allowed to update
        # their own submissions only.
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

        # Update some of another's submissions
        submissions = self.submissions_submitted_by_anotheruser
        self.updated_submission_data['submission_ids'] = [
            rs['_id'] for rs in submissions
        ]
        response = self.client.patch(
            self.submission_url, data=self.submitted_payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK
        self._check_bulk_update(response)

    def test_bulk_update_repeat_group_edits_rows_in_place(self):
        instance = self._add_submission_with_repeat_group()

        response = self._bulk_update_instance(
            instance,
            {
                'household/member': [
                    {'household/member/age': '31'},
                    {'household/member/age': '42'},
                    {'household/member/name': 'Cleo'},
                ]
            },
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data['successes'] == 1
        assert self._get_members(response.data['results'][0]['uuid']) == [
            {'name': 'Ann', 'age': '31'},
            {'name': 'Bob', 'age': '42'},
            {'name': 'Cleo'},
        ]

    def test_bulk_update_rejects_repeat_row_without_full_paths(self):
        instance = self._add_submission_with_repeat_group()

        response = self._bulk_update_instance(
            instance, {'household/member': [{'age': '31'}]}
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'household/member/' in str(response.data['results'][0]['message'])
        instance.refresh_from_db()
        assert '<age>30</age>' in instance.xml

    def test_bulk_update_rejects_repeat_index_that_skips_rows(self):
        instance = self._add_submission_with_repeat_group()

        response = self._bulk_update_instance(
            instance, {'household/member[5]/age': '31'}
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'repetitions' in str(response.data['results'][0]['message'])
        instance.refresh_from_db()
        assert 'member[5]' not in instance.xml

    def _add_submission_with_repeat_group(self) -> Instance:
        submission = {
            '__version__': self.asset.latest_deployed_version.uid,
            'household/member': [
                {'household/member/name': 'Ann', 'household/member/age': '30'},
                {'household/member/name': 'Bob', 'household/member/age': '41'},
            ],
        }
        self.asset.deployment.mock_submissions([submission])
        return Instance.objects.get(pk=submission['_id'])

    def _bulk_update_instance(self, instance: Instance, data: dict):
        payload = {'submission_ids': [instance.pk], 'data': data}
        return self.client.patch(
            self.submission_url, data={'payload': payload}, format='json'
        )

    def _get_members(self, instance_uuid: str) -> list[dict]:
        instance = Instance.objects.get(uuid=instance_uuid)
        xml_parsed = fromstring_preserve_root_xmlns(instance.xml)
        return [
            {child.tag: child.text for child in member}
            for member in xml_parsed.findall('household/member')
        ]


class SubmissionValidationStatusApiTests(
    SubmissionValidationStatusTestCaseMixin, BaseSubmissionTestCase
):

    def setUp(self):
        super().setUp()
        self._add_submissions()
        self.submission = self.submissions_submitted_by_someuser[0]
        self.validation_status_url = reverse(
            self._get_endpoint('submission-validation-status'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': self.submission['_id'],
            },
        )

    def test_retrieve_status_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can retrieve status of their own submissions
        """
        response = self.client.get(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {})

    def test_cannot_retrieve_status_of_not_shared_submission_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser has no access to someuser's data.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.get(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_retrieve_status_of_shared_submission_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser.
        anotheruser has view submissions permissions on someuser's data.
        anotheruser can view validation status of submissions.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VIEW_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.get(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {})

    def test_cannot_retrieve_status_of_shared_submission_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anonymous has no access to someuser's data.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        response = self.client.get(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_status_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can delete the validation status of submissions
        """
        self._update_status('someuser')
        self._delete_status()

    def test_cannot_delete_status_of_not_shared_submission_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser has no access to someuser's data, therefore cannot delete
        validation status.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.delete(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_status_of_shared_submission_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser
        anotheruser has validate submission permission.
        anotheruser can delete validation status of the project.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VALIDATE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        response = self.client.delete(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        # Ensure delete worked.
        response = self.client.get(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {})

    def test_cannot_delete_status_of_not_shared_submission_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anonymous cannot change validation statuses.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        response = self.client.delete(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_status_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can update validation status.
        """
        self._update_status('someuser')

    def test_cannot_edit_status_of_not_shared_submission_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser has no access to someuser's submissions and therefore, cannot
        validate them.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        response = self.client.patch(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_status_of_shared_submission_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser.
        anotheruser has validate submission permission.
        anotheruser can edit validation status of the project.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VALIDATE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        data = {
            'validation_status.uid': 'validation_status_not_approved'
        }
        response = self.client.patch(self.validation_status_url, data=data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Ensure update worked.
        response = self.client.get(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['by_whom'], 'anotheruser')
        self.assertEqual(response.data['uid'], data['validation_status.uid'])

    def test_cannot_edit_status_of_not_shared_submission_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anonymous has no access to someuser's submissions and therefore, cannot
        validate them.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        response = self.client.patch(self.validation_status_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_status_with_partial_perms_as_anotheruser(self):
        """
        someuser is the owner of the project.
        anotheruser has partial access to someuser's data.
        anotheruser can only view and validate their data.
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_VALIDATE_SUBMISSIONS: [{'_submitted_by': 'anotheruser'}]
        }
        # Allow anotheruser to validate someuser's data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )
        data = {
            'validation_status.uid': 'validation_status_not_approved'
        }

        # Try first submission submitted by unknown
        submission = self.submissions_submitted_by_unknownuser[0]
        url = reverse(
            self._get_endpoint('submission-validation-status'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.patch(url, data=data)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try second submission submitted by anotheruser
        submission = self.submissions_submitted_by_anotheruser[0]
        url = reverse(
            self._get_endpoint('submission-validation-status'),
            kwargs={
                'uid_asset': self.asset.uid,
                'pk': submission['_id'],
            },
        )
        response = self.client.patch(url, data=data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Ensure update worked.
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['by_whom'], 'anotheruser')
        self.assertEqual(response.data['uid'], data['validation_status.uid'])


class SubmissionValidationStatusesApiTests(
    SubmissionValidationStatusTestCaseMixin, BaseSubmissionTestCase
):

    def setUp(self):
        super().setUp()
        self._add_submissions()
        self.validation_statuses_url = reverse(
            self._get_endpoint('submission-validation-statuses'),
            kwargs={'uid_asset': self.asset.uid, 'format': 'json'},
        )
        self.submission_list_url = reverse(
            self._get_endpoint('submission-list'),
            kwargs={'uid_asset': self.asset.uid, 'format': 'json'},
        )

        self._validate_statuses(empty=True)
        self._update_statuses(status_uid='validation_status_not_approved')

    def test_all_validation_statuses_applied(self):
        self._validate_statuses(
            uid='validation_status_not_approved', username='someuser'
        )

    def test_cannot_set_validation_statuses_of_another_project(self):
        """
        someuser must not be able to set the validation status of another
        project's submissions by passing foreign ids to their own project
        endpoint. The whole batch is rejected (400).
        """
        foreign_ids = self._create_other_project_with_submissions()
        assert len(foreign_ids) == 2

        self.client.force_login(self.someuser)
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
                'submission_ids': foreign_ids,
            }
        }
        response = self.client.patch(
            self.validation_statuses_url, data=data, format='json'
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

        # The foreign submissions must not have been updated
        for instance in Instance.objects.filter(id__in=foreign_ids):
            assert instance.validation_status in ({}, None)

    def test_delete_all_statuses_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can bulk delete the status of all their submissions.
        """
        response = self._delete_statuses()
        count = self._deployment.calculated_submission_count(self.someuser)
        expected_response = {'detail': f'{count} submissions have been updated'}
        assert response.data == expected_response

    def test_delete_some_statuses_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can bulk delete the status of some of their submissions.
        """
        submission_id = self.submissions_submitted_by_someuser[0]['_id']
        data = {
            'payload': {
                'validation_status.uid': None,
                'submission_ids': [submission_id]
            }
        }
        response = self.client.delete(self.validation_statuses_url,
                                      data=data,
                                      format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        count = self._deployment.calculated_submission_count(
            self.someuser, submission_ids=[submission_id]
        )
        expected_response = {'detail': f'{count} submissions have been updated'}
        self.assertEqual(response.data, expected_response)

        # Ensure update worked.
        response = self.client.get(self.submission_list_url)
        for submission in response.data['results']:
            if submission['_id'] == submission_id:
                self.assertEqual(submission['_validation_status'], {})
            else:
                self.assertNotEqual(submission['_validation_status'], {})

        # TODO Test with `query` when Mockbackend support Mongo queries

    def test_delete_status_of_not_shared_submissions_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser has no access to someuser's submissions and therefore, cannot
        bulk delete the validation status of them.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        data = {
            'payload': {
                'validation_status.uid': None,
                'confirm': True,
            }
        }
        response = self.client.delete(self.validation_statuses_url,
                                      data=data,
                                      format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_status_of_shared_submissions_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser.
        anotheruser can bulk delete all someuser's submission validation statues
        at once
        """

        self.asset.assign_perm(self.anotheruser, PERM_VALIDATE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        data = {
            'payload': {
                'validation_status.uid': None,
                'confirm': True,
            }
        }
        response = self.client.delete(self.validation_statuses_url,
                                      data=data,
                                      format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        count = self._deployment.calculated_submission_count(self.anotheruser)
        expected_response = {'detail': f'{count} submissions have been updated'}
        self.assertEqual(response.data, expected_response)

        # Ensure update worked.
        response = self.client.get(self.submission_list_url)
        for submission in response.data['results']:
            self.assertEqual(submission['_validation_status'], {})

    def test_delete_all_statuses_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anonymous has no access to someuser's submissions and therefore, cannot
        bulk delete the validation status of them.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        data = {
            'payload': {
                'validation_status.uid': None,
                'confirm': True,
            }
        }
        response = self.client.delete(self.validation_statuses_url,
                                      data=data,
                                      format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_all_submission_validation_statuses_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can edit all validation statuses at once.
        `confirm=true` must be sent when the request alters all the submissions
        at once.
        """
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
            }
        }
        response = self.client.patch(self.validation_statuses_url,
                                     data=data,
                                     format='json')
        # `confirm` must be sent within payload (when all submissions are
        # modified). Otherwise, a ValidationError is raised
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        data['payload']['confirm'] = True
        response = self.client.patch(self.validation_statuses_url,
                                     data=data,
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        count = self._deployment.calculated_submission_count(self.someuser)
        expected_response = {'detail': f'{count} submissions have been updated'}
        self.assertEqual(response.data, expected_response)

        # Ensure update worked.
        response = self.client.get(self.submission_list_url)
        for submission in response.data['results']:
            validation_status = submission['_validation_status']
            self.assertEqual(validation_status['by_whom'], 'someuser')
            self.assertEqual(
                validation_status['uid'], data['payload']['validation_status.uid']
            )

    def test_edit_some_submission_validation_statuses_as_owner(self):
        """
        someuser is the owner of the project.
        someuser can edit some validation statuses at once.
        """
        submission_id = self.submissions_submitted_by_someuser[0]['_id']
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
                'submission_ids': [submission_id]
            }
        }
        response = self.client.patch(self.validation_statuses_url,
                                     data=data,
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        count = self._deployment.calculated_submission_count(
            self.someuser, submission_ids=[submission_id]
        )
        expected_response = {'detail': f'{count} submissions have been updated'}
        self.assertEqual(response.data, expected_response)

        # Ensure update worked.
        response = self.client.get(self.submission_list_url)
        for submission in response.data['results']:
            validation_status = submission['_validation_status']
            if submission['_id'] == submission_id:
                self.assertEqual(validation_status['by_whom'], 'someuser')
                self.assertEqual(
                    validation_status['uid'],
                    data['payload']['validation_status.uid']
                )
            else:
                self.assertNotEqual(
                    validation_status['uid'],
                    data['payload']['validation_status.uid']
                )

    def test_cannot_edit_submission_validation_statuses_not_shared_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser has no access to someuser's submissions and therefore, cannot
        bulk edit the validation status of them.
        someuser's data existence should not be revealed.
        """
        self.client.force_login(self.anotheruser)
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
                'confirm': True,
            }
        }
        response = self.client.patch(self.validation_statuses_url,
                                     data=data,
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_submission_validation_statuses_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is shared with anotheruser.
        anotheruser has validate submissions permissions and therefore, can
        bulk edit all the validation status of them at once.
        `confirm=true` must be sent when the request alters all the submissions
        at once.
        """
        self.asset.assign_perm(self.anotheruser, PERM_VALIDATE_SUBMISSIONS)
        self.client.force_login(self.anotheruser)
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
                'confirm': True,
            }
        }
        response = self.client.patch(self.validation_statuses_url,
                                     data=data,
                                     format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        count = self._deployment.calculated_submission_count(
            self.anotheruser)
        expected_response = {'detail': f'{count} submissions have been updated'}
        self.assertEqual(response.data, expected_response)

        # Ensure update worked.
        response = self.client.get(self.submission_list_url)
        for submission in response.data['results']:
            validation_status = submission['_validation_status']
            self.assertEqual(validation_status['by_whom'], 'anotheruser')
            self.assertEqual(
                validation_status['uid'],
                data['payload']['validation_status.uid']
            )

    def test_cannot_edit_submission_validation_statuses_as_anonymous(self):
        """
        someuser is the owner of the project.
        The project is not shared with anyone.
        anotheruser has no access to someuser's submissions and therefore, cannot
        bulk edit the validation status of them.
        someuser's data existence should not be revealed.
        """
        self.client.logout()
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
                'confirm': True,
            }
        }
        response = self.client.patch(self.validation_statuses_url,
                                     data=data,
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_all_sub_validation_statuses_with_partial_perms_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is partially shared with anotheruser.
        anotheruser can only validate their own data.
        `confirm=true` must be sent when the request alters all their submissions
        at once.
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_VALIDATE_SUBMISSIONS: [
                {'_submitted_by': 'anotheruser'}]
        }
        # Allow anotheruser to validate their own data
        self.asset.assign_perm(
            self.anotheruser,
            PERM_PARTIAL_SUBMISSIONS,
            partial_perms=partial_perms,
        )
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
                'confirm': True,
            }
        }

        # Update all submissions anotheruser is allowed to edit
        response = self.client.patch(
            self.validation_statuses_url, data=data, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        count = self._deployment.calculated_submission_count(self.anotheruser)
        expected_response = {'detail': f'{count} submissions have been updated'}
        self.assertEqual(response.data, expected_response)

        # Get all submissions and ensure only the ones that anotheruser is
        # allowed to edit have been modified
        self.client.logout()
        self.client.login(username='someuser', password='someuser')
        response = self.client.get(self.submission_list_url)
        for submission in response.data['results']:
            validation_status = submission['_validation_status']
            if submission['_submitted_by'] == 'anotheruser':
                self.assertEqual(validation_status['by_whom'], 'anotheruser')
                self.assertEqual(
                    validation_status['uid'],
                    data['payload']['validation_status.uid']
                )
            else:
                self.assertNotEqual(validation_status['by_whom'], 'anotheruser')
                self.assertNotEqual(
                    validation_status['uid'],
                    data['payload']['validation_status.uid']
                )

    def test_edit_some_sub_validation_statuses_with_partial_perms_as_anotheruser(self):
        """
        someuser is the owner of the project.
        The project is partially shared with anotheruser.
        anotheruser can only validate their own data.
        """
        self.client.force_login(self.anotheruser)
        partial_perms = {
            PERM_VALIDATE_SUBMISSIONS: [
                {'_submitted_by': 'anotheruser'}]
        }
        # Allow anotheruser to validate their own data
        self.asset.assign_perm(self.anotheruser, PERM_PARTIAL_SUBMISSIONS,
                               partial_perms=partial_perms)

        submissions = self.submissions_submitted_by_someuser
        data = {
            'payload': {
                'validation_status.uid': 'validation_status_approved',
                'submission_ids': [rs['_id'] for rs in submissions],
            }
        }

        # Try first submission submitted by unknown
        response = self.client.patch(self.validation_statuses_url,
                                     data=data,
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Try 2nd submission submitted by anotheruser
        submissions = self.submissions_submitted_by_anotheruser
        data['payload']['submission_ids'] = [rs['_id'] for rs in submissions]
        response = self.client.patch(
            self.validation_statuses_url, data=data, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        count = self._deployment.calculated_submission_count(
            self.anotheruser, submission_ids=data['payload']['submission_ids'])
        expected_response = {'detail': f'{count} submissions have been updated'}
        self.assertEqual(response.data, expected_response)

        # Get all submissions and ensure only the ones that anotheruser is
        # allowed to edit have been modified
        self.client.logout()
        self.client.login(username='someuser', password='someuser')
        response = self.client.get(self.submission_list_url)
        for submission in response.data['results']:
            validation_status = submission['_validation_status']
            if submission['_id'] in data['payload']['submission_ids']:
                self.assertEqual(validation_status['by_whom'], 'anotheruser')
                self.assertEqual(
                    validation_status['uid'],
                    data['payload']['validation_status.uid']
                )
            else:
                self.assertNotEqual(validation_status['by_whom'], 'anotheruser')
                self.assertNotEqual(
                    validation_status['uid'],
                    data['payload']['validation_status.uid']
                )

        # TODO Test with `query` when Mockbackend support Mongo queries

    def test_submitted_by_persists_when_validation_status_updated(self):
        """
        Test that the `_submitted_by` remains correct when:

        1. share asset with anotheruser
        2. have anotheruser submit a record
        3. delete anotheruser
        4. update submission validation status
        5. update validation status via bulk update
        """
        # 1. Share the project with anotheruser
        self.asset.assign_perm(self.anotheruser, PERM_ADD_SUBMISSIONS)

        # 2. Make anotheruser submit data to the shared project
        submission_uuid = str(uuid.uuid4())
        version_uid = self.asset.latest_deployed_version.uid
        submission = {
            '__version__': version_uid,
            'meta/instanceID': add_uuid_prefix(submission_uuid),
            '_uuid': submission_uuid,
            '_submitted_by': self.anotheruser.username,
            'q1': 'initial value for validation test',
        }
        self.asset.deployment.mock_submissions([submission])
        root_uuid = remove_uuid_prefix(submission['_uuid'])
        instance = Instance.objects.get(root_uuid=root_uuid)

        # Simulate old submission that does not have submitted_by stored
        ParsedInstance.objects.filter(instance=instance).update(submitted_by=None)
        deleted_username = self.anotheruser.username

        # 3. Delete the submitting user
        self.anotheruser.delete()

        # Ensure submission still shows correct _submitted_by
        detail_url = reverse(
            self._get_endpoint('submission-detail'),
            kwargs={'uid_asset': self.asset.uid, 'pk': instance.pk},
        )
        resp = self.client.get(detail_url)
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data['_submitted_by'] == deleted_username

        # 4. Update validation status for the single submission (owner does update)
        validation_url = reverse(
            self._get_endpoint('submission-validation-status'),
            kwargs={'uid_asset': self.asset.uid, 'pk': instance.pk},
        )
        single_update = {'validation_status.uid': 'validation_status_approved'}
        resp = self.client.patch(validation_url, data=single_update)
        assert resp.status_code == status.HTTP_200_OK

        # Ensure detail still has original _submitted_by
        resp = self.client.get(detail_url)
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data['_submitted_by'] == deleted_username
        assert resp.data['_validation_status']['uid'] == 'validation_status_approved'
        assert resp.data['_validation_status']['by_whom'] == self.someuser.username

        # Ensure a ProjectHistoryLog was created with correct submitted_by
        ph_single = (
            ProjectHistoryLog.objects.filter(
                metadata__submission__root_uuid=instance.root_uuid,
            )
            .order_by('-date_created')
            .first()
        )
        assert ph_single.metadata['submission']['submitted_by'] == deleted_username

        # 5. Bulk update the validation statuses for that submission id
        bulk_payload = {
            'payload': {
                'validation_status.uid': 'validation_status_not_approved',
                'submission_ids': [instance.pk],
            }
        }
        resp = self.client.patch(
            self.validation_statuses_url, data=bulk_payload, format='json'
        )
        assert resp.status_code == status.HTTP_200_OK

        # Ensure detail still has original _submitted_by
        resp = self.client.get(detail_url)
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data['_submitted_by'] == deleted_username
        assert (
            resp.data['_validation_status']['uid'] == 'validation_status_not_approved'
        )

        # Ensure a ProjectHistoryLog was created with correct submitted_by
        ph_bulk = (
            ProjectHistoryLog.objects.filter(
                metadata__submission__root_uuid=instance.root_uuid,
            )
            .order_by('-date_created')
            .first()
        )
        assert ph_bulk.metadata['submission']['submitted_by'] == deleted_username


class SubmissionGeoJsonApiTests(BaseTestCase):

    fixtures = ['test_data']

    URL_NAMESPACE = ROUTER_URL_NAMESPACE

    def setUp(self):
        self.client.login(username='someuser', password='someuser')
        self.someuser = User.objects.get(username='someuser')
        self.asset = a = Asset()
        a.name = 'Two points and one text'
        a.owner = self.someuser
        a.asset_type = 'survey'
        a.content = {'survey': [
            {'name': 'geo1', 'type': 'geopoint', 'label': 'Where were you?'},
            {'name': 'geo2', 'type': 'geopoint', 'label': 'Where are you?'},
            {'name': 'text', 'type': 'text', 'label': 'How are you?'},
        ]}
        a.save()
        a.deploy(backend='mock', active=True)
        a.save()

        v_uid = a.latest_deployed_version.uid
        self.submissions = [
            {
                '__version__': v_uid,
                'geo1': '10.11 10.12 10.13 10.14',
                'geo2': '10.21 10.22 10.23 10.24',
                'text': 'Tired',
            },
            {
                '__version__': v_uid,
                'geo1': '20.11 20.12 20.13 20.14',
                'geo2': '20.21 20.22 20.23 20.24',
                'text': 'Relieved',
            },
            {
                '__version__': v_uid,
                'geo1': '30.11 30.12 30.13 30.14',
                'geo2': '30.21 30.22 30.23 30.24',
                'text': 'Excited',
            },
        ]
        a.deployment.mock_submissions(self.submissions)
        a.deployment.set_namespace(self.URL_NAMESPACE)
        self.submission_list_url = reverse(
            self._get_endpoint('submission-list'),
            kwargs={
                'uid_asset': a.uid,
            },
        )

    def test_list_submissions_geojson_defaults(self):
        response = self.client.get(
            self.submission_list_url,
            {'format': 'geojson'}
        )
        expected_output = {
            'type': 'FeatureCollection',
            'name': 'Two points and one text',
            'features': [
                {
                    'type': 'Feature',
                    'geometry': {
                        'type': 'Point',
                        'coordinates': [10.12, 10.11, 10.13],
                    },
                    'properties': {'text': 'Tired'},
                },
                {
                    'type': 'Feature',
                    'geometry': {
                        'type': 'Point',
                        'coordinates': [20.12, 20.11, 20.13],
                    },
                    'properties': {'text': 'Relieved'},
                },
                {
                    'type': 'Feature',
                    'geometry': {
                        'type': 'Point',
                        'coordinates': [30.12, 30.11, 30.13],
                    },
                    'properties': {'text': 'Excited'},
                },
            ],
        }
        assert expected_output == json.loads(response.content)

    def test_list_submissions_geojson_other_geo_question(self):
        response = self.client.get(
            self.submission_list_url,
            {'format': 'geojson', 'geo_question_name': 'geo2'},
        )
        expected_output = {
            'name': 'Two points and one text',
            'type': 'FeatureCollection',
            'features': [
                {
                    'type': 'Feature',
                    'geometry': {
                        'coordinates': [10.22, 10.21, 10.23],
                        'type': 'Point',
                    },
                    'properties': {'text': 'Tired'},
                },
                {
                    'type': 'Feature',
                    'geometry': {
                        'coordinates': [20.22, 20.21, 20.23],
                        'type': 'Point',
                    },
                    'properties': {'text': 'Relieved'},
                },
                {
                    'type': 'Feature',
                    'geometry': {
                        'coordinates': [30.22, 30.21, 30.23],
                        'type': 'Point',
                    },
                    'properties': {'text': 'Excited'},
                },
            ],
        }
        assert expected_output == json.loads(response.content)

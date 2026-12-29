import os
import uuid

from ddt import data, ddt
from django.urls import reverse
from django_digest.test import DigestAuth
from rest_framework import status

from kobo.apps.openrosa.apps.logger.xform_instance_parser import add_uuid_prefix
from kobo.apps.openrosa.apps.main.tests.test_base import TestBase


@ddt
class TestDigestAuthentication(TestBase):
    def setUp(self):
        super(TestBase, self).setUp()
        self._create_user_and_login()
        self._publish_transportation_form()

    def test_authenticated_submissions(self):
        """
        xml_submission_file is the field name for the posted xml file.
        """
        s = self.surveys[0]
        xml_submission_file_path = os.path.join(
            self.this_directory, 'fixtures',
            'transportation', 'instances', s, s + '.xml'
        )
        auth = DigestAuth(self.login_username, self.login_password)
        self._make_submission(xml_submission_file_path, add_uuid=True,
                              auth=auth)
        self.assertEqual(self.response.status_code, 201)

    def test_fail_authenticated_submissions_to_wrong_account(self):
        username = 'dennis'
        self._create_user_and_login(username=username, password=username)
        s = self.surveys[0]
        xml_submission_file_path = os.path.join(
            self.this_directory, 'fixtures',
            'transportation', 'instances', s, s + '.xml'
        )
        self._make_submission(
            xml_submission_file_path,
            add_uuid=True,
            auth=DigestAuth('alice', 'alice'),
            assert_success=False,
        )
        # Authentication required
        self.assertEqual(self.response.status_code, 401)

        auth = DigestAuth('dennis', 'dennis')
        self._make_submission(
            xml_submission_file_path,
            add_uuid=True,
            auth=auth,
            assert_success=False,
        )
        # Not allowed
        self.assertEqual(self.response.status_code, 403)

    @data('garbage', '', 'realm=x', 'username="a"')
    def test_bad_digest_header(self, header_text):
        digest_header = f'Digest {header_text}'.rstrip()
        submission_dict = {
            'q1': 'a1',
            'meta': {'instanceID': add_uuid_prefix(str(uuid.uuid4()))},
            'formhub': {'uuid': self.xform.uuid},
        }

        response = self.client.post(
            reverse('submissions'),
            data={'submission': submission_dict},
            content_type='application/json',
            headers={'Authorization': digest_header},
        )
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

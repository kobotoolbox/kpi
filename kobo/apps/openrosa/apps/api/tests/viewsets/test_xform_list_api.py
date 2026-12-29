import os
import re

from ddt import data, ddt
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.http import urlencode
from django_digest.test import Client as DigestClient
from rest_framework import status
from rest_framework.reverse import reverse

from kobo.apps.data_collectors.models import DataCollector, DataCollectorGroup
from kobo.apps.form_disclaimer.models import FormDisclaimer
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.languages.models.language import Language
from kobo.apps.openrosa.apps.api.tests.viewsets.test_abstract_viewset import (
    TestAbstractViewSet,
)
from kobo.apps.openrosa.apps.api.viewsets.xform_list_api import XFormListApi
from kobo.apps.openrosa.apps.logger.models.xform import XForm
from kobo.apps.openrosa.libs.permissions import assign_perm
from kobo.apps.organizations.models import Organization
from kpi.constants import PERM_ADD_SUBMISSIONS, PERM_MANAGE_ASSET, PERM_VIEW_ASSET
from kpi.models import Asset
from kpi.models.object_permission import ObjectPermission
from kpi.utils.xml import XMLFormWithDisclaimer

EMPTY_LIST_CONTENT = '<?xml version="1.0" encoding="utf-8"?>\n<xforms xmlns="http://openrosa.org/xforms/xformsList"></xforms>'  # noqa: E501


class TestXFormListApiBase(TestAbstractViewSet):

    def setUp(self):
        super().setUp()
        self.publish_xls_form()
        self.digest_client = DigestClient()

    def _authorize_digest_user(self, username):
        self.digest_client.set_authorization(
            username=username, password=f'{username}{username}', method='Digest'
        )

    def _load_metadata(self, xform=None):
        data_value = 'screenshot.png'
        data_type = 'media'
        fixture_dir = os.path.join(
            settings.OPENROSA_APP_DIR,
            'apps',
            'main',
            'tests',
            'fixtures',
            'transportation',
        )
        path = os.path.join(fixture_dir, data_value)
        xform = xform or self.xform

        self._add_form_metadata(xform, data_type, data_value, path)


class TestXFormListApiWithoutAuthRequired(TestXFormListApiBase):

    """
    Tests should point to `https://kc/<username>/*`

    Since May 2025 (version 2.025.02i), retrieving XForms that allow anonymous
    submissions no longer depends solely on the username provided in the URL. Instead,
    it requires that the user matching the given username also has the `manage_asset`
    permission in KPI.

    Previously, OpenRosa was agnostic to KPI assets, but this change introduces
    a tighter integration between form access and KPI permissions.

    To reflect this behaviour correctly, this test class now relies on the full KPI
    asset deployment mechanism (added in `setUp`) to ensure that the expected
    permissions are applied, and the tests remain valid.
    """

    def setUp(self):
        super().setUp()
        self.xform_without_auth = self.xform
        self.xform_without_auth.require_auth = False
        self.xform_without_auth.save(update_fields=['require_auth'])

        path = os.path.join(
            settings.OPENROSA_APP_DIR,
            'apps',
            'main',
            'tests',
            'fixtures',
            'transportation',
            'transportation_with_attachment.xls',
        )
        self.list_url = reverse('form-list', kwargs={'username': self.user.username})
        self.manifest_url = reverse(
            'manifest-url',
            kwargs={'username': self.user.username, 'pk': self.xform_without_auth.pk},
        )

        self.publish_xls_form(path=path)
        self.client.logout()
        self.assertNotEqual(self.xform.pk, self.xform_without_auth.pk)
        self.assertEqual(XForm.objects.all().count(), 2)
        self.assertEqual(XForm.objects.filter(require_auth=False).count(), 1)

    def test_anonymous_xform_list_excludes_forms_of_inactive_users(self):
        response = self.client.get(self.list_url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data[0]['formID'] == 'transportation_2011_07_25'

        self.user.is_active = False
        self.user.save()
        response = self.client.get(self.list_url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data == []

    def test_get_xform_list_as_anonymous_user(self):

        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        path = os.path.join(
            os.path.dirname(__file__), '..', 'fixtures', 'formList.xml'
        )
        # Response should contain only xform
        with open(path, 'r') as f:
            form_list_xml = f.read().strip()
            data = {
                'hash': self.xform_without_auth.md5_hash,
                'pk': self.xform_without_auth.pk,
            }
            content = response.render().content
            self.assertEqual(content.decode(), form_list_xml % data)
            self.assertTrue(response.has_header('X-OpenRosa-Version'))
            self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
            self.assertTrue(response.has_header('Date'))
            self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_get_xform_list_for_mixed_case_username(self):
        self.user.username = 'RW003765'
        self.user.save(update_fields=['username'])
        # Current formList also matches `manage_asset` permissions. Drop those
        # so this regression can only pass by matching the form owner.
        ObjectPermission.objects.filter(user_id=self.user.pk).delete()

        response = self.client.get(
            reverse('form-list', kwargs={'username': self.user.username})
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data[0]['formID'],
            self.xform_without_auth.id_string,
        )

    def test_get_manifest_for_mixed_case_username(self):
        self.user.username = 'RW003765'
        self.user.save(update_fields=['username'])
        ObjectPermission.objects.filter(user_id=self.user.pk).delete()
        self._load_metadata(self.xform_without_auth)

        response = self.client.get(
            reverse(
                'manifest-url',
                kwargs={
                    'username': self.user.username,
                    'pk': self.xform_without_auth.pk,
                },
            )
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_get_xform_list_as_owner(self):

        """
        Same test as `test_get_xform_list_as_anonymous_user()` except
        we want the user to be authenticated right away. Do not use Digest, but
        session auth.
        User should only see their projects that allow data submission without
        authentication (like anonymous user)
        """

        # Use session auth
        self.client.force_login(self.user)
        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        path = os.path.join(
            os.path.dirname(__file__), '..', 'fixtures', 'formList.xml'
        )
        # Response should contain only xform
        with open(path, 'r') as f:
            form_list_xml = f.read().strip()
            data = {
                'hash': self.xform_without_auth.md5_hash,
                'pk': self.xform_without_auth.pk,
            }
            content = response.render().content
            self.assertEqual(content.decode(), form_list_xml % data)
            self.assertTrue(response.has_header('X-OpenRosa-Version'))
            self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
            self.assertTrue(response.has_header('Date'))
            self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_retrieve_xform_manifest(self):
        self._load_metadata(self.xform_without_auth)
        # even if form doesn't require auth, url must have username
        response = self.client.get(
            reverse('manifest-url', kwargs={'pk': self.xform_without_auth.pk})
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        response = self.client.get(self.manifest_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        manifest_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<manifest xmlns="http://openrosa.org/xforms/xformsManifest">'
            '   <mediaFile>'
            '        <filename>screenshot.png</filename>'
            '        <hash>%(hash)s</hash>'
            '        <downloadUrl>http://testserver/bob/xformsMedia/%(xform)s/%(pk)s.png</downloadUrl>'  # noqa: E501
            '    </mediaFile>'
            '</manifest>'
        )

        manifest_xml = re.sub(r'> +<', '><', manifest_xml).strip()

        data = {
            'hash': self.metadata.md5_hash,
            'pk': self.metadata.pk,
            'xform': self.xform_without_auth.pk,
        }

        content = response.render().content.decode().strip()
        self.assertEqual(content, manifest_xml % data)
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(
            response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_retrieve_xform_media_as_anonymous_user(self):

        self._load_metadata(self.xform_without_auth)
        response = self.client.get(
            reverse(
                'xform-media',
                kwargs={
                    'pk': self.xform_without_auth.pk,
                    'format': 'png',
                    'metadata': self.metadata.pk,
                },
            )
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        response = self.client.get(
            reverse(
                'xform-media',
                kwargs={
                    'username': self.user.username,
                    'pk': self.xform_without_auth.pk,
                    'format': 'png',
                    'metadata': self.metadata.pk,
                },
            )
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_get_manager_xform_list_as_anonymous_user(self):

        manager = User.objects.create_user(username='manager', password='manager')
        asset = Asset.objects.create(
            content={'survey': [{'type': 'text', 'label': 'q1'}]},
            owner=self.user,
        )
        asset.deploy(active=True, backend='mock')
        # Allow anonymous user to submit data
        asset.assign_perm(AnonymousUser(), PERM_ADD_SUBMISSIONS)

        # Retrieve manager's formList as an anonymous user, no XForms should be present
        response = self.client.get(reverse('form-list', kwargs={'username': 'manager'}))
        assert response.status_code == status.HTTP_200_OK

        expected_empty_xforms_list = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<xforms xmlns="http://openrosa.org/xforms/xformsList"></xforms>'
        )
        assert response.content.decode() == expected_empty_xforms_list

        # Give "manager" the permission to manage the project
        asset.assign_perm(manager, PERM_MANAGE_ASSET)

        # Retrieve manager's formList as an anonymous user
        response = self.client.get(reverse('form-list', kwargs={'username': 'manager'}))
        xml_response = response.content.decode()
        # Make sure, there is only one XForm in response
        assert xml_response.count('<formID>') == 1
        assert f'<formID>{asset.uid}</formID>' in xml_response

        # Retrieve owner's formList as an anonymous user, just to validate the response
        # is different
        response = self.client.get(reverse('form-list', kwargs={'username': 'bob'}))
        xml_response = response.content.decode()
        # Make sure all bob's projects are present in formList
        assert xml_response.count('<formID>') == 2
        assert f'<formID>{asset.uid}</formID>' in xml_response


class TestXFormListApiWithAuthRequired(TestXFormListApiBase):

    """
    Tests should point to `https://kc/*`
    """

    def setUp(self):
        super().setUp()
        self.list_url = reverse('form-list')
        self.manifest_url = reverse('manifest-url', kwargs={'pk': self.xform.pk})
        self.digest_client = DigestClient()
        self.client.logout()

    def _authorize_user(self, username):
        self.digest_client.set_authorization(
            username=username, password=f'{username}{username}', method='Digest'
        )

    def test_authenticated_xform_list_excludes_forms_of_inactive_users(self):
        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        alice_profile = self._create_user_profile(alice_data)
        assign_perm(PERM_ADD_SUBMISSIONS, alice_profile.user, self.xform.asset)
        self._authorize_user('alice')
        response = self.digest_client.get(self.list_url)

        assert response.status_code == status.HTTP_200_OK
        assert response.data[0]['formID'] == 'transportation_2011_07_25'

        self.user.is_active = False
        self.user.save()
        response = self.digest_client.get(self.list_url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data == []

    def test_head_xform_list(self):
        response = self.client.head(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self._authorize_user('bob')
        response = self.digest_client.head(self.list_url)
        self.validate_openrosa_head_response(response)

    def test_get_xform_list(self):
        self._authorize_user('bob')
        response = self.digest_client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        path = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'formList_w_require_auth.xml',
        )

        with open(path, 'r') as f:
            form_list_xml = f.read().strip()
            data = {'hash': self.xform.md5_hash, 'pk': self.xform.pk}
            content = response.render().content
            self.assertEqual(content.decode(), form_list_xml % data)
            self.assertTrue(response.has_header('X-OpenRosa-Version'))
            self.assertTrue(
                response.has_header('X-OpenRosa-Accept-Content-Length'))
            self.assertTrue(response.has_header('Date'))
            self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_get_xform_list_inactive_form(self):
        self.xform.downloadable = False
        self.xform.save()
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self._authorize_user('bob')
        response = self.digest_client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        xml = '<?xml version="1.0" encoding="utf-8"?>\n<xforms '
        xml += 'xmlns="http://openrosa.org/xforms/xformsList"></xforms>'
        content = response.render().content.decode()
        self.assertEqual(content, xml)
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(
            response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'],
                         'text/xml; charset=utf-8')

    def test_get_xform_list_as_anonymous_user(self):
        # Get formList without username requires auth unconditionally
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_get_xform_list_other_user_with_no_role(self):
        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        alice_profile = self._create_user_profile(alice_data)

        self.assertFalse(
            alice_profile.user.has_perms([PERM_VIEW_ASSET], self.xform.asset)
        )
        self._authorize_user('alice')
        response = self.digest_client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.render().content.decode()
        self.assertNotIn(self.xform.id_string, content)
        self.assertEqual(
            content, '<?xml version="1.0" encoding="utf-8"?>\n<xforms '
            'xmlns="http://openrosa.org/xforms/xformsList"></xforms>')
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(
            response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_get_xform_list_other_user_with_readonly_role(self):
        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        alice_profile = self._create_user_profile(alice_data)

        assign_perm(PERM_VIEW_ASSET, alice_profile.user, self.xform.asset)
        self.assertTrue(
            alice_profile.user.has_perms([PERM_VIEW_ASSET], self.xform.asset)
        )
        self._authorize_user('alice')
        response = self.digest_client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.render().content.decode()
        self.assertNotIn(self.xform.id_string, content)
        self.assertEqual(
            content, '<?xml version="1.0" encoding="utf-8"?>\n<xforms '
            'xmlns="http://openrosa.org/xforms/xformsList"></xforms>')
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(
            response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_get_xform_list_other_user_with_dataentry_role(self):
        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        alice_profile = self._create_user_profile(alice_data)

        assign_perm(PERM_ADD_SUBMISSIONS, alice_profile.user, self.xform.asset)
        self.assertTrue(
            alice_profile.user.has_perms([PERM_ADD_SUBMISSIONS], self.xform.asset)
        )
        self._authorize_user('alice')

        response = self.digest_client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        path = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'formList_w_require_auth.xml',
        )

        with open(path, 'r') as f:
            form_list_xml = f.read().strip()
            data = {'hash': self.xform.md5_hash, 'pk': self.xform.pk}
            content = response.render().content
            self.assertEqual(content.decode(), form_list_xml % data)
            self.assertTrue(response.has_header('X-OpenRosa-Version'))
            self.assertTrue(
                response.has_header('X-OpenRosa-Accept-Content-Length'))
            self.assertTrue(response.has_header('Date'))
            self.assertEqual(response['Content-Type'],
                             'text/xml; charset=utf-8')

    def test_get_xform_list_with_formid_parameter(self):
        """
        Test `formList` with `?formID=[id_string]` filter
        """
        # Test unrecognized `formID`
        response = self.client.get(f'{self.list_url}?formID=unrecognizedID')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self._authorize_user('bob')
        response = self.digest_client.get(f'{self.list_url}?formID=unrecognizedID')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, [])

        # Test a valid `formID`
        response = self.client.get(f'{self.list_url}?formID={self.xform.id_string}')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self._authorize_user('bob')
        response = self.digest_client.get(
            f'{self.list_url}?formID={self.xform.id_string}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        path = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'formList_w_require_auth.xml',
        )

        with open(path) as f:
            form_list_xml = f.read().strip()
            data = {'hash': self.xform.md5_hash, 'pk': self.xform.pk}
            content = response.render().content.decode()
            self.assertEqual(content, form_list_xml % data)

    def test_retrieve_xform_xml(self):
        self._authorize_user('bob')
        response = self.digest_client.get(
            reverse('download_xform', kwargs={'pk': self.xform.pk})
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertEqual(response['Content-Type'],
                         'text/xml; charset=utf-8')
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(
            response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))

        path = os.path.join(
            os.path.dirname(__file__),
            '..', 'fixtures', 'Transportation Form.xml')

        with open(path) as f:
            form_xml = f.read().strip()
            data = {'form_uuid': self.xform.uuid}
            content = response.render().content.decode().strip()
            self.assertEqual(content, form_xml % data)

    def test_retrieve_xform_manifest(self):
        self._load_metadata(self.xform)
        self._authorize_user('bob')
        response = self.digest_client.get(self.manifest_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        manifest_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<manifest xmlns="http://openrosa.org/xforms/xformsManifest">'
            '   <mediaFile>'
            '        <filename>screenshot.png</filename>'
            '        <hash>%(hash)s</hash>'
            '        <downloadUrl>http://testserver/xformsMedia/%(xform)s/%(pk)s.png</downloadUrl>'  # noqa: E501
            '    </mediaFile>'
            '</manifest>'
        )

        manifest_xml = re.sub(r'> +<', '><', manifest_xml).strip()

        data = {
            'hash': self.metadata.md5_hash,
            'pk': self.metadata.pk,
            'xform': self.xform.pk,
        }
        content = response.render().content.decode().strip()
        self.assertEqual(content, manifest_xml % data)
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(
            response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_retrieve_xform_manifest_as_anonymous(self):
        self._load_metadata(self.xform)
        response = self.client.get(
            reverse(
                'manifest-url',
                kwargs={'username': self.user.username, 'pk': self.xform.pk},
            )
        )
        # The project (self.xform) requires auth by default. Anonymous user cannot
        # access it. It is also true for the project manifest, thus anonymous
        # should receive a 404.
        # See `TestXFormListApiWithoutAuthRequired.test_retrieve_xform_manifest()`
        self.assertEqual(response.status_code, 404)

    def test_head_xform_manifest(self):
        self._load_metadata(self.xform)
        response = self.client.head(self.manifest_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self._authorize_user('bob')
        response = self.digest_client.head(self.manifest_url)
        self.validate_openrosa_head_response(response)

    def test_head_xform_media(self):
        self._load_metadata(self.xform)
        media_url = reverse(
            'xform-media',
            kwargs={'pk': self.xform.pk, 'metadata': self.metadata.pk, 'format': 'png'},
        )
        response = self.client.head(media_url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self._authorize_user('bob')
        response = self.digest_client.head(media_url)
        self.validate_openrosa_head_response(response)

    def test_retrieve_xform_media(self):
        self._load_metadata(self.xform)
        media_url = reverse(
            'xform-media',
            kwargs={'pk': self.xform.pk, 'metadata': self.metadata.pk, 'format': 'png'},
        )

        response = self.client.get(media_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self._authorize_user('bob')
        response = self.digest_client.get(media_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class TestXFormListAsOrgAdminApiBase(TestXFormListApiBase):
    """
    This class is almost a copy/paste from TestXFormListApiWithAuthRequired at
    the exception the user is Alice, an admin of Bob's org.
    No explicit permission assignment should be present in DB, but Alice should still
    have access to org projects.
    """

    def setUp(self):
        super().setUp()

        assert self.xform.user.username == 'bob'
        bob_organization: Organization = self.xform.user.organization
        bob_organization.mmo_override = True
        bob_organization.save()

        alice_data = {
            'username': 'alice',
            'password1': 'alicealice',
            'password2': 'alicealice',
            'email': 'alice@localhost.com',
        }
        alice_profile = self._create_user_profile(alice_data)
        alice = alice_profile.user
        bob_organization.add_user(alice, is_admin=True)
        self.list_url = reverse('form-list')
        self.manifest_url = reverse('manifest-url', kwargs={'pk': self.xform.pk})
        self._authorize_digest_user('alice')
        self.client.logout()

    def test_head_xform_list(self):
        response = self.client.head(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        response = self.digest_client.head(self.list_url)
        self.validate_openrosa_head_response(response)

    def test_get_xform_list(self):
        """
        Alice has no explicit assigned permissions on any project.
        Form list should be empty
        """
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        response = self.digest_client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        content = response.render().content
        expected_content = b'<?xml version="1.0" encoding="utf-8"?>\n<xforms xmlns="http://openrosa.org/xforms/xformsList"></xforms>'  # noqa: E501
        self.assertEqual(content, expected_content)
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_get_xform_list_with_formid_parameter_after_mmo_lapse(self):
        """
        Alice keeps her admin role once Bob's org is no longer MMO, but org
        projects are not served to her anymore.
        """
        organization = self.xform.user.organization
        organization.mmo_override = False
        organization.save(update_fields=['mmo_override'])

        response = self.digest_client.get(
            f'{self.list_url}?formID={self.xform.id_string}'
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.render().content.decode() == EMPTY_LIST_CONTENT

    def test_get_xform_list_with_formid_parameter(self):
        """
        Test `formList` with `?formID=[id_string]` filter

        Alice is an admin of Bob's org. They should be able to see any org projects.
        """
        # Test a valid `formID`
        response = self.client.get(f'{self.list_url}?formID={self.xform.id_string}')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        response = self.digest_client.get(
            f'{self.list_url}?formID={self.xform.id_string}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        path = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'formList_w_require_auth.xml',
        )

        with open(path) as f:
            form_list_xml = f.read().strip()
            data = {'hash': self.xform.md5_hash, 'pk': self.xform.pk}
            content = response.render().content.decode()
            self.assertEqual(content, form_list_xml % data)

    def test_retrieve_xform_xml(self):
        response = self.digest_client.get(
            reverse('download_xform', kwargs={'pk': self.xform.pk})
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))

        path = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'Transportation Form.xml',
        )

        with open(path) as f:
            form_xml = f.read().strip()
            data = {'form_uuid': self.xform.uuid}
            content = response.render().content.decode().strip()
            self.assertEqual(content, form_xml % data)

    def test_retrieve_xform_manifest(self):
        self._load_metadata(self.xform)
        response = self.digest_client.get(self.manifest_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        manifest_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<manifest xmlns="http://openrosa.org/xforms/xformsManifest">'
            '   <mediaFile>'
            '        <filename>screenshot.png</filename>'
            '        <hash>%(hash)s</hash>'
            '        <downloadUrl>http://testserver/xformsMedia/%(xform)s/%(pk)s.png</downloadUrl>'  # noqa: E501
            '    </mediaFile>'
            '</manifest>'
        )

        manifest_xml = re.sub(r'> +<', '><', manifest_xml).strip()

        data = {
            'hash': self.metadata.md5_hash,
            'pk': self.metadata.pk,
            'xform': self.xform.pk,
        }
        content = response.render().content.decode().strip()
        self.assertEqual(content, manifest_xml % data)
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    def test_head_xform_manifest(self):
        self._load_metadata(self.xform)
        response = self.client.head(self.manifest_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        response = self.digest_client.head(self.manifest_url)
        self.validate_openrosa_head_response(response)

    def test_head_xform_media(self):
        self._load_metadata(self.xform)
        media_url = reverse(
            'xform-media',
            kwargs={'pk': self.xform.pk, 'metadata': self.metadata.pk, 'format': 'png'},
        )
        response = self.client.head(media_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        response = self.digest_client.head(media_url)
        self.validate_openrosa_head_response(response)

    def test_retrieve_xform_media(self):
        self._load_metadata(self.xform)
        media_url = reverse(
            'xform-media',
            kwargs={'pk': self.xform.pk, 'metadata': self.metadata.pk, 'format': 'png'},
        )
        response = self.client.get(media_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        response = self.digest_client.get(media_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)


@ddt
class TestXFormListApiAsDataCollector(TestXFormListApiBase):
    def setUp(self):
        super().setUp()
        dcg = DataCollectorGroup.objects.create(name='DCG_0')
        dc = DataCollector.objects.create(name='DC_00', group=dcg)
        self.xform_without_auth = self.xform
        self.xform_without_auth.require_auth = False
        self.xform_without_auth.save(update_fields=['require_auth'])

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
        self.assertNotEqual(self.xform.pk, self.xform_without_auth.pk)
        self.assertEqual(XForm.objects.all().count(), 2)
        self.assertEqual(XForm.objects.filter(require_auth=False).count(), 1)
        dcg.assets.add(self.xform.asset)
        dcg.assets.add(self.xform_without_auth.asset)
        self.data_collector = dc
        # a data collector without access to anything
        self.data_collector_no_assets = DataCollector.objects.create(name='DC_noassets')
        self.maxDiff = None

    def get_test_token(self, token_type):
        if token_type == 'valid':
            return self.data_collector.token
        elif token_type == 'invalid':
            return 'bad_token'
        else:
            return self.data_collector_no_assets.token

    @data('valid', 'invalid', 'no_assets')
    def test_get_xform_list(self, token_type):
        response = self.client.get(
            reverse('form-list', kwargs={'token': self.get_test_token(token_type)})
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.render().content.decode()

        if token_type in ['invalid', 'no_assets']:
            self.assertEqual(content, EMPTY_LIST_CONTENT)
            return

        both_forms = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'formList_with_both_for_dcs.xml',
        )

        with open(both_forms, 'r') as f:
            form_list_xml = f.read().strip()
            data = {
                'hash_0': self.xform_without_auth.md5_hash,
                'hash_1': self.xform.md5_hash,
                'token': self.data_collector.token,
                'pk_0': self.xform_without_auth.pk,
                'pk_1': self.xform.pk,
            }
            expected_content = form_list_xml % data
            # The form list is not sorted (sorting is left to the client), so
            # compare the forms regardless of their order.
            xform_pattern = r'<xform>.*?</xform>'
            assert sorted(re.findall(xform_pattern, content)) == sorted(
                re.findall(xform_pattern, expected_content)
            )
            assert re.sub(xform_pattern, '', content) == re.sub(
                xform_pattern, '', expected_content
            )
            self.assertTrue(response.has_header('X-OpenRosa-Version'))
            self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
            self.assertTrue(response.has_header('Date'))
            self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    @data('valid', 'invalid', 'no_assets')
    def test_get_individual_xform(self, token_type):
        token = self.get_test_token(token_type)
        base_url = reverse('form-list', kwargs={'token': token})
        url = '%s?%s' % (base_url, urlencode({'formID': self.xform.id_string}))
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.render().content.decode()

        if token_type in ['invalid', 'no_assets']:
            self.assertEqual(content, EMPTY_LIST_CONTENT)
            return
        path = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'formList_for_dc.xml',
        )

        with open(path) as f:
            form_list_xml = f.read().strip()
            data = {
                'hash': self.xform.md5_hash,
                'pk': self.xform.pk,
                'token': self.data_collector.token,
            }
            self.assertEqual(content, form_list_xml % data)

    @data('valid', 'invalid', 'no_assets')
    def test_retrieve_xform_manifest(self, token_type):
        self._load_metadata(self.xform)
        token = self.get_test_token(token_type)

        base_url = reverse(
            'manifest-url',
            kwargs={'token': token, 'pk': self.xform.pk},
        )

        response = self.client.get(base_url)
        if token_type in ['invalid', 'no_assets']:
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
            return
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        manifest_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<manifest xmlns="http://openrosa.org/xforms/xformsManifest">'
            '   <mediaFile>'
            '        <filename>screenshot.png</filename>'
            '        <hash>%(hash)s</hash>'
            '        <downloadUrl>http://testserver/collector/%(key)s/xformsMedia/%(xform)s/%(pk)s.png</downloadUrl>'  # noqa: E501
            '    </mediaFile>'
            '</manifest>'
        )

        manifest_xml = re.sub(r'> +<', '><', manifest_xml).strip()

        data = {
            'key': self.data_collector.token,
            'hash': self.metadata.md5_hash,
            'pk': self.metadata.pk,
            'xform': self.xform.pk,
        }
        content = response.render().content.decode().strip()
        self.assertEqual(content, manifest_xml % data)
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))
        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')

    @data('valid', 'invalid', 'no_assets')
    def test_get_media(self, token_type):
        self._load_metadata(self.xform)
        token = self.get_test_token(token_type)
        base_url = reverse(
            'xform-media',
            kwargs={
                'token': token,
                'pk': self.xform.pk,
                'metadata': self.metadata.pk,
                'format': 'png',
            },
        )
        response = self.client.get(base_url)
        if token_type == 'valid':
            self.assertEqual(response.status_code, status.HTTP_200_OK)
        else:
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @data('valid', 'invalid', 'no_assets')
    def test_retrieve_xform_xml(self, token_type):
        token = self.get_test_token(token_type)
        base_url = reverse(
            'download_xform',
            kwargs={
                'token': token,
                'pk': self.xform_without_auth.pk,
            },
        )
        response = self.client.get(base_url)
        if token_type in ['invalid', 'no_assets']:
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
            return

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertEqual(response['Content-Type'], 'text/xml; charset=utf-8')
        self.assertTrue(response.has_header('X-OpenRosa-Version'))
        self.assertTrue(response.has_header('X-OpenRosa-Accept-Content-Length'))
        self.assertTrue(response.has_header('Date'))

        path = os.path.join(
            os.path.dirname(__file__),
            '..',
            'fixtures',
            'Transportation Form.xml',
        )

        with open(path) as f:
            form_xml = f.read().strip()
            data = {'form_uuid': self.xform_without_auth.uuid}
            content = response.render().content.decode().strip()
            self.assertEqual(content, form_xml % data)

    @data('valid', 'invalid', 'no_assets')
    def test_head_xform_manifest(self, token_type):
        self._load_metadata(self.xform)
        token = self.get_test_token(token_type)

        base_url = reverse(
            'manifest-url',
            kwargs={'token': token, 'pk': self.xform.pk},
        )
        response = self.client.head(base_url)
        if token_type in ['invalid', 'no_assets']:
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        else:
            self.validate_openrosa_head_response(response)

    @data('valid', 'invalid', 'no_assets')
    def test_head_xform_media(self, token_type):
        self._load_metadata(self.xform)
        token = self.get_test_token(token_type)
        base_url = reverse(
            'xform-media',
            kwargs={
                'token': token,
                'pk': self.xform.pk,
                'metadata': self.metadata.pk,
                'format': 'png',
            },
        )
        response = self.client.head(base_url)
        if token_type in ['invalid', 'no_assets']:
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        else:
            self.validate_openrosa_head_response(response)


class TestXFormListApiWithDisclaimer(TestXFormListApiBase):
    """
    Tests covering the bulk prefetch of assets and disclaimers introduced to
    avoid N+1 queries on the formList endpoint.

    Key changes under test:
    - `XFormListApi._fetch_assets_and_disclaimers()`: bulk-fetches Asset and
      FormDisclaimer records in two queries.
    - `XFormListApi._enrich_xforms()`: attaches `_cached_asset` and
      `_cached_disclaimers` to each XForm before serialization.
    - `XMLFormWithDisclaimer._get_disclaimers()`: uses `_cached_disclaimers`
      when available, skipping the per-form DB query.
    """

    def setUp(self):
        super().setUp()
        self.language_en = Language.objects.create(code='en', name='English')

    def test_fetch_assets_and_disclaimers_returns_global_disclaimer(self):
        FormDisclaimer.objects.create(
            language=self.language_en,
            default=True,
            message='Global disclaimer',
        )
        asset_uids = [self.xform.kpi_asset_uid]
        assets_by_uid, disclaimers_by_asset_pk = (
            XFormListApi._fetch_assets_and_disclaimers(asset_uids)
        )

        assert self.xform.kpi_asset_uid in assets_by_uid
        # Global disclaimers are keyed under None
        assert None in disclaimers_by_asset_pk
        global_disclaimers = disclaimers_by_asset_pk[None]
        assert len(global_disclaimers) == 1
        assert global_disclaimers[0]['message'] == 'Global disclaimer'

    def test_fetch_assets_and_disclaimers_returns_asset_specific_disclaimer(self):
        asset = self.xform.asset
        FormDisclaimer.objects.create(
            language=self.language_en,
            message='Per-asset disclaimer',
            asset=asset,
        )
        asset_uids = [self.xform.kpi_asset_uid]
        assets_by_uid, disclaimers_by_asset_pk = (
            XFormListApi._fetch_assets_and_disclaimers(asset_uids)
        )

        assert asset.pk in disclaimers_by_asset_pk
        asset_disclaimers = disclaimers_by_asset_pk[asset.pk]
        assert len(asset_disclaimers) == 1
        assert asset_disclaimers[0]['message'] == 'Per-asset disclaimer'

    def test_enrich_xforms_attaches_cached_asset_and_disclaimers(self):
        FormDisclaimer.objects.create(
            language=self.language_en,
            default=True,
            message='Global disclaimer',
        )
        asset_uids = [self.xform.kpi_asset_uid]
        assets_by_uid, disclaimers_by_asset_pk = (
            XFormListApi._fetch_assets_and_disclaimers(asset_uids)
        )

        enriched_xforms = list(
            XFormListApi._enrich_xforms(
                XForm.objects.filter(pk=self.xform.pk),
                assets_by_uid,
                disclaimers_by_asset_pk,
            )
        )

        assert len(enriched_xforms) == 1
        xform = enriched_xforms[0]
        assert getattr(xform, '_cached_asset', None) is not None
        assert xform._cached_asset.uid == self.xform.kpi_asset_uid
        assert hasattr(xform._cached_asset, '_cached_disclaimers')
        cached = xform._cached_asset._cached_disclaimers
        assert len(cached) == 1
        assert cached[0]['message'] == 'Global disclaimer'

    def test_get_disclaimers_uses_cache_without_db_query(self):
        """
        When `_cached_disclaimers` is set on the asset, `_get_disclaimers()`
        must return it directly without issuing any SQL query.
        """
        asset = self.xform.asset
        asset._cached_disclaimers = [
            {
                'language_code': 'en',
                'message': 'Cached message',
                'default': True,
                'hidden': False,
                'asset_id': asset.pk,
            }
        ]
        self.xform._cached_asset = asset

        with CaptureQueriesContext(connection) as ctx:
            XMLFormWithDisclaimer(self.xform)

        disclaimer_queries = [
            q['sql']
            for q in ctx.captured_queries
            if 'form_disclaimer' in q['sql'].lower()
        ]
        assert len(disclaimer_queries) == 0, (
            'Expected no form_disclaimer queries when _cached_disclaimers is set'
        )

    def test_disclaimer_message_appears_in_xml_with_disclaimer(self):
        """
        After enrichment, `xml_with_disclaimer` must contain the disclaimer
        message injected into the XForm XML.
        """
        FormDisclaimer.objects.create(
            language=self.language_en,
            default=True,
            message='Test disclaimer content',
        )
        asset_uids = [self.xform.kpi_asset_uid]
        assets_by_uid, disclaimers_by_asset_pk = (
            XFormListApi._fetch_assets_and_disclaimers(asset_uids)
        )
        enriched_xforms = list(
            XFormListApi._enrich_xforms(
                XForm.objects.filter(pk=self.xform.pk),
                assets_by_uid,
                disclaimers_by_asset_pk,
            )
        )

        xform = enriched_xforms[0]
        assert 'Test disclaimer content' in xform.xml_with_disclaimer

    def test_hash_differs_when_disclaimer_is_present(self):
        """
        `md5_hash_with_disclaimer` must differ from `md5_hash` when a
        disclaimer is injected, so Enketo detects the form changed.
        """
        hash_without = self.xform.md5_hash

        FormDisclaimer.objects.create(
            language=self.language_en,
            default=True,
            message='Disclaimer that changes the hash',
        )
        asset_uids = [self.xform.kpi_asset_uid]
        assets_by_uid, disclaimers_by_asset_pk = (
            XFormListApi._fetch_assets_and_disclaimers(asset_uids)
        )
        enriched_xforms = list(
            XFormListApi._enrich_xforms(
                XForm.objects.filter(pk=self.xform.pk),
                assets_by_uid,
                disclaimers_by_asset_pk,
            )
        )

        xform = enriched_xforms[0]
        assert hash_without != xform.md5_hash_with_disclaimer

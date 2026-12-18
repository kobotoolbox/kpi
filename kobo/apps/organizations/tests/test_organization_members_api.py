from datetime import timedelta

from allauth.mfa.models import Authenticator
from allauth.socialaccount.models import SocialAccount
from ddt import data, ddt, unpack
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.organizations.constants import ORG_OWNER_ROLE
from kobo.apps.organizations.models import (
    OrganizationInvitation,
    OrganizationInviteStatusChoices,
    OrganizationOwner,
    OrganizationUser,
)
from kobo.apps.organizations.tests.test_organizations_api import (
    BaseOrganizationAssetApiTestCase,
)
from kpi.constants import LIMITED_COUNT_MANY, PERM_MANAGE_ASSET
from kpi.models import Asset
from kpi.urls.router_api_v2 import URL_NAMESPACE


@ddt
class OrganizationMemberAPITestCase(BaseOrganizationAssetApiTestCase):
    fixtures = ['test_data']
    URL_NAMESPACE = URL_NAMESPACE

    def setUp(self):
        super().setUp()
        self.organization = self.someuser.organization
        self.owner_user = self.someuser
        self.member_user = self.alice
        self.admin_user = self.anotheruser
        self.external_user = self.bob
        self.registered_invitee_user = User.objects.create_user(
            username='registered_invitee',
            email='registered_invitee@test.com',
        )

        # Create an asset owned by the organization member
        asset_response = self._create_asset_by_alice()
        self.asset = Asset.objects.get(uid=asset_response.data['uid'])

        self.list_url = reverse(
            self._get_endpoint('organization-members-list'),
            kwargs={'uid_organization': self.organization.id},
        )
        self.detail_url = lambda username: reverse(
            self._get_endpoint('organization-members-detail'),
            kwargs={
                'uid_organization': self.organization.id,
                'username': username
            },
        )

    def _create_invite(self, invited_by: 'User', invitees=None):
        """
        Helper method to create and accept invitations
        """
        if not invitees:
            invitation_data = {
                'invitees': ['registered_invitee', 'unregistered_invitee@test.com']
            }
        else:
            invitation_data = {'invitees': invitees}

        list_url = reverse(
            self._get_endpoint('organization-invites-list'),
            kwargs={'uid_organization': self.organization.id},
        )
        self.client.force_login(invited_by)
        self.client.post(list_url, data=invitation_data)

    def _update_invite(self, user, guid, status):
        """
        Helper method to update invitation status
        """
        detail_url = reverse(
            self._get_endpoint('organization-invites-detail'),
            kwargs={'guid': guid, 'uid_organization': self.organization.id},
        )
        self.client.force_login(user)
        return self.client.patch(detail_url, data={'status': status})

    @data(
        ('owner', status.HTTP_200_OK),
        ('admin', status.HTTP_200_OK),
        ('member', status.HTTP_200_OK),
        ('external', status.HTTP_404_NOT_FOUND),
        ('anonymous', status.HTTP_401_UNAUTHORIZED),
    )
    @unpack
    def test_list_members_with_different_roles(self, user_role, expected_status):
        if user_role == 'anonymous':
            self.client.logout()
        else:
            self._create_invite(self.someuser)
            user = getattr(self, f'{user_role}_user')
            self.client.force_login(user)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, expected_status)

        if response.status_code != status.HTTP_200_OK:
            return

        # Expected user count (owner, admin, member and invitees)
        expected_users = 5
        expected_invite_keys = {
            'url',
            'invited_by',
            'status',
            'invitee_role',
            'organization_name',
            'created',
            'modified',
            'invitee',
        }

        # Check if the invite data is present for invitees
        self.assertEqual(len(response.data.get('results')), expected_users)

        for result in response.data.get('results'):
            self.assertIn('invite', result)
            if result['invite']:
                # Check if the invite contains exactly the expected keys
                self.assertEqual(set(result['invite'].keys()), expected_invite_keys)

                # Ensure the details are not revealed for unregistered invitees
                if result['invite']['invitee'] in [
                    'registered_invitee',
                    'unregistered_invitee@test.com',
                ]:
                    self.assertEqual(result['user__username'], None)
                    self.assertEqual(result['user__has_mfa_enabled'], None)
                    self.assertEqual(result['user__has_sso_enabled'], None)
                    self.assertEqual(result['role'], None)
                else:
                    self.assertIn(
                        result['user__username'], ['someuser', 'anotheruser', 'alice']
                    )

    def test_user_has_sso_enabled(self):
        self.client.force_login(self.someuser)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        alice_data = next(
            m for m in response.data['results'] if m['user__username'] == 'alice'
        )
        self.assertFalse(alice_data['user__has_sso_enabled'])

        # Create a SocialAccount for alice
        SocialAccount.objects.create(
            user=self.alice,
            provider='google',
            uid='alice_google_uid',
        )

        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        alice_data = next(
            m for m in response.data['results'] if m['user__username'] == 'alice'
        )
        self.assertTrue(alice_data['user__has_sso_enabled'])

    def test_user_has_mfa_enabled(self):
        self.client.force_login(self.someuser)

        def alice_has_mfa_enabled():
            response = self.client.get(self.list_url)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            return next(
                m for m in response.data['results'] if m['user__username'] == 'alice'
            )['user__has_mfa_enabled']

        self.assertFalse(alice_has_mfa_enabled())

        # Leftover recovery codes alone do not mean MFA is on
        Authenticator.objects.create(
            user=self.alice, type=Authenticator.Type.RECOVERY_CODES, data={}
        )
        self.assertFalse(alice_has_mfa_enabled())

        Authenticator.objects.create(
            user=self.alice, type=Authenticator.Type.TOTP, data={'secret': 'x'}
        )
        self.assertTrue(alice_has_mfa_enabled())

    def test_inactive_user_do_not_show_up_members_list(self):

        self.client.force_login(self.someuser)
        response = self.client.get(self.list_url)

        assert response.data['count'] == 3
        usernames = [m['user__username'] for m in response.data['results']]
        assert 'alice' in usernames

        # Deactivate alice
        self.alice.is_active = False
        self.alice.save()

        # Retry, alice should not be there anymore
        response = self.client.get(self.list_url)
        assert response.data['count'] == 2
        usernames = [m['user__username'] for m in response.data['results']]
        assert 'alice' not in usernames

    @override_settings(API_LIMITED_COUNT_MAX=0)
    def test_list_count_is_capped(self):
        self.client.force_login(self.someuser)
        response = self.client.get(self.list_url)
        assert response.status_code == status.HTTP_200_OK
        assert response.data['count'] == LIMITED_COUNT_MANY
        assert len(response.data['results']) > 0

    @data(
        ('owner', status.HTTP_200_OK),
        ('admin', status.HTTP_200_OK),
        ('member', status.HTTP_200_OK),
        ('external', status.HTTP_404_NOT_FOUND),
        ('anonymous', status.HTTP_401_UNAUTHORIZED),
    )
    @unpack
    def test_retrieve_member_details_with_different_roles(
            self, user_role, expected_status
    ):
        if user_role == 'anonymous':
            self.client.logout()
        else:
            user = getattr(self, f'{user_role}_user')
            self.client.force_login(user)
        response = self.client.get(self.detail_url(self.member_user))
        self.assertEqual(response.status_code, expected_status)

    @data(
        ('owner', status.HTTP_200_OK),
        ('admin', status.HTTP_200_OK),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_404_NOT_FOUND),
        ('anonymous', status.HTTP_401_UNAUTHORIZED),
    )
    @unpack
    def test_update_member_role_with_different_roles(self, user_role, expected_status):
        if user_role == 'anonymous':
            self.client.logout()
        else:
            user = getattr(self, f'{user_role}_user')
            self.client.force_login(user)
        data = {'role': 'admin'}
        response = self.client.patch(self.detail_url(self.member_user), data)
        self.assertEqual(response.status_code, expected_status)

    @data(
        ('owner', status.HTTP_204_NO_CONTENT),
        ('admin', status.HTTP_204_NO_CONTENT),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_404_NOT_FOUND),
        ('anonymous', status.HTTP_401_UNAUTHORIZED),
    )
    @unpack
    def test_delete_member_with_different_roles(self, user_role, expected_status):
        if user_role == 'anonymous':
            self.client.logout()
        else:
            user = getattr(self, f'{user_role}_user')
            self.client.force_login(user)

        assert self.asset.has_perm(self.member_user, PERM_MANAGE_ASSET)
        response = self.client.delete(self.detail_url(self.member_user))
        self.assertEqual(response.status_code, expected_status)
        if expected_status == status.HTTP_204_NO_CONTENT:
            # Confirm deletion
            response = self.client.get(self.detail_url(self.member_user))
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
            self.assertFalse(
                User.objects.filter(username=f'{user_role}_user').exists()
            )

            # Confirm asset permissions are revoked
            assert not self.asset.get_perms(self.member_user)

    @data(
        ('owner', 'admin'),
        ('owner', 'member'),
        ('admin', 'admin'),
        ('admin', 'member'),
    )
    @unpack
    def test_cannot_update_owner_role(self, user_role, role):
        user = getattr(self, f'{user_role}_user')
        self.client.force_login(user)
        response = self.client.patch(self.detail_url(self.owner_user), {'role': role})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        owner_membership = self.organization.organization_users.get(
            user=self.owner_user
        )
        assert owner_membership.is_admin
        assert self.organization.get_user_role(self.owner_user) == ORG_OWNER_ROLE

    @data('owner', 'admin')
    def test_cannot_delete_owner(self, user_role):
        user = getattr(self, f'{user_role}_user')
        self.client.force_login(user)
        response = self.client.delete(self.detail_url(self.owner_user))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        assert self.organization.organization_users.filter(
            user=self.owner_user
        ).exists()

    def test_owner_without_admin_flag_can_manage_members(self):
        """
        The owner keeps their admin rights even if the `is_admin` flag of their
        membership is `False`
        """
        self.organization.organization_users.filter(user=self.owner_user).update(
            is_admin=False
        )
        self.client.force_login(self.owner_user)
        response = self.client.patch(
            self.detail_url(self.admin_user), {'role': 'member'}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        assert not self.organization.is_admin(self.admin_user)

    def test_member_update_only_changes_role(self):
        """
        A member update can only change the role of the membership
        """

        membership = self.organization.organization_users.get(user=self.member_user)
        date_joined = membership.created

        self.client.force_login(self.admin_user)
        response = self.client.patch(
            self.detail_url(self.member_user),
            {
                'user': self.obj_to_url(self.external_user),
                'date_joined': '2030-01-01T00:00:00Z',
                'role': 'admin',
            },
        )
        assert response.status_code == status.HTTP_200_OK

        membership.refresh_from_db()
        assert membership.user == self.member_user
        assert membership.created == date_joined
        assert membership.is_admin

    @data(
        ('owner', status.HTTP_405_METHOD_NOT_ALLOWED),
        ('admin', status.HTTP_405_METHOD_NOT_ALLOWED),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_404_NOT_FOUND),
        ('anonymous', status.HTTP_401_UNAUTHORIZED),
    )
    @unpack
    def test_post_request_is_not_allowed(self, user_role, expected_status):
        if user_role == 'anonymous':
            self.client.logout()
        else:
            user = getattr(self, f'{user_role}_user')
            self.client.force_login(user)
        data = {'role': 'admin'}
        response = self.client.post(self.list_url, data)
        self.assertEqual(response.status_code, expected_status)

    def test_invitation_is_correctly_assigned_in_member_list(self):

        bob_org = self.bob.organization
        bob_org.mmo_override = True
        bob_org.save(update_fields=['mmo_override'])

        # Let someuser invite bob to join their org
        self._create_invite(invited_by=self.someuser, invitees=['bob'])

        # Look at bob's membership detail endpoint in bob's org,
        # someuser's invite should not be there
        self.client.force_login(self.bob)
        bob_org_members_list_url = reverse(
            self._get_endpoint('organization-members-list'),
            kwargs={'uid_organization': bob_org.id},
        )
        response = self.client.get(bob_org_members_list_url)
        # The first member should be bob
        assert response.data['results'][0]['user__username'] == 'bob'
        assert response.data['results'][0]['invite'] is None

        # Look at bob's membership detail endpoint in someother's org,
        # someuser's invite should **BE** there
        self.client.force_login(self.someuser)
        someuser_org_members_list_url = reverse(
            self._get_endpoint('organization-members-list'),
            kwargs={'uid_organization': self.organization.id},
        )
        response = self.client.get(someuser_org_members_list_url)

        # The last invite should be bob's one
        assert response.data['results'][-1]['invite']['invitee'] == 'bob'
        assert (
            response.data['results'][-1]['invite']['status']
            == OrganizationInviteStatusChoices.PENDING
        )

    def test_invite_details_clear_after_user_removal(self):
        """
        Ensure invite details are only available while the user is part of an
        organization
        """
        # 1. Create an invite for the registered invitee
        self._create_invite(self.someuser)

        # 2. Accept the invite and ensure the user is added to the organization
        self.client.force_login(self.registered_invitee_user)
        invitation = OrganizationInvitation.objects.get(
            invitee=self.registered_invitee_user
        )
        response = self._update_invite(
            self.registered_invitee_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # 3. Verify that invite details are present for the user
        self.client.force_login(self.someuser)
        response = self.client.get(self.detail_url(self.registered_invitee_user))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['invite']['invitee'], 'registered_invitee')

        # 4. Remove the user from the organization
        self.client.delete(self.detail_url(self.registered_invitee_user))

        # 5. Verify that the removed user is no longer retrievable
        response = self.client.get(self.detail_url(self.registered_invitee_user))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        # 6. Verify that previous invite details are not retained
        self.client.force_login(self.registered_invitee_user)
        self.organization = self.registered_invitee_user.organization
        response = self.client.get(self.detail_url(self.registered_invitee_user))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['invite'], None)

    def test_sort_members_by_username(self):
        self._create_invite(self.someuser)
        self.client.force_login(self.someuser)

        # Ascending sort by user__username
        response = self.client.get(f'{self.list_url}?ordering=user__username')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        usernames_asc = [
            (r['user__username'] or r['invite']['invitee']).lower()
            for r in response.data['results']
        ]
        self.assertEqual(usernames_asc, sorted(usernames_asc))

        # Descending sort by user__username
        response = self.client.get(f'{self.list_url}?ordering=-user__username')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        usernames_desc = [
            (r['user__username'] or r['invite']['invitee']).lower()
            for r in response.data['results']
        ]
        self.assertEqual(usernames_desc, sorted(usernames_asc, reverse=True))

    def test_sort_members_by_status(self):
        self._create_invite(self.someuser)
        self.client.force_login(self.someuser)

        # Ascending sort by status ("active" members first, "invited" members second)
        response = self.client.get(f'{self.list_url}?ordering=status')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        statuses_asc = [
            (
                'invited'
                if r['invite'] and r['invite']['status'] in ['pending', 'resent']
                else 'active'
            )
            for r in response.data['results']
        ]
        self.assertEqual(statuses_asc[:3], ['active', 'active', 'active'])
        self.assertEqual(statuses_asc[3:], ['invited', 'invited'])

        # Descending sort by status ("invited" first, "active" second)
        response = self.client.get(f'{self.list_url}?ordering=-status')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        statuses_desc = [
            (
                'invited'
                if r['invite'] and r['invite']['status'] in ['pending', 'resent']
                else 'active'
            )
            for r in response.data['results']
        ]
        self.assertEqual(statuses_desc[:2], ['invited', 'invited'])
        self.assertEqual(statuses_desc[2:], ['active', 'active', 'active'])

    def test_accepted_invite_populated_when_ordered_descending_by_status(self):
        """
        Ensure accepted invite details are populated for members even when
        ordering puts pending invitations at the beginning of the result list
        (?ordering=-status).
        """
        # Create an invite for registered_invitee_user and accept it
        self._create_invite(self.someuser)
        invitation = OrganizationInvitation.objects.get(
            invitee=self.registered_invitee_user
        )
        self.client.force_login(self.registered_invitee_user)
        self._update_invite(
            self.registered_invitee_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )

        # Request member list with ?ordering=-status where pending invites come first
        self.client.force_login(self.someuser)
        response = self.client.get(f'{self.list_url}?ordering=-status')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Assert that the first result is a pending invite (placing it before members)
        first_item = response.data['results'][0]
        self.assertIsNotNone(first_item['invite'])
        self.assertEqual(
            first_item['invite']['status'], OrganizationInviteStatusChoices.PENDING
        )

        # Find member row for registered_invitee_user
        member_row = next(
            (
                r
                for r in response.data['results']
                if r['user__username'] == self.registered_invitee_user.username
            ),
            None,
        )
        self.assertIsNotNone(member_row)
        self.assertIsNotNone(member_row['invite'])
        self.assertEqual(
            member_row['invite']['invitee'], self.registered_invitee_user.username
        )

    def test_sort_members_by_role(self):
        self._create_invite(self.someuser)
        self.client.force_login(self.someuser)

        ROLE_LEVELS = {'member': 1, 'admin': 2, 'owner': 3}

        # Ascending sort by role privilege: member, admin, owner
        response = self.client.get(f'{self.list_url}?ordering=role')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        role_levels_asc = [
            ROLE_LEVELS[(r['role'] or r['invite']['invitee_role']).lower()]
            for r in response.data['results']
        ]
        self.assertEqual(role_levels_asc, sorted(role_levels_asc))

        # Descending sort by role privilege: owner, admin, member
        response = self.client.get(f'{self.list_url}?ordering=-role')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        role_levels_desc = [
            ROLE_LEVELS[(r['role'] or r['invite']['invitee_role']).lower()]
            for r in response.data['results']
        ]
        self.assertEqual(role_levels_desc, sorted(role_levels_asc, reverse=True))

    def test_sort_members_by_sso_enabled(self):
        # Create SSO account for alice
        SocialAccount.objects.create(
            user=self.alice,
            provider='google',
            uid='alice_sso_uid',
        )
        self.client.force_login(self.someuser)

        # Descending sort by user__has_sso_enabled (alice with SSO first)
        response = self.client.get(f'{self.list_url}?ordering=-user__has_sso_enabled')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        first_member = response.data['results'][0]
        self.assertEqual(first_member['user__username'], 'alice')
        self.assertTrue(first_member['user__has_sso_enabled'])

        # Ascending sort by user__has_sso_enabled (non-SSO members first)
        response = self.client.get(f'{self.list_url}?ordering=user__has_sso_enabled')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        last_member = response.data['results'][-1]
        self.assertEqual(last_member['user__username'], 'alice')
        self.assertTrue(last_member['user__has_sso_enabled'])

    def test_search_members_by_q(self):
        self._create_invite(self.someuser)
        self.client.force_login(self.someuser)

        # Search by username
        response = self.client.get(f'{self.list_url}?q=alice')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['user__username'], 'alice')

        # Search by invitee email/identifier
        response = self.client.get(f'{self.list_url}?q=unregistered_invitee')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(
            response.data['results'][0]['invite']['invitee'],
            'unregistered_invitee@test.com',
        )

        # Search by query that is too short
        response = self.client.get(f'{self.list_url}?q=al')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['detail'], 'Your query is too short')

        # Empty search results
        response = self.client.get(f'{self.list_url}?q=nonexistentuser')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 0)

    def test_default_ordering_places_owner_first_regardless_of_join_date(self):
        new_owner_org_user = OrganizationUser.objects.get(
            organization=self.organization, user=self.admin_user
        )
        OrganizationOwner.objects.filter(organization=self.organization).update(
            organization_user=new_owner_org_user
        )
        # Set explicit join dates where the new owner is newest and the regular
        # member joined before the former owner.
        now = timezone.now()
        OrganizationUser.objects.filter(
            organization=self.organization, user=self.member_user
        ).update(created=now - timedelta(days=2))
        OrganizationUser.objects.filter(
            organization=self.organization, user=self.owner_user
        ).update(created=now - timedelta(days=1))
        OrganizationUser.objects.filter(pk=new_owner_org_user.pk).update(
            created=now + timedelta(days=1)
        )
        self._create_invite(self.admin_user)

        self.client.force_login(self.admin_user)
        response = self.client.get(self.list_url)
        assert response.status_code == status.HTTP_200_OK

        results = response.data['results']
        assert [r['user__username'] for r in results[:3]] == [
            self.admin_user.username,
            self.member_user.username,
            self.owner_user.username,
        ]
        assert results[0]['role'] == ORG_OWNER_ROLE
        assert len(results[3:]) == 2
        assert all(r['user__username'] is None for r in results[3:])

        # Paginated first page starts with owner; second page starts with the
        # earliest non-owner member.
        page_1 = self.client.get(f'{self.list_url}?limit=1&start=0')
        assert page_1.status_code == status.HTTP_200_OK
        assert page_1.data['results'][0]['user__username'] == self.admin_user.username

        page_2 = self.client.get(f'{self.list_url}?limit=1&start=1')
        assert page_2.status_code == status.HTTP_200_OK
        assert page_2.data['results'][0]['user__username'] == self.member_user.username

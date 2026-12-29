from datetime import timedelta
from unittest.mock import patch

from ddt import data, ddt, unpack
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import (
    AuditLog,
    AuditType,
    OrganizationMembershipLog,
)
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.organizations.constants import (
    ORG_ADMIN_ROLE,
    ORG_MEMBER_ROLE,
    ORG_OWNER_ROLE,
)
from kobo.apps.organizations.models import (
    OrganizationInvitation,
    OrganizationInviteStatusChoices,
    OrganizationUser,
)
from kobo.apps.organizations.tests.test_organizations_api import (
    BaseOrganizationAssetApiTestCase,
)
from kobo.apps.project_ownership.models import OrgOwnershipTransferInvite
from kpi.urls.router_api_v2 import URL_NAMESPACE


@ddt
class OrganizationMembershipLogTestCase(BaseOrganizationAssetApiTestCase):
    fixtures = ['test_data']
    URL_NAMESPACE = URL_NAMESPACE

    def setUp(self):
        super().setUp()
        self.owner_user = self.someuser
        self.admin_user = self.anotheruser
        self.member_user = self.alice
        self.external_user = self.bob
        self.logs_url = self._org_url('organization-membership-logs-list')

    def test_invite_registered_user(self):
        self._invite('bob', role=ORG_ADMIN_ROLE)
        self._assert_logged(
            OrganizationMembershipLog.objects.get(),
            AuditAction.INVITE_MEMBER,
            self.owner_user,
            affected_username='bob',
            new_role=ORG_ADMIN_ROLE,
        )

    def test_invite_email_address(self):
        self._invite('new@example.com')
        self._assert_logged(
            OrganizationMembershipLog.objects.get(),
            AuditAction.INVITE_MEMBER,
            self.owner_user,
            affected_email='new@example.com',
            new_role=ORG_MEMBER_ROLE,
        )

    def test_rejected_invite_is_not_logged(self):
        self.client.force_login(self.member_user)
        response = self.client.post(
            self._org_url('organization-invites-list'), data={'invitees': ['bob']}
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert not OrganizationMembershipLog.objects.exists()

    @data(
        ('bob', None),
        ('bob@bob.com', 'bob@bob.com'),
    )
    @unpack
    def test_accept_invite(self, invitee, expected_email):
        invite = self._invite(invitee, role=ORG_ADMIN_ROLE)
        response = self._patch_invite(self.bob, invite, status='accepted')
        assert response.status_code == status.HTTP_200_OK
        assert OrganizationMembershipLog.objects.count() == 2
        self._assert_logged(
            OrganizationMembershipLog.objects.latest('id'),
            AuditAction.ACCEPT_MEMBER_INVITE,
            self.bob,
            affected_username='bob',
            affected_email=expected_email,
            new_role=ORG_ADMIN_ROLE,
        )

    def test_resent_and_declined_invites_are_not_logged(self):
        invite = self._invite('bob')
        with override_settings(ORG_INVITATION_RESENT_RESET_AFTER=0):
            response = self._patch_invite(
                self.owner_user, invite, status=OrganizationInviteStatusChoices.RESENT
            )
        assert response.status_code == status.HTTP_200_OK
        response = self._patch_invite(self.bob, invite, status='declined')
        assert response.status_code == status.HTTP_200_OK
        log = OrganizationMembershipLog.objects.get()
        assert log.action == AuditAction.INVITE_MEMBER

    @data(
        ('alice', ORG_MEMBER_ROLE, ORG_ADMIN_ROLE),
        ('anotheruser', ORG_ADMIN_ROLE, ORG_MEMBER_ROLE),
    )
    @unpack
    def test_change_role(self, username, previous_role, new_role):
        response = self._patch_role(username, new_role)
        assert response.status_code == status.HTTP_200_OK
        self._assert_logged(
            OrganizationMembershipLog.objects.get(),
            AuditAction.UPDATE_MEMBER_ROLE,
            self.owner_user,
            affected_username=username,
            previous_role=previous_role,
            new_role=new_role,
        )

    def test_unchanged_role_is_not_logged(self):
        response = self._patch_role('alice', ORG_MEMBER_ROLE)
        assert response.status_code == status.HTTP_200_OK
        assert not OrganizationMembershipLog.objects.exists()

    @data(
        ('alice', ORG_MEMBER_ROLE),
        ('anotheruser', ORG_ADMIN_ROLE),
    )
    @unpack
    def test_remove_member(self, username, previous_role):
        self.client.force_login(self.owner_user)
        response = self.client.delete(
            self._org_url('organization-members-detail', username=username)
        )
        assert response.status_code == status.HTTP_204_NO_CONTENT
        self._assert_logged(
            OrganizationMembershipLog.objects.get(),
            AuditAction.REMOVE_MEMBER,
            self.owner_user,
            affected_username=username,
            previous_role=previous_role,
        )

    def test_change_is_rolled_back_if_it_cannot_be_logged(self):
        self.client.force_login(self.owner_user)
        with patch.object(OrganizationMembershipLog, 'log', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.client.delete(
                    self._org_url('organization-members-detail', username='alice')
                )
        assert OrganizationUser.objects.filter(
            organization=self.organization, user=self.alice
        ).exists()

    def test_accept_ownership_transfer(self):
        self.client.force_login(self.owner_user)
        self.client.post(
            self._org_url('organization-ownership-transfers-list'),
            data={'recipient': 'anotheruser', 'billing_review_requested': False},
        )
        transfer = OrgOwnershipTransferInvite.objects.get()
        # Nothing changes until the transfer is accepted
        assert not OrganizationMembershipLog.objects.exists()

        accept_url = self._org_url(
            'organization-ownership-transfers-accept', uid=transfer.uid
        )
        self.client.force_login(self.admin_user)
        response = self.client.patch(accept_url)
        assert response.status_code == status.HTTP_200_OK

        previous_owner_log, new_owner_log = OrganizationMembershipLog.objects.order_by(
            'id'
        )
        self._assert_logged(
            previous_owner_log,
            AuditAction.UPDATE_MEMBER_ROLE,
            self.admin_user,
            affected_username='someuser',
            previous_role=ORG_OWNER_ROLE,
            new_role=ORG_ADMIN_ROLE,
        )
        self._assert_logged(
            new_owner_log,
            AuditAction.UPDATE_MEMBER_ROLE,
            self.admin_user,
            affected_username='anotheruser',
            previous_role=ORG_ADMIN_ROLE,
            new_role=ORG_OWNER_ROLE,
        )

        # A second attempt fails and must not add events
        self.client.patch(accept_url)
        assert OrganizationMembershipLog.objects.count() == 2

    @data(
        ('owner', status.HTTP_200_OK),
        ('admin', status.HTTP_200_OK),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_404_NOT_FOUND),
        ('anonymous', status.HTTP_401_UNAUTHORIZED),
    )
    @unpack
    def test_list_permissions(self, user_role, expected_status):
        self._create_log()
        if user_role == 'anonymous':
            self.client.logout()
        else:
            self.client.force_login(getattr(self, f'{user_role}_user'))
        response = self.client.get(self.logs_url)
        assert response.status_code == expected_status

    def test_other_organization_owner_and_admin_cannot_list(self):
        self._create_log()
        other_organization = self.bob.organization
        other_organization.mmo_override = True
        other_organization.save(update_fields=['mmo_override'])
        other_admin = User.objects.create_user(username='other', password='other')
        other_admin.organization.delete()
        other_organization.add_user(other_admin, is_admin=True)

        for user in (self.bob, other_admin):
            self._assert_cannot_list(user, status.HTTP_404_NOT_FOUND)

    def test_superuser_outside_the_organization_cannot_list(self):
        self._create_log()
        superuser = User.objects.create_superuser(
            username='outsider', password='outsider', email='outsider@example.com'
        )
        self._assert_cannot_list(superuser, status.HTTP_404_NOT_FOUND)

    def test_invited_admin_cannot_list_before_accepting(self):
        invite = self._invite('bob', role=ORG_ADMIN_ROLE)
        self._assert_cannot_list(self.bob, status.HTTP_404_NOT_FOUND)

        self._patch_invite(self.bob, invite, status='accepted')
        assert self.client.get(self.logs_url).status_code == status.HTTP_200_OK

    def test_demoted_admin_cannot_list(self):
        self._patch_role('anotheruser', ORG_MEMBER_ROLE)
        self._assert_cannot_list(self.admin_user, status.HTTP_403_FORBIDDEN)

    def test_removed_admin_cannot_list(self):
        self.client.force_login(self.owner_user)
        self.client.delete(
            self._org_url('organization-members-detail', username='anotheruser')
        )
        self._assert_cannot_list(self.admin_user, status.HTTP_404_NOT_FOUND)

    def test_unknown_organization_is_not_found(self):
        self.client.force_login(self.owner_user)
        url = self.logs_url.replace(self.organization.id, 'orgDoesNotExist')
        assert self.client.get(url).status_code == status.HTTP_404_NOT_FOUND

    @data('post', 'put', 'patch', 'delete')
    def test_list_is_read_only(self, method):
        self.client.force_login(self.owner_user)
        response = getattr(self.client, method)(self.logs_url)
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED

    def test_list_only_returns_membership_logs_of_the_organization(self):
        first = self._create_log()
        second = self._create_log()
        self._create_log(
            organization_id=self.bob.organization.id, performed_by=self.bob
        )
        AuditLog.objects.create(
            user=self.owner_user,
            app_label='organizations',
            model_name='organization',
            object_id=self.organization.id,
            action=AuditAction.ADMIN_UPDATE,
            log_type=AuditType.ADMIN_INTERFACE,
        )

        self.client.force_login(self.admin_user)
        response = self.client.get(self.logs_url)
        assert response.data['count'] == 2
        expected_dates = [
            log.date_created.strftime('%Y-%m-%dT%H:%M:%SZ') for log in (second, first)
        ]
        results = response.data['results']
        assert [result['date_created'] for result in results] == expected_dates
        assert set(results[0]) == {
            'user',
            'user_uid',
            'username',
            'action',
            'metadata',
            'date_created',
        }
        assert results[0]['username'] == 'someuser'
        assert results[0]['user'].endswith('/api/v2/users/someuser/')

    def test_list_is_sorted_by_most_recent_first(self):
        oldest = self._create_log()
        newest = self._create_log()
        middle = self._create_log()
        for log, days in ((oldest, 3), (middle, 2), (newest, 1)):
            AuditLog.objects.filter(pk=log.pk).update(
                date_created=timezone.now() - timedelta(days=days)
            )
        self.client.force_login(self.owner_user)
        dates = [
            result['date_created']
            for result in self.client.get(self.logs_url).data['results']
        ]
        assert len(dates) == 3
        assert dates == sorted(dates, reverse=True)

    @override_settings(AUDIT_LOG_LIFESPAN=5)
    def test_list_excludes_logs_older_than_the_lookback_limit(self):
        log = self._create_log()
        AuditLog.objects.filter(pk=log.pk).update(
            date_created=timezone.now() - timedelta(days=10)
        )
        self.client.force_login(self.owner_user)
        assert self.client.get(self.logs_url).data['results'] == []

    def test_usernames_are_kept_after_the_performer_is_deleted(self):
        former_admin = User.objects.create_user(username='former', password='former')
        self._create_log(performed_by=former_admin)
        former_admin.delete()

        self.client.force_login(self.owner_user)
        result = self.client.get(self.logs_url).data['results'][0]
        assert result['user'] is None
        assert result['username'] == 'former'
        assert result['metadata']['affected_username'] == 'jane'

    def _assert_cannot_list(self, user, expected_status):
        self.client.force_login(user)
        response = self.client.get(self.logs_url)
        assert response.status_code == expected_status
        assert 'results' not in response.data

    def _assert_logged(self, log, action, performed_by, **metadata):
        assert log.action == action
        assert log.log_type == AuditType.ORGANIZATION_MEMBERSHIP
        assert log.object_id == self.organization.id
        assert log.user == performed_by
        assert log.user_uid == performed_by.extra_details.uid
        assert log.metadata == {
            'username': performed_by.username,
            'affected_username': None,
            'affected_email': None,
            'previous_role': None,
            'new_role': None,
            **metadata,
        }

    def _create_log(self, organization_id=None, **kwargs):
        return OrganizationMembershipLog.log(
            AuditAction.REMOVE_MEMBER,
            organization_id=organization_id or self.organization.id,
            performed_by=kwargs.pop('performed_by', self.owner_user),
            affected_username='jane',
            previous_role=ORG_MEMBER_ROLE,
        )

    def _invite(self, invitee, role=ORG_MEMBER_ROLE):
        self.client.force_login(self.owner_user)
        response = self.client.post(
            self._org_url('organization-invites-list'),
            data={'invitees': [invitee], 'role': role},
        )
        assert response.status_code == status.HTTP_201_CREATED
        return OrganizationInvitation.objects.latest('id')

    def _org_url(self, name, **kwargs):
        return reverse(
            self._get_endpoint(name),
            kwargs={'uid_organization': self.organization.id, **kwargs},
        )

    def _patch_invite(self, user, invite, **payload):
        self.client.force_login(user)
        return self.client.patch(
            self._org_url('organization-invites-detail', guid=invite.guid),
            data=payload,
        )

    def _patch_role(self, username, role):
        self.client.force_login(self.owner_user)
        return self.client.patch(
            self._org_url('organization-members-detail', username=username),
            data={'role': role},
        )

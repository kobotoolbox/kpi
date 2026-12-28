import math
import threading
import time
from datetime import timedelta
from unittest.mock import patch

from constance.test import override_config
from ddt import data, ddt, unpack
from django.conf import settings
from django.core import mail
from django.db import connection, connections, transaction
from django.db.models import Q
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.organizations.constants import (
    INVALID_ROLE_ERROR,
    INVITE_ALREADY_ACCEPTED_ERROR,
    INVITE_CANNOT_BE_RESENT_ERROR,
    INVITE_MEMBER_ERROR,
    INVITE_NOT_PENDING_ERROR,
    INVITE_OWNER_ERROR,
    INVITE_RESENT_TOO_QUICKLY_ERROR,
    INVITE_ROLE_LOCKED_ERROR,
    INVITE_STATUS_RESERVED_ERROR,
    ORG_ADMIN_ROLE,
    ORG_EXTERNAL_ROLE,
    ORG_MEMBER_ROLE,
)
from kobo.apps.organizations.models import (
    Organization,
    OrganizationInvitation,
    OrganizationInviteStatusChoices,
)
from kobo.apps.organizations.tasks import mark_organization_invite_as_expired
from kobo.apps.organizations.tests.test_organizations_api import (
    BaseOrganizationAssetApiTestCase,
)
from kobo.apps.organizations.views import OrgMembershipInviteViewSet
from kpi.exceptions import MailerError
from kpi.models import Asset
from kpi.tests.utils.transaction import immediate_on_commit
from kpi.urls.router_api_v2 import URL_NAMESPACE
from kpi.utils.placeholders import replace_placeholders


class BaseOrganizationInviteTestCase(BaseOrganizationAssetApiTestCase):
    fixtures = ['test_data']
    URL_NAMESPACE = URL_NAMESPACE

    def setUp(self):
        super().setUp()
        self.organization = self.someuser.organization
        self.owner_user = self.someuser
        self.admin_user = self.anotheruser
        self.member_user = self.alice
        self.external_user = self.bob

        self.list_url = reverse(
            self._get_endpoint('organization-invites-list'),
            kwargs={'uid_organization': self.organization.id},
        )
        self.detail_url = lambda guid: reverse(
            self._get_endpoint('organization-invites-detail'),
            kwargs={'uid_organization': self.organization.id, 'guid': guid},
        )
        self.invitation_data = {'invitees': ['bob', 'unregistereduser@example.com']}

    def _create_invite(self, invited_by):
        """
        Helper method to create invitations
        """
        self.client.force_login(invited_by)
        return self.client.post(self.list_url, data=self.invitation_data)

    def _update_invite(self, user, guid, status):
        """
        Helper method to update invitation status
        """
        self.client.force_login(user)
        return self.client.patch(self.detail_url(guid), data={'status': status})


@ddt
class OrganizationInviteTestCase(BaseOrganizationInviteTestCase):

    @data(
        ('owner', status.HTTP_201_CREATED),
        ('admin', status.HTTP_201_CREATED),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_404_NOT_FOUND),
    )
    @unpack
    def test_user_can_send_invitation(self, user_role, expected_status):
        """
        Test that only organization owner or admin can create invitations
        """
        user = getattr(self, f'{user_role}_user')
        response = self._create_invite(user)
        self.assertEqual(response.status_code, expected_status)
        if response.status_code == status.HTTP_201_CREATED:
            self.assertEqual(len(response.data), len(self.invitation_data['invitees']))
            for index, invitation in enumerate(response.data):
                self.assertIn(invitation['invitee'], self.invitation_data['invitees'])
                # Check that the email was sent
                invite = User.objects.filter(
                    Q(username=invitation['invitee']) | Q(email=invitation['invitee'])
                ).first()
                self.assertEqual(
                    mail.outbox[index].to[0],
                    invite.email if invite else invitation['invitee'],
                )

    def test_invitation_is_still_created_when_the_email_fails_to_send(self):
        """
        A `MailerError` while sending the invite email must be caught and
        logged, not left to propagate and fail the request: the invitation
        itself should still be created.
        """
        with patch(
            'kobo.apps.organizations.models.Mailer.send',
            side_effect=MailerError('boom'),
        ):
            response = self._create_invite(self.owner_user)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 0)

    @data(
        ('owner', status.HTTP_200_OK),
        ('admin', status.HTTP_200_OK),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_400_BAD_REQUEST),
    )
    @unpack
    def test_user_can_resend_invitation(self, user_role, expected_status):
        """
        Test that only the org owner or admins can resend an existing invitation
        """
        self._create_invite(self.owner_user)
        user = getattr(self, f'{user_role}_user')

        # Get mail count before resending the invitation
        initial_mail_count = len(mail.outbox)

        self.client.force_login(user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        # Update invitation like it was created 10 minutes ago to test
        # two resent PATCH requests in a row.
        fake_date_created = timezone.now() - timedelta(
            seconds=settings.ORG_INVITATION_RESENT_RESET_AFTER + 60
        )
        OrganizationInvitation.objects.filter(id=invitation.pk).update(
            created=fake_date_created, modified=fake_date_created
        )

        response = self.client.patch(
            self.detail_url(invitation.guid),
            data={'status': OrganizationInviteStatusChoices.RESENT},
        )
        self.assertEqual(response.status_code, expected_status)
        if response.status_code == status.HTTP_200_OK:
            self.assertEqual(
                response.data['status'], OrganizationInviteStatusChoices.PENDING
            )

            # Verify an additional email has been sent
            self.assertEqual(len(mail.outbox), initial_mail_count + 1)
            resent_email = mail.outbox[-1]
            self.assertEqual(resent_email.to[0], invitation.invitee.email)
            self.assertIn(
                f"You're invited to join {self.organization.name} organization",
                resent_email.subject,
            )

    def test_admin_cannot_resend_invitation_several_times_in_a_row(self):
        """
        Test that only the organization owner or admins can resend an invitation
        """
        self._create_invite(self.owner_user)
        user = self.admin_user
        self.client.force_login(user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)

        # Update invitation like it was created 10 minutes ago to test
        # two resent PATCH requests in a row.
        fake_date_created = timezone.now() - timedelta(
            seconds=settings.ORG_INVITATION_RESENT_RESET_AFTER + 60
        )
        OrganizationInvitation.objects.filter(id=invitation.pk).update(
            created=fake_date_created, modified=fake_date_created
        )

        # The first request should be ok
        response = self.client.patch(
            self.detail_url(invitation.guid),
            data={'status': OrganizationInviteStatusChoices.RESENT},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # The second request should be blocked
        response = self.client.patch(
            self.detail_url(invitation.guid),
            data={'status': OrganizationInviteStatusChoices.RESENT},
        )
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        assert 'Retry-After' in response.headers
        # `Retry-After` stays in seconds, the message is rounded up to minutes.
        self.assertEqual(
            response.data['detail'],
            replace_placeholders(
                str(INVITE_RESENT_TOO_QUICKLY_ERROR),
                minutes=str(math.ceil(int(response.headers['Retry-After']) / 60)),
            ),
        )

    def test_admin_cannot_resend_invitation_if_not_pending(self):
        """
        Test that only the organization owner or admins can resend an invitation
        """
        self._create_invite(self.owner_user)
        user = self.admin_user
        self.client.force_login(user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)

        # First cancel the invitation
        response = self.client.patch(
            self.detail_url(invitation.guid),
            data={'status': OrganizationInviteStatusChoices.CANCELLED},
        )
        assert response.status_code == status.HTTP_200_OK

        # Try to resend it
        response = self.client.patch(
            self.detail_url(invitation.guid),
            data={'status': OrganizationInviteStatusChoices.RESENT},
        )
        self.assertContains(
            response,
            'Invitation cannot be resent',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    @data(
        ('owner', status.HTTP_200_OK),
        ('admin', status.HTTP_200_OK),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_400_BAD_REQUEST),
    )
    @unpack
    def test_user_can_cancel_invitation(self, user_role, expected_status):
        """
        Test that only organization owner or admin can cancel an invitation
        """
        self._create_invite(self.owner_user)
        user = getattr(self, f'{user_role}_user')
        self.client.force_login(user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self.client.patch(
            self.detail_url(invitation.guid),
            data={'status': OrganizationInviteStatusChoices.CANCELLED},
        )
        self.assertEqual(response.status_code, expected_status)
        if response.status_code == status.HTTP_200_OK:
            self.assertEqual(
                response.data['status'],
                OrganizationInviteStatusChoices.CANCELLED,
            )

            # Ensure the admin can re-invite the same user after canceling
            self.client.force_login(self.owner_user)
            response = self.client.post(self.list_url, data={'invitees': ['bob']})
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_list_invitations(self):
        """
        Test listing of invitations by the organization owner
        """
        self._create_invite(self.owner_user)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for invite in response.data['results']:
            self.assertIn('url', invite)
            self.assertIn('invitee', invite)
            self.assertIn('invited_by', invite)

        # Test that a user from another organization cannot see invitations
        self.another_owner_user = User.objects.create_user(
            username='another_owner_user',
            email='another_owner_user@example.com',
            password='password',
        )
        self.another_organization = Organization.objects.create(
            id='org1234', name='Another Organization', mmo_override=True
        )
        self.another_organization.add_user(self.another_owner_user)
        self.client.force_login(self.another_owner_user)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_registered_user_can_accept_invitation(self):
        self._create_invite(self.owner_user)
        self.client.force_login(self.external_user)
        create_asset_response = self._create_asset_by_bob()
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        with immediate_on_commit():
            response = self._update_invite(
                self.external_user,
                invitation.guid,
                OrganizationInviteStatusChoices.ACCEPTED,
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['status'], OrganizationInviteStatusChoices.ACCEPTED
        )

        bob_asset = Asset.objects.get(uid=create_asset_response.data['uid'])
        self.assertEqual(bob_asset.owner, self.owner_user)
        self.assertEqual(mail.outbox[2].to[0], invitation.invited_by.email)

    def test_registered_user_can_decline_invitation(self):
        """
        Test that a registered user can decline an invitation
        """
        self._create_invite(self.owner_user)
        create_asset_response = self._create_asset_by_bob()
        self.client.force_login(self.external_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self._update_invite(
            self.external_user,
            invitation.guid,
            OrganizationInviteStatusChoices.DECLINED,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['status'], OrganizationInviteStatusChoices.DECLINED
        )

        bob_asset = Asset.objects.get(uid=create_asset_response.data['uid'])
        self.assertEqual(bob_asset.owner, self.external_user)
        self.assertEqual(mail.outbox[2].to[0], invitation.invited_by.email)

        # Ensure the admin can re-invite the same user after declining
        self.client.force_login(self.owner_user)
        response = self.client.post(self.list_url, data={'invitees': ['bob']})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_unregistered_user_can_accept_invitation(self):
        """
        Test that an unregistered user can update their invitation status
        """
        self._create_invite(self.owner_user)
        self.new_user = User.objects.create_user(
            username='new_user',
            email='unregistereduser@example.com',
            password='new_user',
        )
        self.client.force_login(self.new_user)
        invitation = OrganizationInvitation.objects.get(
            invitee_identifier=self.new_user.email
        )
        response = self._update_invite(
            self.new_user, invitation.guid, OrganizationInviteStatusChoices.ACCEPTED
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['status'], OrganizationInviteStatusChoices.ACCEPTED
        )
        self.assertEqual(mail.outbox[2].to[0], invitation.invited_by.email)

    @data(('admin', status.HTTP_201_CREATED), ('member', status.HTTP_201_CREATED))
    @unpack
    def test_user_invitation_by_role(self, role, expected_status):
        """
        Test that a user can be invited as an admin or member
        """
        self.invitation_data['role'] = role
        response = self._create_invite(self.owner_user)
        self.assertEqual(response.status_code, expected_status)
        self.assertEqual(response.data[0]['invitee_role'], role)
        self.client.force_login(self.external_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self._update_invite(
            self.external_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['status'], OrganizationInviteStatusChoices.ACCEPTED
        )
        self.assertEqual(response.data['invitee_role'], role)
        self.assertEqual(self.organization.get_user_role(self.external_user), role)

    @data(
        ('owner', status.HTTP_204_NO_CONTENT),
        ('admin', status.HTTP_204_NO_CONTENT),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_404_NOT_FOUND),
    )
    @unpack
    def test_owner_or_admin_can_delete_invitation(self, user_role, expected_status):
        """
        Test that the organization owner and admin can delete an invitation
        """
        self._create_invite(self.owner_user)
        user = getattr(self, f'{user_role}_user')
        self.client.force_login(user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self.client.delete(self.detail_url(invitation.guid))
        self.assertEqual(response.status_code, expected_status)

    @data(
        ('owner', status.HTTP_200_OK),
        ('admin', status.HTTP_200_OK),
        ('member', status.HTTP_403_FORBIDDEN),
        ('external', status.HTTP_400_BAD_REQUEST),
    )
    @unpack
    def test_user_can_update_invitee_role(self, user_role, expected_status):
        """
        Test that the organization owner or admin can update the role of an invitee
        """
        self._create_invite(self.owner_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        self.assertTrue(invitation.invitee_role, ORG_MEMBER_ROLE)
        user = getattr(self, f'{user_role}_user')
        self.client.force_login(user)
        response = self.client.patch(
            self.detail_url(invitation.guid), data={'role': ORG_ADMIN_ROLE}
        )
        self.assertEqual(response.status_code, expected_status)
        if response.status_code == status.HTTP_200_OK:
            self.assertEqual(response.data['invitee_role'], ORG_ADMIN_ROLE)
            self.assertTrue(invitation.invitee_role, ORG_ADMIN_ROLE)

            # Accept the invitation
            self.client.force_login(self.external_user)
            response = self._update_invite(
                self.external_user,
                invitation.guid,
                OrganizationInviteStatusChoices.ACCEPTED,
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.data['status'],
                OrganizationInviteStatusChoices.ACCEPTED,
            )
            self.assertTrue(self.organization.is_admin(self.external_user))

            # Attempt to change the role after accepting the invitation
            self.client.force_login(user)
            response = self.client.patch(
                self.detail_url(invitation.guid), data={'role': ORG_MEMBER_ROLE}
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @override_config(ORGANIZATION_INVITE_EXPIRY=0)
    def test_sender_receives_expired_notification(self):
        """
        Test that the organization owner receives an email notification
        when an invitation expires
        """
        OrganizationInvitation.objects.create(
            invited_by=self.someuser,
            invitee=self.external_user,
            organization=self.organization,
        )

        mark_organization_invite_as_expired()

        self.assertEqual(mail.outbox[0].to[0], self.someuser.email)
        self.assertEqual(mail.outbox[0].subject, 'Organization invite has expired')

    @override_config(ORGANIZATION_INVITE_EXPIRY=0)
    def test_admin_can_reinvite_user_after_expired_invitation(self):
        """
        Test that an admin can re-invite a user after expiration
        """
        self._create_invite(self.owner_user)
        mark_organization_invite_as_expired()
        response = self.client.post(self.list_url, data={'invitees': ['bob']})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)


@ddt
class OrganizationInviteValidationTestCase(BaseOrganizationInviteTestCase):

    def test_invitee_cannot_accept_invitation_twice(self):
        """
        Test that a user cannot accept an invitation that has already
        been accepted
        """
        self._create_invite(self.owner_user)
        self.client.force_login(self.external_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self._update_invite(
            self.external_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['status'], OrganizationInviteStatusChoices.ACCEPTED
        )

        # Attempt to accept the invitation again
        response = self._update_invite(
            self.external_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['detail'], str(INVITE_ALREADY_ACCEPTED_ERROR))

    @data(
        (OrganizationInviteStatusChoices.EXPIRED, 'accepted'),
        (OrganizationInviteStatusChoices.EXPIRED, 'declined'),
        (OrganizationInviteStatusChoices.CANCELLED, 'accepted'),
        (OrganizationInviteStatusChoices.CANCELLED, 'declined'),
        (OrganizationInviteStatusChoices.DECLINED, 'accepted'),
        (OrganizationInviteStatusChoices.DECLINED, 'declined'),
    )
    @unpack
    def test_invitee_cannot_respond_to_non_pending_invitation(
        self, current_status, new_status
    ):
        """
        Test that an invitee can only accept or decline a pending invitation.

        Once an invitation is expired, cancelled or declined, any response is
        refused: its status does not change, the invitee does not join the
        organization, and no email is sent to the person who invited them
        """
        self._create_invite(self.owner_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        invitation.status = current_status
        invitation.save(update_fields=['status'])
        mail.outbox.clear()

        response = self._update_invite(self.external_user, invitation.guid, new_status)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['detail'], str(INVITE_NOT_PENDING_ERROR))
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, current_status)
        self.assertEqual(
            self.organization.get_user_role(self.external_user), ORG_EXTERNAL_ROLE
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_invitee_cannot_accept_if_invitation_is_cancelled_after_loading(self):
        """
        Test that the latest status in the database is used, not the one read
        at the beginning of the request.

        `stale_invitation` still says "pending" in memory, but the invitation
        is cancelled in the database. This is what a request sees when an admin
        cancels the invitation while the invitee is accepting it
        """
        self._create_invite(self.owner_user)
        stale_invitation = OrganizationInvitation.objects.get(
            invitee=self.external_user
        )
        OrganizationInvitation.objects.filter(pk=stale_invitation.pk).update(
            status=OrganizationInviteStatusChoices.CANCELLED
        )

        with patch.object(
            OrgMembershipInviteViewSet, 'get_object', return_value=stale_invitation
        ):
            response = self._update_invite(
                self.external_user,
                stale_invitation.guid,
                OrganizationInviteStatusChoices.ACCEPTED,
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['detail'], str(INVITE_NOT_PENDING_ERROR))
        stale_invitation.refresh_from_db()
        self.assertEqual(
            stale_invitation.status, OrganizationInviteStatusChoices.CANCELLED
        )
        self.assertEqual(
            self.organization.get_user_role(self.external_user), ORG_EXTERNAL_ROLE
        )

    def test_expired_email_invitation_is_not_assigned_to_the_user(self):
        """
        Test that a refused response does not link the invitation to a user.

        An invitation sent to an email address has no `invitee` until someone
        with that address accepts it. If it has expired, accepting it must fail
        and leave `invitee` empty
        """
        self._create_invite(self.owner_user)
        new_user = User.objects.create_user(
            username='new_user',
            email='unregistereduser@example.com',
            password='password',
        )
        invitation = OrganizationInvitation.objects.get(
            invitee_identifier=new_user.email
        )
        invitation.status = OrganizationInviteStatusChoices.EXPIRED
        invitation.save(update_fields=['status'])

        response = self._update_invite(
            new_user, invitation.guid, OrganizationInviteStatusChoices.ACCEPTED
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        invitation.refresh_from_db()
        self.assertIsNone(invitation.invitee)

    def test_removed_member_cannot_rejoin_with_accepted_invitation(self):
        """
        Test that an invitation can only be used once.

        The invitation keeps its "accepted" status after the member is removed
        from the organization. They can neither accept it again nor change it to
        "declined", and need a new invitation to come back
        """
        self._create_invite(self.owner_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self._update_invite(
            self.external_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.client.force_login(self.owner_user)
        response = self.client.delete(
            reverse(
                self._get_endpoint('organization-members-detail'),
                kwargs={
                    'uid_organization': self.organization.id,
                    'username': self.external_user.username,
                },
            )
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        for new_status in OrganizationInviteStatusChoices.get_member_choices():
            response = self._update_invite(
                self.external_user, invitation.guid, new_status
            )
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(
                response.data['detail'], str(INVITE_ALREADY_ACCEPTED_ERROR)
            )

        invitation.refresh_from_db()
        self.assertEqual(invitation.status, OrganizationInviteStatusChoices.ACCEPTED)
        self.assertEqual(
            self.organization.get_user_role(self.external_user), ORG_EXTERNAL_ROLE
        )

    def test_invitee_cannot_accept_if_already_member_of_organization(self):
        """
        Test that a user cannot accept an invitation if they are already a part
        of another organization
        """
        self.another_owner_user = User.objects.create_user(
            username='another_owner_user',
            email='another_owner_user@example.com',
            password='password',
        )
        self.another_admin_user = User.objects.create_user(
            username='another_admin_user',
            email='another_admin_user@example.com',
            password='password',
        )
        self.another_organization = Organization.objects.create(
            id='org1234', name='Another Organization', mmo_override=True
        )
        self.another_organization.add_user(self.another_owner_user)
        self.another_organization.add_user(self.another_admin_user, is_admin=True)
        self.invitation_data['invitees'] = ['another_owner_user', 'another_admin_user']
        self._create_invite(self.owner_user)

        # Attempt to accept the invitation as the owner of another organization
        self.client.force_login(self.another_owner_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.another_owner_user)
        response = self._update_invite(
            self.another_owner_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            response.data['detail'],
            replace_placeholders(
                str(INVITE_OWNER_ERROR),
                organization_name=self.another_organization.name,
            ),
        )

        # Attempt to accept the invitation as an admin of another organization
        self.client.force_login(self.another_admin_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.another_admin_user)
        response = self._update_invite(
            self.another_admin_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            response.data['detail'],
            replace_placeholders(
                str(INVITE_MEMBER_ERROR),
                organization_name=self.another_organization.name,
            ),
        )

    def test_invitee_with_different_username_cannot_accept_invitation(self):
        """
        Test that a user cannot accept an invitation with a different username
        """
        self._create_invite(self.owner_user)
        self.new_user = User.objects.create_user(
            username='new_user', email='new_user@example.com', password='password'
        )
        self.client.force_login(self.new_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self._update_invite(
            self.new_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invitee_with_different_email_cannot_accept_invitation(self):
        """
        Test that a user cannot accept an invitation with a different email
        """
        self._create_invite(self.owner_user)
        # Create a new user with a different email
        self.new_user = User.objects.create_user(
            username='new_user', email='new_user@example.com', password='password'
        )

        # Attempt to accept the invitation
        self.client.force_login(self.new_user)
        invitation = OrganizationInvitation.objects.get(
            invitee_identifier='unregistereduser@example.com'
        )
        response = self._update_invite(
            self.new_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_admin_cannot_reinvite_active_or_accepted_username(self):
        """
        Ensure that an admin cannot send a new invitation to a username if an
        active invitation already exists or has been accepted
        """
        self.client.force_login(self.owner_user)

        # Send first invitation
        response = self.client.post(self.list_url, data={'invitees': ['bob']})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Attempt to send a duplicate invitation
        response = self.client.post(self.list_url, data={'invitees': ['bob']})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertContains(
            response,
            'An active invitation already exists',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

        # Accept the invitation
        self.client.force_login(self.external_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        response = self._update_invite(
            self.external_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Attempt to send a new invitation after acceptance
        self.client.force_login(self.owner_user)
        response = self.client.post(self.list_url, data={'invitees': ['bob']})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertContains(
            response,
            'User is already a member of this organization.',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

        # Ensure that a new invitation is not sent if the user is already
        # explicitly added to the organization
        response = self.client.post(self.list_url, data={'invitees': ['alice']})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertContains(
            response,
            'User is already a member of this organization.',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    def test_admin_can_reinvite_accepted_email(self):
        """
        Ensure that an admin can send a new invitation to an email address
        after the initial invitation is accepted
        """
        self.client.force_login(self.owner_user)

        # Send first invitation
        email_invitee = 'unregistereduser@example.com'
        response = self.client.post(self.list_url, data={'invitees': [email_invitee]})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Attempt to send a duplicate invitation
        response = self.client.post(self.list_url, data={'invitees': [email_invitee]})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertContains(
            response,
            'An active invitation already exists',
            status_code=status.HTTP_400_BAD_REQUEST,
        )

        # Accept the invitation
        self.new_user = User.objects.create_user(
            username='new_user', email=email_invitee
        )
        self.client.force_login(self.new_user)
        invitation = OrganizationInvitation.objects.get(
            invitee_identifier=self.new_user.email
        )
        response = self._update_invite(
            self.new_user, invitation.guid, OrganizationInviteStatusChoices.ACCEPTED
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Attempt to send a new invitation after acceptance
        self.client.force_login(self.owner_user)
        response = self.client.post(self.list_url, data={'invitees': [email_invitee]})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Ensure that the new invitation is sent to the same email address if
        # the user is explicitly added to the organization
        response = self.client.post(
            self.list_url, data={'invitees': ['alice@alice.com']}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_admin_can_invite_multiple_users_with_same_email(self):
        """
        Ensure that an organization admin can send invitations to an email
        associated with multiple usernames, allowing the user to choose
        which account to accept the invitation with
        """
        email_invitee = 'unregistereduser@example.com'

        first_account = User.objects.create_user(
            username='first_user', email=email_invitee
        )
        second_account = User.objects.create_user(
            username='second_user', email=email_invitee
        )

        # Send the first invitation
        self.client.force_login(self.owner_user)
        response = self.client.post(self.list_url, data={'invitees': [email_invitee]})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # First user accepts the invitation
        self.client.force_login(first_account)
        invitation = OrganizationInvitation.objects.get(
            invitee_identifier=first_account.email
        )
        response = self._update_invite(
            first_account, invitation.guid, OrganizationInviteStatusChoices.ACCEPTED
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['invitee'], first_account.username)

        # Send a new invitation for the same email
        self.client.force_login(self.owner_user)
        response = self.client.post(self.list_url, data={'invitees': [email_invitee]})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Second user accepts the invitation
        self.client.force_login(second_account)
        invitation = OrganizationInvitation.objects.filter(
            invitee_identifier=second_account.email
        ).last()
        response = self._update_invite(
            second_account, invitation.guid, OrganizationInviteStatusChoices.ACCEPTED
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['invitee'], second_account.username)


class OrganizationInviteConcurrencyTestCase(TransactionTestCase):
    """
    Two responses to the same invitation must be handled one at a time.

    Real transactions are needed (hence `TransactionTestCase`): a regular
    `TestCase` runs everything in a single transaction, so one response could
    never wait for the other one to commit
    """

    def setUp(self):
        owner = User.objects.create_user(username='owner', password='owner')
        self.invitee = User.objects.create_user(username='invitee', password='invitee')
        self.organization = owner.organization
        self.organization.mmo_override = True
        self.organization.save(update_fields=['mmo_override'])
        self.invitation = OrganizationInvitation.objects.create(
            invited_by=owner, invitee=self.invitee, organization=self.organization
        )

    def test_competing_responses_are_handled_one_at_a_time(self):
        """
        Test that the first response wins when an invitee declines and accepts
        an invitation at the same time, e.g. from two browser tabs.

        1. The invitee declines, but the transaction is not committed yet
        2. A second thread accepts, and has to wait for the first transaction
        3. The first transaction is committed: the invitation is now declined
        4. The second thread resumes, sees the new status, and is refused
        """
        responses = []
        accept_client, decline_client = self._get_client(), self._get_client()

        def accept():
            try:
                responses.append(
                    self._respond(
                        accept_client, OrganizationInviteStatusChoices.ACCEPTED
                    )
                )
            finally:
                connections.close_all()

        thread = threading.Thread(target=accept)
        with transaction.atomic():
            response = self._respond(
                decline_client, OrganizationInviteStatusChoices.DECLINED
            )
            thread.start()
            is_accept_waiting = self._wait_until_blocking_another_transaction()
        thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertTrue(is_accept_waiting)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(responses[0].status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(responses[0].data['detail'], str(INVITE_NOT_PENDING_ERROR))
        self.invitation.refresh_from_db()
        self.assertEqual(
            self.invitation.status, OrganizationInviteStatusChoices.DECLINED
        )
        self.assertEqual(
            self.organization.get_user_role(self.invitee), ORG_EXTERNAL_ROLE
        )

    def _get_client(self):
        client = APIClient()
        client.force_login(self.invitee)
        return client

    def _respond(self, client, new_status):
        url = reverse(
            f'{URL_NAMESPACE}:organization-invites-detail',
            kwargs={
                'uid_organization': self.organization.id,
                'guid': self.invitation.guid,
            },
        )
        return client.patch(url, data={'status': new_status})

    def _wait_until_blocking_another_transaction(self, timeout=5):
        """
        Return True as soon as PostgreSQL reports that another transaction is
        waiting for a lock held by this one, or False after `timeout` seconds
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with connection.cursor() as cursor:
                cursor.execute(
                    'SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted'
                    ' AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))'
                )
                if cursor.fetchone()[0]:
                    return True
            time.sleep(0.05)
        return False


class OrganizationInviteErrorFormatTestCase(BaseOrganizationInviteTestCase):
    """
    Invite errors must reach the client as a plain `detail` string, so the
    frontend can display them without hard-coding its own copy (DEV-1218).
    """

    def _assert_detail(self, response, expected_message):
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # A `detail` keyed under the field name, or wrapped in a list, is not
        # displayable by the frontend's generic error handler.
        self.assertEqual(response.data['detail'], expected_message)

    def test_resending_non_pending_invite_returns_detail(self):
        self._create_invite(self.owner_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        self._update_invite(
            self.owner_user, invitation.guid, OrganizationInviteStatusChoices.CANCELLED
        )

        response = self._update_invite(
            self.owner_user, invitation.guid, OrganizationInviteStatusChoices.RESENT
        )
        self._assert_detail(response, str(INVITE_CANNOT_BE_RESENT_ERROR))

    def test_reserved_status_returns_detail(self):
        self._create_invite(self.owner_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)

        response = self._update_invite(
            self.owner_user, invitation.guid, OrganizationInviteStatusChoices.EXPIRED
        )
        self._assert_detail(
            response,
            replace_placeholders(
                str(INVITE_STATUS_RESERVED_ERROR),
                status=OrganizationInviteStatusChoices.EXPIRED,
            ),
        )

    def test_changing_role_after_acceptance_returns_detail(self):
        self._create_invite(self.owner_user)
        invitation = OrganizationInvitation.objects.get(invitee=self.external_user)
        self._update_invite(
            self.external_user,
            invitation.guid,
            OrganizationInviteStatusChoices.ACCEPTED,
        )

        self.client.force_login(self.owner_user)
        response = self.client.patch(
            self.detail_url(invitation.guid), data={'role': ORG_ADMIN_ROLE}
        )
        self._assert_detail(response, str(INVITE_ROLE_LOCKED_ERROR))

    def test_updating_member_with_invalid_role_returns_detail(self):
        self.client.force_login(self.owner_user)
        response = self.client.patch(
            reverse(
                self._get_endpoint('organization-members-detail'),
                kwargs={
                    'uid_organization': self.organization.id,
                    'username': self.member_user.username,
                },
            ),
            data={'role': 'not-a-role'},
        )
        self._assert_detail(response, str(INVALID_ROLE_ERROR))

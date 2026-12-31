import math
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.reverse import reverse

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import OrganizationMembershipLog
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.organizations.models import (
    Organization,
    OrganizationInvitation,
    OrganizationInviteStatusChoices,
    OrganizationOwner,
    OrganizationType,
    OrganizationUser,
    create_organization,
)
from kobo.apps.project_ownership.models import (
    InviteStatusChoices,
    OrgOwnershipTransferInvite,
)
from kpi.exceptions import RetryAfterAPIException
from kpi.schema_extensions.v2.organizations.fields import (
    AssetField,
    AssetUsageField,
    MembersField,
    ServiceUsageField,
    UrlField,
    UserRoleField,
)
from kpi.utils.cache import void_cache_for_request
from kpi.utils.object_permission import get_database_user
from kpi.utils.placeholders import replace_placeholders
from kpi.utils.schema_extensions.fields import (
    HyperlinkedIdentityFieldWithSchemaField,
    ReadOnlyFieldWithSchemaField,
)
from .constants import (
    INVALID_ROLE_ERROR,
    INVITE_ALREADY_ACCEPTED_ERROR,
    INVITE_ALREADY_EXISTS_ERROR,
    INVITE_CANNOT_BE_RESENT_ERROR,
    INVITE_MEMBER_ERROR,
    INVITE_NOT_FOUND_ERROR,
    INVITE_NOT_PENDING_ERROR,
    INVITE_OWNER_ERROR,
    INVITE_RESENT_TOO_QUICKLY_ERROR,
    INVITE_ROLE_LOCKED_ERROR,
    INVITE_STATUS_RESERVED_ERROR,
    INVITE_STATUS_UNSETTABLE_ERROR,
    INVITEE_ALREADY_MEMBER_ERROR,
    NOT_ENOUGH_PERMISSIONS_ERROR,
    ORG_ADMIN_ROLE,
    ORG_EXTERNAL_ROLE,
    ORG_MEMBER_ROLE,
    OWNER_ROLE_LOCKED_ERROR,
    OWNERSHIP_TRANSFER_ALREADY_PENDING_ERROR,
    PENDING_TRANSFER_ROLE_LOCKED_ERROR,
    RECIPIENT_AMBIGUOUS_EMAIL_ERROR,
    RECIPIENT_MUST_BE_ADMIN_ERROR,
    USER_DOES_NOT_EXIST_ERROR,
)
from .exceptions import InvalidMembershipRequest
from .tasks import transfer_member_data_ownership_to_org


class OrganizationUserSerializer(serializers.ModelSerializer):
    invite = serializers.SerializerMethodField()
    pending_transfer = serializers.SerializerMethodField()
    user = serializers.HyperlinkedRelatedField(
        lookup_field='username',
        view_name='user-kpi-detail',
        read_only=True,
    )
    role = serializers.CharField()
    user__has_mfa_enabled = serializers.BooleanField(
        source='has_mfa_enabled', read_only=True
    )
    user__has_sso_enabled = serializers.BooleanField(
        source='has_sso_enabled', read_only=True
    )
    url = serializers.SerializerMethodField()
    date_joined = serializers.DateTimeField(
        source='created', format='%Y-%m-%dT%H:%M:%SZ', read_only=True
    )
    user__username = serializers.ReadOnlyField(source='user.username')
    user__extra_details__name = ReadOnlyFieldWithSchemaField(
        schema_field=OpenApiTypes.STR, source='user.extra_details.data.name'
    )
    user__email = serializers.ReadOnlyField(source='user.email')
    user__is_active = serializers.ReadOnlyField(source='user.is_active')

    class Meta:
        model = OrganizationUser
        fields = [
            'url',
            'user',
            'user__username',
            'user__email',
            'user__extra_details__name',
            'role',
            'user__has_mfa_enabled',
            'user__has_sso_enabled',
            'date_joined',
            'user__is_active',
            'invite',
            'pending_transfer',
        ]

    @extend_schema_field(OpenApiTypes.URI)
    def get_url(self, obj):

        request = self.context.get('request')
        return reverse(
            'organization-members-detail',
            kwargs={
                'uid_organization': obj.organization.id,
                'username': obj.user.username
            },
            request=request
        )

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_invite(self, obj):
        """
        Get the latest invite for the user if it exists
        """
        try:
            invites_per_member = self.context['invites_per_member']
        except KeyError:
            invite = (
                OrganizationInvitation.objects.filter(
                    organization=obj.organization, invitee=obj.user
                )
                .order_by('-created')
                .first()
            )
        else:
            invite = invites_per_member.get(obj.user_id)

        if invite:
            return OrgMembershipInviteSerializer(invite, context=self.context).data

        return None

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_pending_transfer(self, obj):
        """
        Get the active pending ownership transfer for the user if it exists.
        Exposed to organization admins (including the owner) and the recipient member.
        """
        request = self.context.get('request')
        if not request or not request.user.is_authenticated:
            return None

        request_user = get_database_user(request.user)

        if not (
            obj.organization.is_admin(request_user) or obj.user_id == request_user.id
        ):
            return None

        try:
            pending_transfers_per_member = self.context['pending_transfers_per_member']
        except KeyError:
            transfer = (
                OrgOwnershipTransferInvite.objects.filter(
                    metadata__organization_id=str(obj.organization.id),
                    recipient=obj.user,
                    status__in=OrgOwnershipTransferInvite.ACTIVE_STATUSES,
                )
                .select_related('sender__extra_details', 'recipient')
                .first()
            )
        else:
            transfer = pending_transfers_per_member.get(obj.user_id)

        if transfer:
            return OrganizationOwnershipTransferSerializer(
                transfer, context=self.context
            ).data

        return None

    def to_representation(self, instance):
        """
        Handle representation of invite objects.

        For users who have been invited to an organization but have not yet
        registered, we include the invite object and show user object data as null.
        """
        if isinstance(instance, OrganizationInvitation):
            invite_serializer = OrgMembershipInviteSerializer(
                instance, context=self.context
            )
            response = {field: None for field in self.Meta.fields}
            response.update(
                {
                    'invite': invite_serializer.data,
                }
            )
            return response
        else:
            representation = super().to_representation(instance)
            return representation

    def update(self, instance, validated_data):
        if role := validated_data.get('role', None):
            validated_data['is_admin'] = role == ORG_ADMIN_ROLE
            with transaction.atomic():
                try:
                    org_user = (
                        OrganizationUser.objects.select_for_update()
                        .select_related('organization', 'user')
                        .get(pk=instance.pk)
                    )
                except OrganizationUser.DoesNotExist:
                    raise NotFound()

                if org_user.organization.is_owner(org_user.user):
                    raise InvalidMembershipRequest(OWNER_ROLE_LOCKED_ERROR)

                if OrgOwnershipTransferInvite.objects.filter(
                    metadata__organization_id=str(org_user.organization_id),
                    recipient=org_user.user,
                    status__in=OrgOwnershipTransferInvite.ACTIVE_STATUSES,
                ).exists():
                    raise InvalidMembershipRequest(PENDING_TRANSFER_ROLE_LOCKED_ERROR)

                previous_role = ORG_ADMIN_ROLE if org_user.is_admin else ORG_MEMBER_ROLE
                updated_instance = super().update(org_user, validated_data)
                if role != previous_role:
                    OrganizationMembershipLog.log(
                        AuditAction.UPDATE_MEMBER_ROLE,
                        organization_id=org_user.organization_id,
                        performed_by=self.context['request'].user,
                        modified_user_username=org_user.user.username,
                        previous_role=previous_role,
                        new_role=role,
                    )

                updated_instance.has_mfa_enabled = getattr(
                    instance, 'has_mfa_enabled', False
                )
                updated_instance.has_sso_enabled = getattr(
                    instance, 'has_sso_enabled', False
                )
                return updated_instance

        return super().update(instance, validated_data)

    def validate_role(self, role):
        if role not in [ORG_ADMIN_ROLE, ORG_MEMBER_ROLE]:
            raise InvalidMembershipRequest(INVALID_ROLE_ERROR)

        if self.instance and self.instance.organization.is_owner(self.instance.user):
            raise InvalidMembershipRequest(OWNER_ROLE_LOCKED_ERROR)

        return role


class OrganizationSerializer(serializers.ModelSerializer):

    assets = serializers.SerializerMethodField()
    asset_usage = serializers.SerializerMethodField()
    has_pending_ownership_transfer = serializers.BooleanField(read_only=True)
    is_mmo = serializers.BooleanField(read_only=True)
    is_owner = serializers.SerializerMethodField()
    members = serializers.SerializerMethodField()
    request_user_role = serializers.SerializerMethodField()
    service_usage = serializers.SerializerMethodField()
    url = HyperlinkedIdentityFieldWithSchemaField(
        schema_field=UrlField, lookup_field='id', lookup_url_kwarg='uid_organization', view_name='organizations-detail'
    )
    website = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = Organization
        fields = [
            'id',
            'url',
            'name',
            'website',
            'organization_type',
            'created',
            'modified',
            'is_owner',
            'is_mmo',
            'has_pending_ownership_transfer',
            'request_user_role',
            'members',
            'assets',
            'service_usage',
            'asset_usage',
        ]
        read_only_fields = ['id']

    def create(self, validated_data):
        user = self.context['request'].user
        return create_organization(user, validated_data['name'])

    @extend_schema_field(AssetField)
    def get_assets(self, organization: Organization) -> str:
        return reverse(
            'organizations-assets',
            kwargs={'uid_organization': organization.id},
            request=self.context['request'],
        )

    @extend_schema_field(AssetUsageField)
    def get_asset_usage(self, organization: Organization) -> str:
        return reverse(
            'organizations-asset-usage',
            kwargs={'uid_organization': organization.id},
            request=self.context['request'],
        )

    @extend_schema_field(MembersField)
    def get_members(self, organization: Organization) -> str:
        return reverse(
            'organization-members-list',
            kwargs={'uid_organization': organization.id},
            request=self.context['request'],
        )

    @extend_schema_field(ServiceUsageField)
    def get_service_usage(self, organization: Organization) -> str:
        return reverse(
            'organizations-service-usage',
            kwargs={'uid_organization': organization.id},
            request=self.context['request'],
        )

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_is_owner(self, organization):

        # This method is deprecated.
        # Use `get_request_user_role` to retrieve the value instead.
        if request := self.context.get('request'):
            user = get_database_user(request.user)
            return organization.is_owner(user)

        return False

    @extend_schema_field(UserRoleField)
    def get_request_user_role(self, organization):

        if request := self.context.get('request'):
            user = get_database_user(request.user)
            return organization.get_user_role(user)

        return ORG_EXTERNAL_ROLE


class OrganizationResponseSerializer(OrganizationSerializer):
    name = serializers.CharField(max_length=200, read_only=True)
    website = serializers.CharField(max_length=255, read_only=True)
    organization_type = serializers.ChoiceField(
        choices=OrganizationType.choices, read_only=True
    )


class OrgMembershipInviteSerializer(serializers.ModelSerializer):
    created = serializers.DateTimeField(format='%Y-%m-%dT%H:%M:%SZ', read_only=True)
    modified = serializers.DateTimeField(format='%Y-%m-%dT%H:%M:%SZ', read_only=True)
    invitees = serializers.ListField(
        child=serializers.CharField(), write_only=True, required=True
    )
    invited_by = serializers.SerializerMethodField()
    organization_name = serializers.ReadOnlyField(source='organization.name')
    role = serializers.ChoiceField(
        choices=[ORG_ADMIN_ROLE, ORG_MEMBER_ROLE],
        default=ORG_MEMBER_ROLE,
        write_only=True,
    )
    url = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationInvitation
        fields = [
            'url',
            'invited_by',
            'invitees',
            'status',
            'role',
            'invitee_role',
            'organization_name',
            'created',
            'modified',
        ]

    def create(self, validated_data):
        """
        Create multiple invitations for the provided invitees.

        The `validated_data` is pre-processed by the `validate_invitees()`
        method, which separates invitees into two groups:
        - `users`: Registered and active users retrieved by email or username.
        - `emails`: External email addresses for non-registered invitees.

        Args:
            validated_data (dict): Data validated and pre-processed by the
            serializer.

        Returns:
            list: A list of created `OrganizationInvitation` instances.
        """
        invited_by = self.context['request'].user
        invitees = validated_data['invitees']
        role = validated_data['role']
        valid_users = invitees['users']
        valid_emails = invitees['emails']

        invites = []

        # Create invites for existing users
        for user in valid_users:
            with transaction.atomic():
                invite = OrganizationInvitation.objects.create(
                    invited_by=invited_by,
                    invitee=user,
                    invitee_role=role,
                    organization=invited_by.organization,
                )
                OrganizationMembershipLog.log(
                    AuditAction.INVITE_MEMBER,
                    organization_id=invite.organization_id,
                    performed_by=invited_by,
                    modified_user_username=user.username,
                    new_role=role,
                )
            invites.append(invite)
            invite.send_invite_email()

        # Create invites for external emails
        for email in valid_emails:
            with transaction.atomic():
                invite = OrganizationInvitation.objects.create(
                    invited_by=invited_by,
                    invitee_identifier=email,
                    invitee_role=role,
                    organization=invited_by.organization,
                )
                OrganizationMembershipLog.log(
                    AuditAction.INVITE_MEMBER,
                    organization_id=invite.organization_id,
                    performed_by=invited_by,
                    recipient_email=email,
                    new_role=role,
                )
            invites.append(invite)
            invite.send_invite_email()

        return invites

    @extend_schema_field(OpenApiTypes.URI)
    def get_invited_by(self, invite):
        return reverse(
            'user-kpi-detail',
            args=[invite.invited_by.username],
            request=self.context['request'],
        )

    @extend_schema_field(OpenApiTypes.URI)
    def get_url(self, obj):
        """
        Return the detail URL for the invite
        """
        return reverse(
            'organization-invites-detail',
            kwargs={
                'uid_organization': obj.invited_by.organization.id,
                'guid': obj.guid,
            },
            request=self.context.get('request'),
        )

    def to_representation(self, instance):
        """
        Handle representation of invite objects. Include `invitee` field
        in the response
        """
        representation = super().to_representation(instance)
        if instance.invitee:
            representation['invitee'] = instance.invitee.username
        elif instance.invitee_identifier:
            representation['invitee'] = instance.invitee_identifier
        else:
            representation['invitee'] = None
        return representation

    def validate_invitation_acceptance(self, instance):
        """
        Validate the acceptance of an invitation
        """
        request_user = self.context['request'].user

        # Validate email or username
        is_email_match = request_user.email == instance.invitee_identifier
        is_username_match = (
            instance.invitee and request_user.username == instance.invitee.username
        )
        if not (is_email_match or is_username_match):
            raise NotFound({'detail': INVITE_NOT_FOUND_ERROR})

        # Check if the invitee is already a member of the organization
        if instance.invitee.organization.is_mmo:
            if instance.invitee.organization.is_owner(request_user):
                raise PermissionDenied(
                    {
                        'detail': replace_placeholders(
                            INVITE_OWNER_ERROR,
                            organization_name=instance.invitee.organization.name,
                        )
                    }
                )
            else:
                raise PermissionDenied(
                    {
                        'detail': replace_placeholders(
                            INVITE_MEMBER_ERROR,
                            organization_name=instance.invitee.organization.name,
                        )
                    }
                )

    def validate_invitees(self, value):
        """
        Check if usernames exist in the database, and emails are valid.
        """
        valid_users, valid_emails = [], []
        organization = self.context['request'].user.organization
        for invitee in value:
            is_email = self._is_valid_email(invitee)

            # Check if the invitee is already invited and has not responded yet
            search_filter = (
                {'invitee_identifier': invitee}
                if is_email
                else {'invitee__username': invitee}
            )
            self._check_existing_invites(organization, search_filter, invitee)

            if is_email:
                # Allow multiple invitations for shared email or external users
                valid_emails.append(invitee)
            else:
                user = self._get_valid_user(invitee)
                self._check_existing_member(organization, user, invitee)
                valid_users.append(user)
        return {'users': valid_users, 'emails': valid_emails}

    def validate_role(self, value):
        if self.instance:
            request = self.context['request']
            user = get_database_user(request.user)
            organization = self.instance.invited_by.organization

            if not organization.is_admin(user):
                raise InvalidMembershipRequest(NOT_ENOUGH_PERMISSIONS_ERROR)

            if self.instance.status == InviteStatusChoices.ACCEPTED:
                raise InvalidMembershipRequest(INVITE_ROLE_LOCKED_ERROR)
        return value

    def validate_status(self, value):

        if value in OrganizationInviteStatusChoices.get_calculated_choices():
            raise InvalidMembershipRequest(
                replace_placeholders(INVITE_STATUS_RESERVED_ERROR, status=value)
            )

        if not self.instance:
            if (
                value in OrganizationInviteStatusChoices.get_admin_choices()
                or value in OrganizationInviteStatusChoices.get_member_choices()
            ):
                raise InvalidMembershipRequest(
                    replace_placeholders(INVITE_STATUS_UNSETTABLE_ERROR, status=value)
                )

        else:
            request = self.context['request']
            user = get_database_user(request.user)
            organization = self.instance.invited_by.organization

            if (
                value in OrganizationInviteStatusChoices.get_admin_choices()
                and not organization.is_admin(user)
            ):
                raise InvalidMembershipRequest(NOT_ENOUGH_PERMISSIONS_ERROR)

            # if value equals 'resent', all the validations have been already
            # performed to ensure, only an admin can call this.
            if value == OrganizationInviteStatusChoices.RESENT:
                if self.instance.status != OrganizationInviteStatusChoices.PENDING:
                    raise InvalidMembershipRequest(INVITE_CANNOT_BE_RESENT_ERROR)

                retry_after = self.instance.modified + timedelta(
                    seconds=settings.ORG_INVITATION_RESENT_RESET_AFTER
                )
                now = timezone.now()
                if retry_after > now:
                    remaining_delta = retry_after - now
                    remaining_seconds = int(remaining_delta.total_seconds())
                    # `Retry-After` stays in seconds (per RFC 9110), but the
                    # message is rounded up to minutes to stay readable.
                    raise RetryAfterAPIException(
                        replace_placeholders(
                            INVITE_RESENT_TOO_QUICKLY_ERROR,
                            minutes=str(math.ceil(remaining_seconds / 60)),
                        ),
                        retry_after=remaining_seconds,
                    )

        return value

    def update(self, instance, validated_data):

        transfer_data = False

        with transaction.atomic():
            if (
                validated_data.get('status')
                in OrganizationInviteStatusChoices.get_member_choices()
            ):
                self._lock_pending_invite(instance)

            if 'role' in validated_data:
                # Organization owner or admin can update the role of the invitee
                instance.invitee_role = validated_data['role']
                instance.save(update_fields=['invitee_role'])

            if 'status' in validated_data:
                status = validated_data.get('status')
                if status == OrganizationInviteStatusChoices.ACCEPTED:
                    self._handle_invitee_assignment(instance)
                    self.validate_invitation_acceptance(instance)
                    self._update_invitee_organization(instance)
                    transfer_data = True

                self._handle_status_update(instance, status)

        if transfer_data:
            # Transfer ownership of invitee's assets to the organization
            transaction.on_commit(
                lambda: transfer_member_data_ownership_to_org.delay(instance.invitee.id)
            )

        return instance

    def _check_existing_member(self, organization, user, invitee):
        """
        Raise an error if the user is already a member of the organization
        """
        if OrganizationUser.objects.filter(
            organization=organization, user=user
        ).exists():
            raise serializers.ValidationError(
                replace_placeholders(INVITEE_ALREADY_MEMBER_ERROR, invitee=invitee)
            )

    def _check_existing_invites(self, organization, search_filter, invitee):
        """
        Raise an error if an active invitation already exists
        """
        if OrganizationInvitation.objects.filter(
            **search_filter,
            organization=organization,
            status=OrganizationInviteStatusChoices.PENDING,
        ).exists():
            raise serializers.ValidationError(
                replace_placeholders(INVITE_ALREADY_EXISTS_ERROR, invitee=invitee)
            )

    def _get_valid_user(self, username):
        """
        Fetch a valid user by username, ensuring they exist and are active
        """
        user = User.objects.filter(username=username, is_active=True).first()
        if not user:
            raise serializers.ValidationError(
                replace_placeholders(USER_DOES_NOT_EXIST_ERROR, invitee=username)
            )
        return user

    def _handle_invitee_assignment(self, instance):
        """
        Assigns the invitee to the invite after the external user registers
        and accepts the invite
        """
        invitee_identifier = instance.invitee_identifier
        if invitee_identifier and not instance.invitee:
            try:
                instance.invitee = self.context['request'].user
                instance.save(update_fields=['invitee'])
            except User.DoesNotExist:
                raise NotFound({'detail': INVITE_NOT_FOUND_ERROR})

    def _handle_status_update(self, instance, status):
        if status == OrganizationInviteStatusChoices.RESENT:
            instance.status = OrganizationInviteStatusChoices.PENDING
        else:
            instance.status = OrganizationInviteStatusChoices[status.upper()]
        instance.save(update_fields=['status', 'modified'])
        self._send_status_email(instance, status)

    def _is_valid_email(self, invitee):
        """
        Check if invitee is a valid email
        """
        try:
            validate_email(invitee)
            return True
        except ValidationError:
            return False

    def _lock_pending_invite(self, instance):
        """
        Lock the invite until the end of the transaction, and raise an error if
        it can no longer be accepted or declined
        """
        # `instance` was loaded before the lock, so its status may be stale
        current_status = (
            OrganizationInvitation.objects.select_for_update()
            .filter(pk=instance.pk)
            .values_list('status', flat=True)
            .first()
        )
        if current_status == OrganizationInviteStatusChoices.ACCEPTED:
            raise PermissionDenied({'detail': INVITE_ALREADY_ACCEPTED_ERROR})
        if current_status != OrganizationInviteStatusChoices.PENDING:
            raise InvalidMembershipRequest(INVITE_NOT_PENDING_ERROR)

    def _send_status_email(self, instance, status):
        status_map = {
            OrganizationInviteStatusChoices.ACCEPTED: instance.send_acceptance_email,
            OrganizationInviteStatusChoices.DECLINED: instance.send_refusal_email,
            OrganizationInviteStatusChoices.RESENT: instance.send_invite_email,
        }

        email_func = status_map.get(status)
        if email_func:
            email_func()

    @void_cache_for_request(keys=('organization',))
    def _update_invitee_organization(self, instance):
        """
        Update the organization of the invitee after accepting the invitation
        """
        org_user = OrganizationUser.objects.get(user=instance.invitee)
        Organization.objects.filter(organization_users=org_user).delete()
        org_user.organization = instance.invited_by.organization
        org_user.is_admin = instance.invitee_role == ORG_ADMIN_ROLE
        org_user.save()
        OrganizationMembershipLog.log(
            AuditAction.ACCEPT_MEMBER_INVITE,
            organization_id=org_user.organization_id,
            performed_by=self.context['request'].user,
            modified_user_username=instance.invitee.username,
            recipient_email=instance.invitee_identifier or None,
            new_role=instance.invitee_role,
        )


class OrganizationOwnershipTransferSerializer(serializers.ModelSerializer):
    recipient = serializers.CharField(required=True)
    sender = serializers.CharField(source='sender.username', read_only=True)
    sender_name = serializers.SerializerMethodField()
    sender_email = serializers.EmailField(source='sender.email', read_only=True)
    organization_id = serializers.SerializerMethodField()
    organization_name = serializers.SerializerMethodField()
    created = serializers.DateTimeField(
        source='date_created', format='%Y-%m-%dT%H:%M:%SZ', read_only=True
    )
    modified = serializers.DateTimeField(
        source='date_modified', format='%Y-%m-%dT%H:%M:%SZ', read_only=True
    )
    billing_review_requested = serializers.BooleanField(required=False, default=False)

    class Meta:
        model = OrgOwnershipTransferInvite
        fields = [
            'uid',
            'organization_id',
            'organization_name',
            'sender',
            'sender_name',
            'sender_email',
            'recipient',
            'status',
            'billing_review_requested',
            'created',
            'modified',
        ]
        read_only_fields = [
            'uid',
            'status',
        ]

    @extend_schema_field(OpenApiTypes.STR)
    def get_sender_name(self, obj):
        try:
            return obj.sender.extra_details.data.get('name', '')
        except (AttributeError, ObjectDoesNotExist):
            return ''

    @extend_schema_field(OpenApiTypes.STR)
    def get_organization_id(self, obj):
        org = self._get_organization() or obj.organization
        return str(org.id) if org else ''

    @extend_schema_field(OpenApiTypes.STR)
    def get_organization_name(self, obj):
        org = self._get_organization() or obj.organization
        return str(org.name) if org else ''

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['recipient'] = instance.recipient.username
        return representation

    def _get_organization(self):
        if view := self.context.get('view'):
            return getattr(view, 'organization', None)
        return None

    def validate_recipient(self, value):
        organization = self._get_organization()

        eligible_admins = OrganizationUser.objects.filter(
            organization=organization,
            is_admin=True,
            user__is_active=True,
        ).select_related('user')
        if organization.owner_user_object:
            eligible_admins = eligible_admins.exclude(
                user=organization.owner_user_object
            )

        if '@' in str(value):
            matches = eligible_admins.filter(user__email__iexact=value)
            count = matches.count()
            if count > 1:
                raise serializers.ValidationError(
                    replace_placeholders(RECIPIENT_AMBIGUOUS_EMAIL_ERROR, email=value)
                )
        else:
            matches = eligible_admins.filter(user__username=value)
            count = matches.count()

        if count == 1:
            return matches.first().user

        raise serializers.ValidationError(RECIPIENT_MUST_BE_ADMIN_ERROR)

    def _has_active_transfer(self, sender, organization) -> bool:
        qs = OrgOwnershipTransferInvite.objects.filter(
            status__in=OrgOwnershipTransferInvite.ACTIVE_STATUSES
        )
        if organization:
            qs = qs.filter(
                Q(sender=sender) | Q(metadata__organization_id=str(organization.id))
            )
        else:
            qs = qs.filter(sender=sender)
        return qs.exists()

    def validate(self, attrs):
        request_user = get_database_user(self.context['request'].user)
        organization = self._get_organization()

        # Enforces the business rule that only one ownership transfer can
        # be active (pending, accepted, or in progress) per team
        if self._has_active_transfer(request_user, organization):
            raise serializers.ValidationError(
                {'detail': OWNERSHIP_TRANSFER_ALREADY_PENDING_ERROR}
            )

        attrs['sender'] = request_user
        return attrs

    def create(self, validated_data):
        organization = self._get_organization()
        recipient_user = validated_data['recipient']
        try:
            with transaction.atomic():
                if organization:
                    OrganizationOwner.objects.select_for_update().filter(
                        organization=organization
                    ).first()

                try:
                    org_user = (
                        OrganizationUser.objects.select_for_update()
                        .select_related('user')
                        .get(organization=organization, user=recipient_user)
                    )
                except OrganizationUser.DoesNotExist:
                    raise serializers.ValidationError(
                        {'recipient': [RECIPIENT_MUST_BE_ADMIN_ERROR]}
                    )

                if not org_user.is_admin or not org_user.user.is_active:
                    raise serializers.ValidationError(
                        {'recipient': [RECIPIENT_MUST_BE_ADMIN_ERROR]}
                    )

                if self._has_active_transfer(validated_data['sender'], organization):
                    raise serializers.ValidationError(
                        {'detail': [OWNERSHIP_TRANSFER_ALREADY_PENDING_ERROR]}
                    )

                transfer = OrgOwnershipTransferInvite.objects.create(
                    sender=validated_data['sender'],
                    recipient=recipient_user,
                    organization=organization,
                    billing_review_requested=validated_data.get(
                        'billing_review_requested', False
                    ),
                    status=InviteStatusChoices.PENDING,
                )
        except IntegrityError as err:
            if 'unique_pending_org_ownership_transfer' in str(err):
                raise serializers.ValidationError(
                    {'detail': [OWNERSHIP_TRANSFER_ALREADY_PENDING_ERROR]}
                ) from err
            raise

        transfer.send_invite_email()
        return transfer

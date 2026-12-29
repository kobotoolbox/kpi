from rest_framework import serializers

from kobo.apps.audit_log.audit_actions import AuditAction
from kpi.schema_extensions.v2.members.fields import NullableRoleChoiceField
from kpi.schema_extensions.v2.members.schema import ROLE_CHOICES_ENUM
from kpi.utils.schema_extensions.serializers import inline_serializer_class
from .fields import AuditLogMetadataField, ProjectHistoryMetadataField, UserField

AuditLogResponse = inline_serializer_class(
    name='AuditLogResponse',
    fields={
        'app_label': serializers.CharField(),
        'model_name': serializers.CharField(),
        'user': UserField(),
        'user_uid': serializers.CharField(),
        'username': serializers.CharField(),
        'action': serializers.CharField(),
        'metadata': AuditLogMetadataField(),
        'date_created': serializers.DateTimeField(),
        'log_type': serializers.CharField(),
    },
)


ExportHistoryResponse = inline_serializer_class(
    name='ExportHistoryResponse',
    fields={
        'status': serializers.CharField(),
    },
)


ProjectHistoryLogResponse = inline_serializer_class(
    name='ProjectHistoryLogResponse',
    fields={
        'user': UserField(),
        'user_uid': serializers.CharField(),
        'username': serializers.CharField(),
        'action': serializers.CharField(),
        'metadata': ProjectHistoryMetadataField(),
        'date_created': serializers.DateTimeField(),
    },
)


MEMBERSHIP_LOG_ACTION_CHOICES = [
    (action.value, action.label)
    for action in (
        AuditAction.INVITE_MEMBER,
        AuditAction.ACCEPT_MEMBER_INVITE,
        AuditAction.UPDATE_MEMBER_ROLE,
        AuditAction.REMOVE_MEMBER,
    )
]


OrganizationMembershipLogMetadata = inline_serializer_class(
    name='OrganizationMembershipLogMetadata',
    fields={
        'username': serializers.CharField(),
        'affected_username': serializers.CharField(allow_null=True),
        'affected_email': serializers.EmailField(allow_null=True),
        'previous_role': NullableRoleChoiceField(
            choices=ROLE_CHOICES_ENUM, allow_null=True
        ),
        'new_role': NullableRoleChoiceField(choices=ROLE_CHOICES_ENUM, allow_null=True),
    },
)


OrganizationMembershipLogResponse = inline_serializer_class(
    name='OrganizationMembershipLogResponse',
    fields={
        'user': UserField(allow_null=True),
        'user_uid': serializers.CharField(),
        'username': serializers.CharField(),
        'action': serializers.ChoiceField(choices=MEMBERSHIP_LOG_ACTION_CHOICES),
        'metadata': OrganizationMembershipLogMetadata(),
        'date_created': serializers.DateTimeField(),
    },
)

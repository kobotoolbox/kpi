from allauth.account import app_settings as allauth_account_settings
from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.utils.translation import gettext as t
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import SocialAppManagedDomain, get_normalized_domain
from .signup_fields import validate_email_domain


class EmailAddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailAddress
        fields = ('primary', 'email', 'verified')
        read_only_fields = ('verified', 'primary')

    def create(self, validated_data):
        # First delete any non-primary, unconfirmed emails
        request = self.context['request']
        request.user.emailaddress_set.exclude(
            email=validated_data['email']
        ).filter(primary=False, verified=False).delete()
        return EmailAddress.objects.add_email(
            request,
            request.user,
            validated_data['email'],
            confirm=True,
        )

    def validate(self, attrs):
        """
        Validates that only owners or admins of the organization can update
        their email and only if they don't have an SSO-provided email
        """
        request = self.context['request']
        user = request.user
        organization = user.organization
        # check if we have an SSO-provided email
        # assume if we have an email address and an SSO account then the email comes
        # from the SSO
        if user.socialaccount_set.exists() and user.emailaddress_set.exists():
            raise serializers.ValidationError(
                {'email': t('This action is not allowed.')}
            )
        if organization.is_admin(user):
            return attrs
        raise serializers.ValidationError(
            {'email': t('This action is not allowed.')}
        )

    def validate_email(self, email):
        """
        Apply the domain rules of signup to the new address, and keep users whose
        current domain is managed by SSO from leaving it
        """

        self._validate_managed_domains(email)
        return validate_email_domain(email, allow_managed_domains=True)

    def _validate_managed_domains(self, email):
        user = self.context['request'].user
        if getattr(user, 'extra_details', None) and user.extra_details.sso_exempt:
            return

        current_domain = get_normalized_domain(user.email)
        new_domain = get_normalized_domain(email)
        if new_domain == current_domain:
            return

        if SocialAppManagedDomain.is_managed(current_domain):
            raise serializers.ValidationError(
                t(
                    'Your organization manages your account through SSO, so you'
                    ' cannot change to an email address on another domain.'
                )
            )
        if SocialAppManagedDomain.is_managed(new_domain):
            raise serializers.ValidationError(
                t(
                    'This email domain is managed by an organization that requires'
                    ' SSO, so you cannot change to it.'
                )
            )


class EmailConfirmationRequestSerializer(serializers.Serializer):
    """
    Input for the unauthenticated "resend the confirmation email" endpoint

    Validates the format of the address and nothing else. Whether the address
    belongs to an account, and whether that account has already verified it, must
    not change the response in any way, so neither is checked here.
    """

    email = serializers.EmailField(max_length=allauth_account_settings.EMAIL_MAX_LENGTH)


# https://github.com/iMerica/dj-rest-auth/blob/6b394d9d6bb1f2979ea2d31e5a1199368d5616c1/dj_rest_auth/registration/serializers.py#L22
# https://gitlab.com/glitchtip/glitchtip-backend/-/blob/master/users/serializers.py#L40
class SocialAccountSerializer(serializers.ModelSerializer):
    """
    serialize allauth SocialAccounts for use with a REST API
    """

    email = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()

    class Meta:
        model = SocialAccount
        fields = (
            'provider',
            'uid',
            'last_login',
            'date_joined',
            'email',
            'username',
        )

    @extend_schema_field(OpenApiTypes.EMAIL)
    def get_email(self, obj):
        if obj.extra_data:
            if 'email' in obj.extra_data:
                return obj.extra_data.get('email')
            return obj.extra_data.get('userPrincipalName')  # MS oauth uses this

    @extend_schema_field(OpenApiTypes.STR)
    def get_username(self, obj):
        if obj.extra_data:
            return obj.extra_data.get('username')


class SocialAppDetailSerializer(serializers.Serializer):
    """
    Public, display-only representation of a `SocialApp`

    Fields are declared explicitly rather than through `ModelSerializer` so that
    credentials (`client_id`, `secret`, `key`) and provider internals
    (`settings`, which holds `server_url`) cannot leak by accident
    """

    provider_id = serializers.SerializerMethodField()
    name = serializers.CharField(read_only=True)

    @extend_schema_field(OpenApiTypes.STR)
    def get_provider_id(self, obj):
        # allauth treats `provider_id` as the identifier for subproviders (OIDC,
        # SAML) and falls back to `provider` for everything else
        return obj.provider_id or obj.provider

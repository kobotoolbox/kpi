from allauth.account.internal.stagekit import get_pending_stage
from allauth.account.stages import EmailVerificationStage
from allauth.socialaccount.helpers import complete_social_login
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.conf import settings
from django.shortcuts import resolve_url
from django.utils import timezone
from django.utils.translation import gettext_lazy as t
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import serializers, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import open_api_200_ok_response
from kpi.versioning import APIV2Versioning
from .constants import SCIM_PROVISIONING_TIMEOUT


class SocialAccountProvisioningResponseSerializer(serializers.Serializer):
    """
    Response schema for the social account provisioning polling endpoint.
    """

    ready = serializers.BooleanField(
        help_text=t('Whether the account provisioning has completed.')
    )
    expired = serializers.BooleanField(
        help_text=t('Whether the provisioning session has timed out.')
    )
    redirect_url = serializers.CharField(
        required=False,
        allow_null=True,
        help_text=t('Destination URL to redirect to once logged in.'),
    )
    verification_email = serializers.EmailField(
        required=False,
        allow_null=True,
        help_text=t(
            'Address the verification link was sent to, when the login is waiting'
            ' on email verification.'
        ),
    )


@extend_schema(tags=['Authentication'])
@extend_schema_view(
    post=extend_schema(
        request=None,
        description=read_md('kobo_scim', 'social_accounts/provisioning.md'),
        responses=open_api_200_ok_response(
            SocialAccountProvisioningResponseSerializer,
            require_auth=False,
            raise_access_forbidden=False,
            raise_not_found=False,
            validate_payload=False,
        ),
    ),
)
class SocialAccountProvisioningView(APIView):
    """
    Polling endpoint for first-time SSO users waiting for SCIM account provisioning.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)
    versioning_class = APIV2Versioning
    serializer_class = SocialAccountProvisioningResponseSerializer

    def post(self, request, *args, **kwargs):
        SessionAuthentication().enforce_csrf(request)

        data = request.session.get('scim_pending_sociallogin')
        start_time = request.session.get('scim_provisioning_start')

        # If no active provisioning session, return expired without error
        if not data or not start_time:
            return Response(
                {
                    'ready': False,
                    'expired': True,
                    'redirect_url': None,
                },
                status=status.HTTP_200_OK,
            )

        # Check timeout / expiration
        now = timezone.now().timestamp()
        if now - start_time > SCIM_PROVISIONING_TIMEOUT:
            request.session.pop('scim_pending_sociallogin', None)
            request.session.pop('scim_provisioning_start', None)
            return Response(
                {
                    'ready': False,
                    'expired': True,
                    'redirect_url': None,
                },
                status=status.HTTP_200_OK,
            )

        sociallogin = SocialLogin.deserialize(data)
        account_exists = SocialAccount.objects.filter(
            provider=sociallogin.account.provider,
            uid=sociallogin.account.uid,
        ).exists()

        if account_exists:
            # SCIM created the account! Clear provisioning state and complete login.
            request.session.pop('scim_pending_sociallogin', None)
            request.session.pop('scim_provisioning_start', None)
            login_response = complete_social_login(request, sociallogin)
            redirect_url = getattr(login_response, 'url', None)
            if not redirect_url and login_response.has_header('Location'):
                redirect_url = login_response['Location']
            if not redirect_url:
                redirect_url = sociallogin.get_redirect_url(request) or resolve_url(
                    settings.LOGIN_REDIRECT_URL
                )
            # Headless logins redirect to the frontend callback even when email
            # verification is pending, so ask allauth rather than reading the URL
            verification_email = None
            stage = get_pending_stage(request)
            if stage and stage.key == EmailVerificationStage.key:
                verification_email = sociallogin.user.email
            return Response(
                {
                    'ready': True,
                    'expired': False,
                    'redirect_url': redirect_url,
                    'verification_email': verification_email,
                },
                status=status.HTTP_200_OK,
            )

        # Still waiting
        return Response(
            {
                'ready': False,
                'expired': False,
                'redirect_url': None,
            },
            status=status.HTTP_200_OK,
        )

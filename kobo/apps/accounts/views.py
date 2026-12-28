from http import HTTPStatus
from typing import Any

from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from allauth.core.exceptions import ReauthenticationRequired
from allauth.headless.account import response as headless_account_response
from allauth.headless.account.views import (
    RequestPasswordResetView as BaseHeadlessRequestPasswordResetView,
)
from allauth.headless.account.views import (
    ResetPasswordView as BaseHeadlessResetPasswordView,
LoginView as BaseHeadlessLoginView,
ReauthenticateView as BaseHeadlessReauthenticateView,
)
from allauth.headless.internal.restkit.response import ErrorResponse
from allauth.headless.mfa.response import (
    RecoveryCodesNotFoundResponse,
    RecoveryCodesResponse,
)
from allauth.headless.mfa.views import (
    AuthenticateView as BaseHeadlessMfaAuthenticateView,
)
from allauth.headless.mfa.views import (
    ManageRecoveryCodesView as BaseHeadlessManageRecoveryCodesView,
)
from allauth.headless.mfa.views import ManageTOTPView as BaseHeadlessManageTOTPView
from allauth.headless.mfa.views import (
    ReauthenticateView as BaseHeadlessMfaReauthenticateView,
)
from allauth.mfa.adapter import get_adapter as get_mfa_adapter
from allauth.mfa.recovery_codes.internal.flows import view_recovery_codes
from allauth.socialaccount.adapter import get_adapter as get_socialaccount_adapter
from allauth.socialaccount.models import SocialAccount, SocialApp
from django.core.exceptions import MultipleObjectsReturned
from django.http import Http404, HttpRequest, HttpResponseBase
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
)
from rest_framework import generics, mixins, status, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from kpi.permissions import IsAuthenticated
from kpi.tests.utils.test_logger import becca_log
from kpi.utils.log import logging
from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import (
    ErrorDetailSerializer,
    open_api_200_ok_response,
    open_api_201_created_response,
    open_api_204_empty_response,
)
from kpi.versioning import APIV2Versioning
from .constants import EMAIL_CONFIRMATION_REQUESTED_DETAIL, ALLAUTH_RATE_LIMIT_ERROR_CODE
from .extend_schemas.api.v2.email.examples import (
    get_email_confirmation_request_examples,
    get_email_create_examples,
)
from .extend_schemas.api.v2.email.serializers import (
    EmailConfirmationRequestPayload,
    EmailConfirmationRequestResponse,
    EmailReauthenticationRequiredResponse,
    EmailRequestPayload,
)
from .inputs import (
    RequestPasswordResetInput,
    ResetPasswordInput,
    ResetPasswordKeyInput,
)
from .mfa.inputs import MfaAuthenticateInput, MfaReauthenticateInput
from .mfa.utils import has_hashed_migrated_codes
from .mixins import MultipleFieldLookupMixin
from .permissions import NotManagedSSOPermission
from .reauthentication import (
    did_recently_reauthenticate_with_mfa,
    is_session_authenticated,
    reauthentication_required,
    reauthentication_required_response,
    validate_stateless_reauthentication,
)
from .serializers import (
    EmailAddressSerializer,
    EmailConfirmationRequestSerializer,
    SocialAccountSerializer,
    SocialAppDetailSerializer,
)
from .throttling import EmailConfirmationRequestEmailThrottle


@extend_schema(tags=['User / team / organization / usage'])
@extend_schema_view(
    list=extend_schema(
        description=read_md('accounts', 'me/email/list.md'),
        responses=open_api_200_ok_response(
            EmailAddressSerializer,
            raise_not_found=False,
            raise_access_forbidden=False,
            validate_payload=False,
        ),
    ),
    create=extend_schema(
        description=read_md('accounts', 'me/email/create.md'),
        request={'application/json': EmailRequestPayload},
        examples=get_email_create_examples(),
        responses={
            **open_api_201_created_response(
                EmailAddressSerializer,
                raise_not_found=False,
                raise_access_forbidden=False,
            ),
            (status.HTTP_403_FORBIDDEN, 'application/json'): OpenApiResponse(
                response=EmailReauthenticationRequiredResponse,
                description=(
                    'The session is valid but the user has not re-authenticated'
                    ' recently enough. Walk the user through every flow listed'
                    ' in `flows`, then retry this request.'
                ),
                examples=[
                    OpenApiExample(
                        name='Re-authentication required',
                        value={
                            'detail': (
                                'Re-authentication is required for this action.'
                            ),
                            'code': 'reauthentication_required',
                            'flows': [
                                {'id': 'reauthenticate'},
                                {'id': 'mfa_reauthenticate', 'types': ['totp']},
                            ],
                        },
                        response_only=True,
                        media_type='application/json',
                    )
                ],
            ),
            (
                status.HTTP_429_TOO_MANY_REQUESTS,
                'application/json',
            ): OpenApiResponse(
                response=ErrorDetailSerializer,
                description=(
                    'Too many email change attempts. The endpoint is rate'
                    ' limited because it accepts `current_password`.'
                ),
                examples=[
                    OpenApiExample(
                        name='Throttled',
                        value={
                            'detail': (
                                'Request was throttled. Expected available in'
                                ' 3600 seconds.'
                            )
                        },
                        response_only=True,
                        media_type='application/json',
                    )
                ],
            ),
        },
    ),
)
class EmailAddressViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """
    Viewset for managing current user email address

    Available actions:
    - list           → GET       /me/
    - create         → CREATE    /me/

    Documentation:
    - docs/api/v2/me/email/list.md
    - docs/api/v2/me/email/create.md
    """

    queryset = EmailAddress.objects.all()
    serializer_class = EmailAddressSerializer
    permission_classes = (IsAuthenticated,)
    versioning_class = APIV2Versioning

    def get_queryset(self):
        return super().get_queryset().filter(user=self.request.user)

    def create(self, request, *args, **kwargs):
        # Validate the email before re-authenticating: verifying a 2FA code spends
        # it, so nothing that could still reject the request may run afterwards
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Changing the email address is a sensitive action: a stolen session or
        # token could otherwise be used to take the account over. Require
        # re-authentication, by whichever means the caller is able to provide
        if is_session_authenticated(request):
            if reauthentication_required(request):
                return reauthentication_required_response(request)
        else:
            validate_stateless_reauthentication(request)

        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(
            serializer.data, status=status.HTTP_201_CREATED, headers=headers
        )

    def delete(self, request, format=None):
        request.user.emailaddress_set.filter(
            primary=False, verified=False
        ).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=['User / team / organization / usage'])
@extend_schema_view(
    post=extend_schema(
        description=read_md('accounts', 'email_confirmations/create.md'),
        request={'application/json': EmailConfirmationRequestPayload},
        responses=open_api_200_ok_response(
            EmailConfirmationRequestResponse,
            require_auth=False,
            raise_access_forbidden=False,
            raise_not_found=False,
            raise_throttled=True,
            validations_errors={'email': ['Enter a valid email address.']},
        ),
        examples=get_email_confirmation_request_examples(),
    ),
)
class EmailConfirmationView(APIView):
    """
    Send another account confirmation email, on request

    Available actions:
    - create         → POST     /api/v2/email-confirmations/

    Documentation:
    - docs/api/v2/email_confirmations/create.md

    The response is identical whether the address is unverified, already verified,
    or unknown, so the endpoint cannot be used to discover who holds an account.
    Mail is only ever sent in the first of those cases.

    Which email that is depends on the account: one with nothing verified yet is
    being activated and gets the activation email, while one that already has a
    verified address is partway through an email change and gets the address
    verification email.
    """

    permission_classes = (AllowAny,)
    versioning_class = APIV2Versioning
    serializer_class = EmailConfirmationRequestSerializer
    throttle_classes = (EmailConfirmationRequestEmailThrottle,)

    def post(self, request, *args, **kwargs):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)

        for address in self._get_unverified_addresses(
            serializer.validated_data['email']
        ):
            self._send_confirmation(request, address)

        return Response(
            {'detail': EMAIL_CONFIRMATION_REQUESTED_DETAIL},
            status=status.HTTP_200_OK,
        )

    def _get_unverified_addresses(self, email):
        """
        Get every unverified row for this address whose owner is still active

        One address can belong to several accounts, and each owner is entitled to
        their own link.

        Matched on the lowercased address, the way allauth looks this table up,
        because `iexact` compiles to `UPPER(email) = UPPER(%s)`, which no index
        covers and which turns into a sequential scan over a row per user.
        """
        return EmailAddress.objects.filter(
            email=email.strip().lower(), verified=False, user__is_active=True
        ).select_related('user')

    def _send_confirmation(self, request, address):
        """
        Send one confirmation link

        `signup=False` because no signup is happening here. Which of the three
        emails that becomes is decided by `AccountAdapter`, from whether the
        account already has a verified address.

        Delivery failures are logged rather than raised: mail is only ever
        attempted for a registered address, so a 5xx would confirm the address is
        registered.
        """
        try:
            # Not allauth's `send_verification_email_to_address()`: that also
            # queues a Django message, which an anonymous caller receives as a
            # cookie reading "Confirmation email sent to <address>."
            address.send_confirmation(request, signup=False)
        except Exception:
            logging.exception(
                'Failed to send a requested confirmation email for EmailAddress %s',
                address.pk,
            )


@extend_schema(tags=['User / team / organization / usage'])
@extend_schema_view(
    destroy=extend_schema(
        description=read_md('accounts', 'me/social/delete.md'),
        responses=open_api_204_empty_response(
            raise_access_forbidden=True,
            validate_payload=False,
        ),
    ),
    list=extend_schema(
        description=read_md('accounts', 'me/social/list.md'),
        responses=open_api_200_ok_response(
            SocialAccountSerializer,
            raise_not_found=False,
            raise_access_forbidden=False,
            validate_payload=False,
        ),
    ),
    retrieve=extend_schema(
        description=read_md('accounts', 'me/social/retrieve.md'),
        responses=open_api_200_ok_response(
            SocialAccountSerializer,
            raise_access_forbidden=False,
            validate_payload=False,
        ),
    ),
)
class SocialAccountViewSet(
    MultipleFieldLookupMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Viewset for managing current user's socials

    Available actions:
    - destroy        → DELETE   /me/social-accounts/{provider}/{uid_social_account}/
    - list           → GET      /me/social-accounts/
    - retrieve       → GET      /me/social-accounts/{provider}/{uid_social_account}/

    Documentation:
    - docs/api/v2/me/social/destroy.md
    - docs/api/v2/me/social/list.md
    - docs/api/v2/me/social/retrieve.md
    """

    lookup_value_regex = r'(?P<provider>[^/.]+)/(?P<uid_social_account>[-\w]+)'
    lookup_fields = ['provider', 'uid']
    lookup_field_map = {'uid': 'uid_social_account'}
    queryset = SocialAccount.objects.all()
    serializer_class = SocialAccountSerializer
    permission_classes = (IsAuthenticated,)
    versioning_class = APIV2Versioning

    def get_permissions(self):
        if self.action == 'destroy':
            return (
                IsAuthenticated(),
                NotManagedSSOPermission(),
            )
        return super().get_permissions()

    def get_queryset(self):
        return super().get_queryset().filter(user=self.request.user)


@extend_schema(tags=['Configuration'])
@extend_schema_view(
    get=extend_schema(
        description=read_md('accounts', 'social_apps/retrieve.md'),
        responses=open_api_200_ok_response(
            SocialAppDetailSerializer,
            require_auth=False,
            raise_access_forbidden=False,
            validate_payload=False,
        ),
    ),
)
class SocialAppView(generics.RetrieveAPIView):
    """
    Public, display-only detail view for a configured Social Application (SSO
    provider)

    Available actions:
    - retrieve       → GET      /api/v2/social-apps/{provider_id}/

    Documentation:
    - docs/api/v2/social_apps/retrieve.md

    Organizations with a provider that is deliberately hidden from the login page
    (`SocialAppCustomData.is_public = False`) reach it through a direct link that
    only varies by `provider_id`. The SPA rebuilds that screen client-side, so it
    needs to turn a `provider_id` from the URL into a display name and to tell a
    real provider from a typo, so it can render the right 404.

    Hidden providers therefore resolve here, exactly as they already do at
    `/accounts/oidc/{provider_id}/login/`. That URL is "not advertised, but usable
    by anyone with the link", and a caller asking about a provider already knows
    the only thing that link requires. Listing stays filtered to public providers
    in `/environment`; there is deliberately no list route here.
    """

    serializer_class = SocialAppDetailSerializer
    permission_classes = (AllowAny,)
    versioning_class = APIV2Versioning
    lookup_url_kwarg = 'provider_id'

    def get_object(self):
        provider_id = self.kwargs[self.lookup_url_kwarg]
        # Resolve through allauth's adapter rather than querying `SocialApp`
        # directly, so this endpoint agrees with the two flows it sits between:
        # the legacy `/accounts/oidc/{provider_id}/login/` page, and allauth's
        # headless `auth/provider/redirect`, which the SPA posts to next. Both
        # look providers up this way, so a 200 here means the redirect will work
        try:
            social_app = get_socialaccount_adapter().get_app(self.request, provider_id)
        except SocialApp.DoesNotExist:
            raise Http404
        except MultipleObjectsReturned:
            # Several apps share this id, so it cannot be resolved to one
            # provider - the same misconfiguration would break the login flow
            # itself. Report it as unresolvable and leave a trace for operators
            logging.error(
                'Multiple social applications match provider id "%s"', provider_id
            )
            raise Http404

        # A no-op under `AllowAny`, but overriding `get_object()` is what skips
        # object-level checks. Kept so tightening `permission_classes` is enough
        self.check_object_permissions(self.request, social_app)
        return social_app


class HeadlessManageTOTPView(BaseHeadlessManageTOTPView):
    """
    Adds two rules to turning MFA off:

    - Refused when the MFA adapter forbids it (superusers while
      `SUPERUSER_AUTH_ENFORCEMENT` is on). allauth only checks
      `can_delete_authenticator()` in its templated form, not in headless mode
    - Needs a recent re-authentication with a 2FA code, but not the password.
      The request has no body: the code the frontend asks for only reaches the
      backend through `mfa:reauthenticate`, and allauth accepts any recent
      re-authentication, including one with the password alone. allauth's own
      check still runs afterwards
    """

    def delete(self, request, *args, **kwargs):
        authenticator = self._get_authenticator()
        adapter = get_mfa_adapter()
        if authenticator and not adapter.can_delete_authenticator(authenticator):
            return ErrorResponse(
                request,
                exception=adapter.validation_error('cannot_delete_authenticator'),
                status=HTTPStatus.FORBIDDEN,
            )
        if authenticator and not did_recently_reauthenticate_with_mfa(request):
            # Answered by allauth's 401 listing the flows to go through
            raise ReauthenticationRequired
        return super().delete(request, *args, **kwargs)


class HeadlessManageRecoveryCodesView(BaseHeadlessManageRecoveryCodesView):
    """
    Shows how many recovery codes migrated from the former 2FA system are left,
    but not the codes: only their hashes are stored, which allauth would show
    as if they were the codes
    """

    def get(self, request, *args, **kwargs):
        recovery_codes, can_view = view_recovery_codes(request)
        if not recovery_codes:
            return RecoveryCodesNotFoundResponse(request)
        return RecoveryCodesResponse(
            request,
            recovery_codes.instance,
            can_view=can_view and not has_hashed_migrated_codes(recovery_codes),
        )

class Convert400To429Mixin:
    def handle_invalid_input_override(self, input) -> ErrorResponse:
        errors = input.errors
        rate_limited_error_message = get_adapter().error_messages[ALLAUTH_RATE_LIMIT_ERROR_CODE]
        if errors.get('__all__',[None])[0] == rate_limited_error_message:
            return ErrorResponse(request=self.request, input=input, status=status.HTTP_429_TOO_MANY_REQUESTS)
        return super().handle_invalid_input(input)

class HeadlessLoginView(BaseHeadlessLoginView):
    def handle_invalid_input(self, input) -> ErrorResponse:
        errors = input.errors
        rate_limited_error_message = get_adapter().error_messages[ALLAUTH_RATE_LIMIT_ERROR_CODE]
        if errors.get('__all__',[None])[0] == rate_limited_error_message:
            return ErrorResponse(request=self.request, input=input, status=status.HTTP_429_TOO_MANY_REQUESTS)
        return super().handle_invalid_input(input)

class HeadlessReauthenticateView(BaseHeadlessReauthenticateView):
    def handle_invalid_input(self, input) -> ErrorResponse:
        errors = input.errors
        rate_limited_error_message = get_adapter().error_messages[ALLAUTH_RATE_LIMIT_ERROR_CODE]
        if errors.get('__all__',[None])[0] == rate_limited_error_message:
            return ErrorResponse(request=self.request, input=input, status=status.HTTP_429_TOO_MANY_REQUESTS)
        return super().handle_invalid_input(input)

class HeadlessMfaAuthenticateView(BaseHeadlessMfaAuthenticateView):
    """
    The 2FA step of the login, also accepting legacy recovery codes
    """

    input_class = MfaAuthenticateInput
    def handle_invalid_input(self, input) -> ErrorResponse:
        errors = input.errors
        rate_limited_error_message = get_adapter().error_messages[ALLAUTH_RATE_LIMIT_ERROR_CODE]
        if errors.get('code',[None])[0] == rate_limited_error_message:
            return ErrorResponse(request=self.request, input=input, status=status.HTTP_429_TOO_MANY_REQUESTS)
        return super().handle_invalid_input(input)

class HeadlessMfaReauthenticateView(BaseHeadlessMfaReauthenticateView):
    """
    Re-authentication with a 2FA code, also accepting legacy recovery codes
    """

    input_class = MfaReauthenticateInput
    def handle_invalid_input(self, input) -> ErrorResponse:
        errors = input.errors
        rate_limited_error_message = get_adapter().error_messages[ALLAUTH_RATE_LIMIT_ERROR_CODE]
        if errors.get('__all__', [None])[0] == rate_limited_error_message:
            return ErrorResponse(request=self.request, input=input, status=status.HTTP_429_TOO_MANY_REQUESTS)
        return super().handle_invalid_input(input)


class HeadlessRequestPasswordResetView(BaseHeadlessRequestPasswordResetView):
    input_class = RequestPasswordResetInput


class HeadlessResetPasswordView(BaseHeadlessResetPasswordView):
    input_class = ResetPasswordInput

    def get(self, request, *args, **kwargs):
        if self.process:
            return super().get(request, *args, **kwargs)
        # allauth's `get()` checks a reset link with its own input class
        key = request.headers.get('X-Password-Reset-Key', '')
        key_input = ResetPasswordKeyInput({'key': key})
        if not key_input.is_valid():
            return ErrorResponse(request, input=key_input)
        return headless_account_response.PasswordResetKeyResponse(
            request, key_input.user
        )

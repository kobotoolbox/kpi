import dataclasses

from allauth.account import app_settings as allauth_account_settings
from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.core.internal.httpkit import is_headless_request
from allauth.headless.adapter import DefaultHeadlessAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.helpers import render_authentication_error
from allauth.socialaccount.models import SocialAccount, SocialApp
from allauth.socialaccount.providers.base.constants import AuthProcess
from constance import config
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import MultipleObjectsReturned
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import resolve_url
from django.utils import timezone
from django.utils.translation import gettext_lazy as t

from kobo.apps.kobo_scim.models import IdentityProvider
from .models import SocialAppManagedDomain, get_normalized_domain
from .signup_fields import SIGNUP_EXTRA_FIELD_NAMES


class AccountAdapter(DefaultAccountAdapter):

    def is_open_for_signup(self, request):
        return config.REGISTRATION_OPEN

    def login(self, request, user):
        # Override django-allauth login method to use specified authentication backend
        user.backend = settings.AUTHENTICATION_BACKENDS[0]
        super().login(request, user)

    def save_user(self, request, user, form, commit=True):
        # Which extra fields a form carries depends on the flow: the API form has
        # only newsletter/ToS, the HTML and SSO ones add profile metadata, and
        # `USER_METADATA_FIELDS` may drop some per server. So take the full list
        # and keep whatever was actually submitted
        extra_fields = [
            field_name
            for field_name in SIGNUP_EXTRA_FIELD_NAMES
            if field_name in form.cleaned_data
        ]
        with transaction.atomic():
            user = super().save_user(request, user, form, commit)
            extra_data = {k: form.cleaned_data[k] for k in extra_fields}

            # If the form contains a Terms of Service checkbox (checked)
            if extra_data.pop('terms_of_service', None):
                # We 'pop' because we don't want to save 'terms_of_service':true
                # in extra_details.data. Instead, save a now() date string as
                # the last ToS acceptance time in private_data.
                # See also: TOSView.post() in apps/accounts/tos.py, which
                # lets the frontend accept ToS on behalf of existing users.
                user.extra_details.private_data['last_tos_accept_time'] = (
                    timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ')
                )

            user.extra_details.data.update(extra_data)
            if commit:
                user.extra_details.save()
        return user

    def set_password(self, user, password):
        with transaction.atomic():
            user.extra_details.password_date_changed = timezone.now()
            user.extra_details.validated_password = True
            user.extra_details.save(
                update_fields=['password_date_changed', 'validated_password']
            )
            user.set_password(password)
            user.save()

    def should_send_confirmation_mail(self, request, email_address, signup):
        """
        Don't resend a confirmation link when an unverified user logs in through
        the headless API

        allauth consults this only on its implicit send: a login, or a signup,
        with an unverified address. The SPA asks for another link explicitly
        through `/api/v2/email-confirmations/` instead. Signup still sends the
        first activation email, and the templated pages keep the old behaviour
        until they are retired.
        """
        if is_headless_request(request) and not signup:
            return False
        return super().should_send_confirmation_mail(request, email_address, signup)

    def send_confirmation_mail(self, request, emailconfirmation, signup):
        """
        Send one of three confirmation emails, rather than allauth's two

        allauth picks between "activate your account" and "verify your address"
        with the `signup` flag alone, which leaves a resent activation link
        arriving as an address verification. Splitting them needs a third
        template and a rule to reach it; see `get_confirmation_email_template()`.

        Overriding means rebuilding the context allauth would have built, since
        its own version hardcodes the template prefix.
        """
        address = emailconfirmation.email_address
        ctx = {
            'user': address.user,
            'expire_hours': self.get_confirmation_expire_hours(),
        }
        if allauth_account_settings.EMAIL_VERIFICATION_BY_CODE_ENABLED:
            ctx['code'] = emailconfirmation.key
        else:
            ctx['key'] = emailconfirmation.key
            ctx['activate_url'] = self.get_email_confirmation_url(
                request, emailconfirmation
            )

        template = self.get_confirmation_email_template(address, signup)
        self.send_mail(template, address.email, ctx)

    def get_confirmation_email_template(self, address, signup):
        """
        Which of the three confirmation emails this send is

        Decided by what the account looks like rather than by which endpoint
        asked: an account with nothing verified yet is being activated, one that
        already has a verified address is changing it. The resend endpoint
        (`/api/v2/email-confirmations/`) serves both kinds of user, so the
        trigger cannot tell them apart on its own.
        """
        prefix = 'account/email/email_confirmation'
        if signup:
            return f'{prefix}_signup'

        has_verified_address = EmailAddress.objects.filter(
            user_id=address.user_id, verified=True
        ).exists()
        return prefix if has_verified_address else f'{prefix}_resend'

    def get_confirmation_expire_hours(self):
        """In hours, so the default 1 day reads "24 hours" as designed"""
        return allauth_account_settings.EMAIL_CONFIRMATION_EXPIRE_DAYS * 24

    def get_email_confirmation_url(self, request, emailconfirmation):
        url = super().get_email_confirmation_url(request, emailconfirmation)
        next = request.POST.get('next')
        if next is not None:
            return f'{url}?next={next}'
        return url


class SocialAccountAdapter(DefaultSocialAccountAdapter):

    def is_scim_enabled(self, request, sociallogin):
        app = getattr(sociallogin.provider, 'app', None)
        if app is None:
            try:
                app = self.get_app(request, sociallogin.account.provider)
            except (SocialApp.DoesNotExist, MultipleObjectsReturned):
                return False
        return IdentityProvider.objects.filter(social_app=app, is_active=True).exists()

    def is_open_for_signup(self, request, sociallogin):
        if self.is_scim_enabled(request, sociallogin):
            return False
        email = sociallogin.user.email
        domain = email.split('@')[1].lower()
        app = getattr(sociallogin.provider, 'app', None)
        if app is None:
            # A provider configured without a `SocialApp` carries none of our
            # custom data, so only the site-wide setting can open the door
            return config.REGISTRATION_OPEN

        custom_data = getattr(app, 'custom_data', None)
        domain = get_normalized_domain(sociallogin.user.email)

        if custom_data is not None and custom_data.open_signup:
            # The provider is the allowlist: it only authenticates people it
            # recognises, so there is no domain left to check. A domain that
            # is managed by *another* provider must still be rejected though,
            # otherwise this flag would let one provider hijack an organisation
            # that mandated SSO through a different one.
            if not domain:
                return True
            managing = SocialAppManagedDomain.objects.filter(
                domain__iexact=domain, social_app__managed=True
            ).first()
            if managing is None or managing.social_app.social_app_id == app.pk:
                return True
            # Fall through to the managed-domain check below, which rejects.

        if not domain:
            # No address to match a managed domain against
            return config.REGISTRATION_OPEN

        managed_domain = SocialAppManagedDomain.objects.filter(
            social_app__social_app=app,
            social_app__managed=True,
            domain__iexact=domain,
        ).exists()
        return config.REGISTRATION_OPEN or managed_domain

    def pre_social_login(self, request, sociallogin):
        """
        Redirect first-time logins for SCIM-enabled IdPs to the provisioning wait
        screen, and allow only one linked SSO account per user during the connect flow.
        """
        # Handle SCIM provisioning race condition for first-time login
        if sociallogin.state.get('process') != AuthProcess.CONNECT:
            if not sociallogin.is_existing and self.is_scim_enabled(
                request, sociallogin
            ):
                if getattr(sociallogin, 'provider', None) is None:
                    sociallogin.provider = self.get_provider(
                        request, sociallogin.account.provider
                    )
                email = sociallogin.user.email
                if (
                    email
                    and get_user_model().objects.filter(email__iexact=email).exists()
                ):
                    sociallogin.lookup()
                    if sociallogin.is_existing:
                        return
                    raise ImmediateHttpResponse(
                        render_authentication_error(
                            request,
                            sociallogin.account.provider,
                            error='email_taken',
                            extra_context={
                                'state': sociallogin.state,
                                'error_message': (
                                    self.error_messages['email_taken']
                                    % sociallogin.provider.name
                                ),
                            },
                        )
                    )
                request.session['scim_pending_sociallogin'] = sociallogin.serialize()
                request.session['scim_provisioning_start'] = timezone.now().timestamp()
                raise ImmediateHttpResponse(
                    HttpResponseRedirect(resolve_url('socialaccount_provisioning'))
                )
            return

        # Only the connect flow links a new provider; login/signup are exempt.
        user = request.user
        if not user.is_authenticated:
            return

        incoming = sociallogin.account
        # Block only if a *different* account is already linked; reconnecting
        # the same one is fine.
        blocking_accounts = SocialAccount.objects.filter(user=user).exclude(
            provider=incoming.provider, uid=incoming.uid
        )
        if not blocking_accounts.exists():
            return

        # Reuse allauth's own error-rendering helper instead of a bespoke
        # response. Passing `state` through makes this forward-compatible:
        # once headless mode is enabled it'll redirect SPA callers with
        # `?error=...` instead of rendering HTML, with no change needed here
        raise ImmediateHttpResponse(
            render_authentication_error(
                request,
                incoming.provider,
                error='multiple_sso_not_allowed',
                extra_context={
                    'state': sociallogin.state,
                    'error_title': t('SSO account already linked'),
                    'error_message': t(
                        'You can only link one SSO account at a time. '
                        'Disconnect your existing SSO account before linking '
                        'a new one.'
                    ),
                    # Already validated against ALLOWED_HOSTS by allauth when
                    # it stashed the `next` parameter into the session state
                    'back_url': sociallogin.get_redirect_url(request)
                    or resolve_url(settings.LOGIN_REDIRECT_URL),
                },
            )
        )


class HeadlessAdapter(DefaultHeadlessAdapter):
    """
    Adds `has_validated_password` to the user payload returned by the allauth
    session endpoint, so the frontend can read it there instead of `/me`
    """

    # allauth asks for the dataclass on every serialization, so build it once
    # rather than on each authentication response
    _user_dataclass = None

    def get_user_dataclass(self):
        # Override `get_user_dataclass()` and `user_as_dataclass()` rather than
        # `serialize_user()`: allauth only reflects the extra field in the
        # published OpenAPI schema when it is declared on the dataclass
        if HeadlessAdapter._user_dataclass is None:
            HeadlessAdapter._user_dataclass = dataclasses.make_dataclass(
                'User',
                [
                    (
                        'has_validated_password',
                        bool,
                        dataclasses.field(
                            # A default is required: allauth's
                            # `user_as_dataclass()` instantiates this class
                            # without knowing about the field.
                            # `user_as_dataclass()` below fills in the real value
                            default=True,
                            metadata={
                                'description': (
                                    'Whether the account password is valid. '
                                    'An administrator can invalidate it, '
                                    'setting this to false and restricting '
                                    'the account.'
                                ),
                                'example': True,
                            },
                        ),
                    )
                ],
                bases=(super().get_user_dataclass(),),
            )

        return HeadlessAdapter._user_dataclass

    def user_as_dataclass(self, user):
        user_dataclass = super().user_as_dataclass(user)
        return dataclasses.replace(
            user_dataclass,
            has_validated_password=self._has_validated_password(user),
        )

    def _has_validated_password(self, user) -> bool:
        """
        `ExtraUserDetail.validated_password` is the source of truth; the KoboCAT
        copy on `UserProfile` is synced from it. It defaults to True and only an
        administrator sets it to False, so an account without `extra_details`
        was never invalidated
        """
        if not user.pk:
            return True

        try:
            extra_details = user.extra_details
        except get_user_model().extra_details.RelatedObjectDoesNotExist:
            return True

        return extra_details.validated_password

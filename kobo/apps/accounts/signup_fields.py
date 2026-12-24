import constance
from django import forms
from django.utils.safestring import mark_safe
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as t

from kobo.static_lists import USER_METADATA_DEFAULT_LABELS


def validate_email_domain(email, allow_managed_domains=False, allow_any_domain=False):
    """
    Apply KoboToolbox's email domain rules, raising ValidationError on rejection.

    `allow_any_domain` is for SSO providers with `open_signup`: it waives the
    global allowed-domain list, which would otherwise require listing every
    partner domain. The blacklist and SSO ownership rules still apply.
    """
    from .models import SocialAppManagedDomain

    domain = email.split('@')[1].lower()

    if not allow_managed_domains:
        managed = SocialAppManagedDomain.objects.filter(
            domain__iexact=domain, social_app__managed=True
        ).exists()
        if managed:
            raise forms.ValidationError(
                t(
                    'Your organization has restricted the use of passwords. '
                    'Please sign up using SSO instead.'
                )
            )

    blacklist_domains = constance.config.REGISTRATION_BLACKLIST_EMAIL_DOMAINS
    blacklist_domain_set = {
        d.strip().lower() for d in blacklist_domains.splitlines() if d.strip()
    }
    if domain.strip().lower() in blacklist_domain_set:
        raise forms.ValidationError(
            constance.config.REGISTRATION_BLACKLIST_ERROR_MESSAGE
        )

    if allow_any_domain:
        return email

    allowed_domains = constance.config.REGISTRATION_ALLOWED_EMAIL_DOMAINS.strip()
    allowed_domain_list = [d.lower() for d in allowed_domains.split('\n')]
    # An empty domain list means all domains are allowed
    if domain in allowed_domain_list or not allowed_domains:
        return email

    raise forms.ValidationError(
        constance.config.REGISTRATION_DOMAIN_NOT_ALLOWED_ERROR_MESSAGE
    )


def provider_manages_email_domain(sociallogin, email):
    """
    Is `email`'s domain managed by the SSO provider this signup comes from?

    Only the managing provider's own signup may hold an address on its domain:
    an account reachable through a second login route - another SSO provider, or
    a password - would defeat the reason the organisation mandated SSO, which is
    that disabling somebody there ends their KoboToolbox access

    A server offers whatever providers it was configured with: the Google and
    Microsoft buttons anybody may use, plus apps set up for individual clients.
    `managed` is for the latter, and it is what ties a domain to one provider.
    Say UNHCR's Azure app is `managed` and owns `unhcr.test`:

        bob@unhcr.test from UNHCR Azure -> True, the signup UNHCR asked for
        bob@unhcr.test from Google      -> False, UNHCR's own app is the only
                                           one that may hold its domain
        bob@gmail.com from Google       -> False, but nothing manages gmail.com,
                                           so the managed-domain check that
                                           calls this never fires anyway

    A domain belongs to at most one app (`SocialAppManagedDomain.domain` is
    unique), so there is never a second managing provider to consider.
    """
    from .models import SocialAppManagedDomain, get_normalized_domain

    # Mirrors the lookup in `SocialAccountAdapter.is_open_for_signup`, which
    # asks the same question for a different reason
    app = getattr(sociallogin.provider, 'app', None)
    if app is None:
        # A provider configured without a `SocialApp` cannot manage a domain
        return False

    return SocialAppManagedDomain.objects.filter(
        domain__iexact=get_normalized_domain(email),
        social_app__managed=True,
        social_app__social_app=app,
    ).exists()


def provider_allows_open_signup(sociallogin):
    """Whether the SSO provider opted into signup for any email domain."""
    app = getattr(getattr(sociallogin, 'provider', None), 'app', None)
    if app is None:
        return False
    custom_data = getattr(app, 'custom_data', None)
    return bool(custom_data and custom_data.open_signup)


class SignupExtraFieldsForm(forms.Form):
    """
    The signup fields that must be collected while the account is created

    allauth injects this as a base class of both headless signup forms, the
    password one and the SSO one, via `ACCOUNT_SIGNUP_FORM_CLASS`, and reads it
    when publishing the OpenAPI schema. The rest of the profile metadata is
    gathered after login through `PATCH /me/`.

    It sits in its own module because allauth resolves
    `ACCOUNT_SIGNUP_FORM_CLASS` while `allauth.account.forms` is still being
    imported, so it cannot live in `forms.py`, which imports from there
    """

    # NOTE: Fields that are not part of django's contrib.auth.User model
    #       are saved to ExtraUserDetail, via django-allauth internals
    # SEE:
    #     - AccountAdapter (save_user) in kobo/apps/accounts/adapter.py
    #     - https://docs.allauth.org/en/latest/account/advanced.html#creating-and-populating-user-instances  # noqa: E501
    newsletter_subscription = forms.BooleanField(
        label=USER_METADATA_DEFAULT_LABELS['newsletter_subscription'],
        required=False,
    )
    terms_of_service = forms.BooleanField(
        # Label is dynamic, and so is requiredness: servers without a
        # `terms_of_service` sitewide message drop the field entirely, so the
        # published schema must not advertise it as always required. The
        # constructor requires it on servers that do have one.
        required=False,
    )

    def signup(self, request, user):
        """
        allauth requires this method to exist. Nothing to do here: the fields are
        saved by `AccountAdapter.save_user`.
        """
        pass

    def __init__(self, *args, **kwargs):
        from hub.models.sitewide_message import SitewideMessage
        from hub.utils.i18n import I18nUtils

        super().__init__(*args, **kwargs)

        # Set dynamic label for terms of service checkbox
        if constance.config.TERMS_OF_SERVICE_URL:
            terms_of_service_link = (
                f'<a href="{constance.config.TERMS_OF_SERVICE_URL}"'
                f' target="_blank">{t("Terms of Service")}</a>'
            )
        else:
            terms_of_service_link = gettext('Terms of Service')
        if constance.config.PRIVACY_POLICY_URL:
            privacy_policy_link = (
                f'<a href="{constance.config.PRIVACY_POLICY_URL}"'
                f' target="_blank">{t("Privacy Policy")}</a>'
            )
        else:
            privacy_policy_link = gettext('Privacy Policy')
        self.fields['terms_of_service'].label = mark_safe(
            t('I agree with the ##terms_of_service## and ##privacy_policy##')
            .replace('##terms_of_service##', terms_of_service_link)
            .replace('##privacy_policy##', privacy_policy_link)
        )

        # Each server asks for the newsletter only if `USER_METADATA_FIELDS` lists it
        newsletter_config = next(
            (
                field
                for field in I18nUtils.get_metadata_fields('user')
                if field['name'] == 'newsletter_subscription'
            ),
            None,
        )
        if newsletter_config is None:
            self.fields.pop('newsletter_subscription')
        else:
            self.fields['newsletter_subscription'].required = newsletter_config.get(
                'required', False
            )
            self.fields['newsletter_subscription'].label = newsletter_config['label']

        if SitewideMessage.objects.filter(slug='terms_of_service').exists():
            self.fields['terms_of_service'].required = True
        else:
            self.fields.pop('terms_of_service')

    def clean(self):
        from allauth.account.adapter import get_adapter
        from django.contrib.auth import get_user_model

        cleaned_data = super().clean()

        email = self.cleaned_data.get('email')
        if email and '@' in email:
            try:
                self._validate_email(email)
            except forms.ValidationError as e:
                self.add_error('email', e)

        # allauth validates the password without a user, so attribute-similarity
        # rules never fire. Repeat the check with a stand-in user.
        password = self.cleaned_data.get('password')
        if password:
            dummy_user = get_user_model()()
            dummy_user.username = self.cleaned_data.get('username', '')
            dummy_user.email = email or ''
            try:
                get_adapter().clean_password(password, user=dummy_user)
            except forms.ValidationError as e:
                self.add_error('password', e)

        return cleaned_data

    def _validate_email(self, email):
        """
        Apply the email rules of whichever signup this form is serving

        allauth injects this class as a base of every signup form, so `clean()`
        also runs on `POST .../auth/provider/signup`, where the account comes
        from an SSO login rather than a password. Only that form carries the
        pending `SocialLogin`, which is how the two are told apart.
        """
        sociallogin = getattr(self, 'sociallogin', None)

        # The rule bans passwords, so it cannot apply to the provider that
        # manages the domain: that signup is what the organisation asked for.
        # Every other provider stays subject to it, SSO or not - a second way
        # in would defeat the point
        validate_email_domain(
            email,
            allow_managed_domains=(
                sociallogin is not None
                and provider_manages_email_domain(sociallogin, email)
            ),
            allow_any_domain=provider_allows_open_signup(sociallogin),
        )

        if not sociallogin:
            return

        # The address is only an initial value, so a caller can post anything:
        # without this, somebody could claim a colleague's address on the same
        # domain. An empty initial means the provider gave no address to match
        sso_email = self.initial.get('email')
        if sso_email and email.lower() != sso_email.lower():
            raise forms.ValidationError(t('Email must match SSO server email'))

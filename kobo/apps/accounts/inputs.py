from allauth.headless.account.inputs import (
    RequestPasswordResetInput as BaseRequestPasswordResetInput,
)
from allauth.headless.account.inputs import ResetPasswordInput as BaseResetPasswordInput
from allauth.headless.account.inputs import (
    ResetPasswordKeyInput as BaseResetPasswordKeyInput,
)
from django import forms

from .forms import SSO_MANAGED_PASSWORD_ERROR, ResetPasswordForm
from .utils import user_is_managed_by_sso


class SsoManagedResetKeyMixin:
    """
    Refuses a password reset key for an SSO-managed account
    """

    def clean_key(self):
        key = super().clean_key()
        if self.user and user_is_managed_by_sso(self.user):
            raise forms.ValidationError(SSO_MANAGED_PASSWORD_ERROR)
        return key


class RequestPasswordResetInput(ResetPasswordForm, BaseRequestPasswordResetInput):
    pass


class ResetPasswordInput(SsoManagedResetKeyMixin, BaseResetPasswordInput):
    pass


class ResetPasswordKeyInput(SsoManagedResetKeyMixin, BaseResetPasswordKeyInput):
    pass

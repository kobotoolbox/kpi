from allauth.account.forms import ResetPasswordForm as BaseResetPasswordForm
from django import forms
from django.utils.translation import gettext_lazy as t

from kobo.apps.accounts.utils import user_is_managed_by_sso
from .models import SocialAppManagedDomain, get_normalized_domain

SSO_MANAGED_PASSWORD_ERROR = t('Cannot set password for SSO-managed accounts')


class ResetPasswordForm(BaseResetPasswordForm):
    def clean_email(self):
        # super().clean_email should set self.users to the list of users with this email
        cleaned = super().clean_email()
        domain = get_normalized_domain(cleaned)
        if SocialAppManagedDomain.is_managed(domain):
            if getattr(self, 'users', None):
                # filtering self.users will ensure we do not send password-reset links
                # to sso-managed users
                self.users = [
                    user for user in self.users if not user_is_managed_by_sso(user)
                ]

                # if the only user was an sso-managed user, raise an error
                if self.users == []:
                    raise forms.ValidationError(SSO_MANAGED_PASSWORD_ERROR)
        return cleaned

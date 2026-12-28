from allauth.headless.mfa.inputs import AuthenticateInput, ReauthenticateInput
from allauth.headless.account.inputs import LoginInput as BaseLoginInput
from .forms import MfaAuthenticateMixin


class MfaAuthenticateInput(MfaAuthenticateMixin, AuthenticateInput):
    pass


class MfaReauthenticateInput(MfaAuthenticateMixin, ReauthenticateInput):
    pass

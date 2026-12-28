from allauth.headless.mfa.inputs import AuthenticateInput, ReauthenticateInput

from .forms import MfaAuthenticateMixin


class MfaAuthenticateInput(MfaAuthenticateMixin, AuthenticateInput):
    pass


class MfaReauthenticateInput(MfaAuthenticateMixin, ReauthenticateInput):
    pass

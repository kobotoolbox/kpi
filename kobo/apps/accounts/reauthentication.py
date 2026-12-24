import time

from allauth.account import app_settings
from allauth.account.authentication import get_authentication_records
from allauth.account.internal.flows.reauthentication import (
    get_reauthentication_flows,
)
from allauth.mfa.base.internal.flows import check_rate_limit
from allauth.mfa.utils import is_mfa_enabled
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext as t
from rest_framework import serializers, status
from rest_framework.authentication import (
    SessionAuthentication as DRFSessionAuthentication,
)
from rest_framework.exceptions import Throttled
from rest_framework.response import Response

from kobo.apps.accounts.throttling import (
    get_login_failed_retry_after,
    rate_limit_login_failed,
)

# Values recorded by allauth in the session under `account_authentication_methods`;
# see `allauth.account.internal.flows.login.record_authentication()`
PASSWORD_METHOD = 'password'
MFA_METHOD = 'mfa'

REAUTHENTICATION_REQUIRED_CODE = 'reauthentication_required'


def get_required_reauthentication_methods(user) -> set[str]:
    """
    Return the authentication methods `user` must have completed recently in
    order to perform a sensitive action

    An empty set means the user cannot re-authenticate at all (e.g. an
    SSO-only account with no usable password and no MFA).
    """
    required = set()
    if user.has_usable_password():
        required.add(PASSWORD_METHOD)
    if is_mfa_enabled(user):
        required.add(MFA_METHOD)
    return required


def did_recently_reauthenticate(request) -> bool:
    """
    Stricter variant of allauth's `did_recently_reauthenticate()`

    allauth only checks the timestamp of the most recent re-authentication
    record, whichever method it used, so a password-only step satisfies it even
    for an account with MFA active. We require re-authenticating "with password,
    and also with 2FA if it's enabled", so every method the user has available
    must have been completed within `ACCOUNT_REAUTHENTICATION_TIMEOUT`.

    Unlike allauth, a recent login also counts, not only an explicit
    re-authentication. Until the frontend could walk users through
    re-authentication, logging in again was the only way to change the email
    address from the UI.
    """
    user = request.user
    return user.is_authenticated and _did_recently_complete(
        request, get_required_reauthentication_methods(user)
    )


def did_recently_reauthenticate_with_mfa(request) -> bool:
    """
    Whether the user completed a 2FA code within `ACCOUNT_REAUTHENTICATION_TIMEOUT`

    For turning 2FA off, which needs the code but not the password. allauth would
    accept a re-authentication with the password alone. As in
    `did_recently_reauthenticate()`, a recent login counts
    """
    return request.user.is_authenticated and _did_recently_complete(
        request, {MFA_METHOD}
    )


def _did_recently_complete(request, methods: set[str]) -> bool:
    """
    Whether every method in `methods` was completed within
    `ACCOUNT_REAUTHENTICATION_TIMEOUT`, at login or re-authentication
    """
    if not methods:
        return True

    cutoff = time.time() - app_settings.REAUTHENTICATION_TIMEOUT
    fresh_methods = {
        record['method']
        for record in get_authentication_records(request, request.user)
        if record.get('at', 0) > cutoff
    }
    return methods.issubset(fresh_methods)


def is_session_authenticated(request) -> bool:
    """
    Whether the request was authenticated by a browser session, as opposed to
    a stateless credential (token, Basic, OAuth2)
    """
    return isinstance(request.successful_authenticator, DRFSessionAuthentication)


def reauthentication_required(request) -> bool:
    """
    Check whether the request must be refused until the user re-authenticates

    This check applies only to session-authenticated requests. Stateless
    credentials cannot satisfy the recent reauthentication requirement.
    """
    return is_session_authenticated(request) and not did_recently_reauthenticate(
        request
    )


def validate_stateless_reauthentication(request) -> None:
    """
    Re-authenticate a request carrying a stateless credential (token, Basic,
    OAuth2), which has no session for allauth to record a re-authentication in

    The proof travels in the request body instead: the current password, plus a
    2FA code when the account has MFA enabled. This mirrors what a browser
    session is asked for, and follows the convention already used to change a
    password.

    Raises `ValidationError` when the proof is missing or wrong; returns
    silently when the account has nothing to prove (an SSO-only account with no
    usable password and no MFA), matching the session path.
    """
    user = request.user
    errors = {}

    if user.has_usable_password():
        current_password = request.data.get('current_password')
        if not current_password:
            errors['current_password'] = t(
                'This field is required to change the email address when'
                ' authenticating without a browser session.'
            )
        else:
            with rate_limit_login_failed(request, user.username) as rollback_history:
                correct_password = user.check_password(current_password)
                if correct_password:
                    rollback_history()
                else:
                    errors['current_password'] = t('Incorrect current password.')

    if is_mfa_enabled(user):
        mfa_code = request.data.get('mfa_code')
        if not mfa_code:
            errors['mfa_code'] = t(
                'This field is required to change the email address when'
                ' authenticating without a browser session and MFA is enabled.'
            )
        elif not errors:
            # Only spend the 2FA code once the password has passed; a wrong
            # password must not cost the user a recovery code
            if not is_valid_mfa_code(user, mfa_code):
                errors['mfa_code'] = t('Invalid code.')

    if errors:
        raise serializers.ValidationError(errors)


def is_valid_mfa_code(user, code) -> bool:
    """
    Validate a TOTP or recovery code, including the recovery codes migrated
    from the former 2FA system, under allauth's limit on failed attempts
    """
    from kobo.apps.accounts.mfa.utils import user_has_active_mfa, validate_mfa_code

    if not user_has_active_mfa(user):
        return False

    try:
        clear_rate_limit = check_rate_limit(user)
    except DjangoValidationError:
        raise Throttled(wait=get_login_failed_retry_after())
    if not validate_mfa_code(user, code):
        return False
    clear_rate_limit()
    return True


def reauthentication_required_response(request) -> Response:
    """
    Tell the client which re-authentication steps it must walk the user
    through before retrying the request
    """
    return Response(
        {
            'detail': t('Re-authentication is required for this action.'),
            'code': REAUTHENTICATION_REQUIRED_CODE,
            'flows': get_reauthentication_flows(request.user),
        },
        status=status.HTTP_403_FORBIDDEN,
    )

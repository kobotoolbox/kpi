from http import HTTPStatus

import pyotp
from allauth.mfa.adapter import get_adapter
from allauth.mfa.models import Authenticator
from django.contrib.auth.hashers import make_password
from django.test import TestCase

from ...tests.utils import record_authentication
from ..utils import get_totp_authenticator

TOTP_URL = '/api/v2/allauth/browser/v1/account/authenticators/totp'


def get_mfa_code_for_user(user):
    """
    Return a valid TOTP code for a user whose MFA is already active
    """
    totp = get_totp_authenticator(user)
    secret = get_adapter().decrypt(totp.data['secret'])
    return pyotp.TOTP(secret).now()


def activate_mfa_for_user(client, user):
    """
    Turn MFA on for `user` as the security screen does, through allauth's
    headless endpoints, then log `client` out
    """
    client.force_login(user)
    record_authentication(client)
    secret = client.get(TOTP_URL).json()['meta']['secret']
    # Run the on-commit profile sync, which `TestCase` would otherwise skip
    with TestCase.captureOnCommitCallbacks(execute=True):
        response = client.post(
            TOTP_URL,
            data={'code': pyotp.TOTP(secret).now()},
            content_type='application/json',
        )
    assert response.status_code == HTTPStatus.OK, response.content
    client.logout()


def set_legacy_recovery_codes(user, codes: list[str]) -> Authenticator:
    """
    Replace `user`'s recovery codes with `codes`, stored as the migration from
    the former 2FA system (trench) did: its hashed codes, encrypted by allauth
    """
    Authenticator.objects.filter(
        user_id=user.pk, type=Authenticator.Type.RECOVERY_CODES
    ).delete()
    adapter = get_adapter()
    return Authenticator.objects.create(
        user=user,
        type=Authenticator.Type.RECOVERY_CODES,
        data={
            'migrated_codes': [adapter.encrypt(make_password(c)) for c in codes],
            'used_mask': 0,
        },
    )

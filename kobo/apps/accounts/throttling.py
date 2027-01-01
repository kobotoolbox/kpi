import hashlib
from contextlib import contextmanager

import constance
from allauth.account.adapter import get_adapter
from allauth.core import context
from allauth.core.internal import ratelimit
from allauth.core.internal.ratelimit import cache_lock, get_cache_key, get_rates
from django.core.cache import cache
from django.http import JsonResponse
from rest_framework import status
from rest_framework.exceptions import APIException, Throttled
from rest_framework.throttling import SimpleRateThrottle

from kobo.apps.kobo_auth.shortcuts import User


class EmailConfirmationRequestEmailThrottle(SimpleRateThrottle):
    """
    Per-address limit on the unauthenticated "resend confirmation email" endpoint

    The limit follows the recipient rather than the caller, so one inbox cannot be
    flooded by spreading requests across different source addresses.

    Counting uses an atomic Redis counter rather than DRF's default, which reads
    and rewrites a list in separate steps and so lets simultaneous requests each
    pass as though they were the first. The trade is a fixed window: a burst
    landing on a window boundary can briefly reach twice the limit.
    """

    scope = 'email_confirmation_request_email'

    # Retries for the expiring-window race in `_consume()`. Losing it twice
    # running would need two expiries inside the same handful of microseconds
    CONSUME_ATTEMPTS = 3

    def get_rate(self):
        # Stored as a plain number, so an admin cannot enter a rate string DRF
        # fails to parse. 0 disables the limit; without this it would parse as
        # "allow nothing" and break every account activation
        per_hour = constance.config.EMAIL_CONFIRMATION_REQUESTS_PER_HOUR
        return f'{per_hour}/hour' if per_hour else None

    def allow_request(self, request, view):
        """
        Count this request and report whether it is still within the limit
        """
        if self.rate is None:
            return True

        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return True

        return self._consume(self.key) <= self.num_requests

    def _consume(self, key):
        """
        Count one request against the current window and return the new total

        `add` succeeds only when no window is open, so exactly one request starts
        the count and every other one increments it. A window expiring between
        the two calls just means going round again: whoever opens the next window
        wins, and this request counts against it rather than overwriting it.
        """
        for _ in range(self.CONSUME_ATTEMPTS):
            if self.cache.add(key, 1, self.duration):
                return 1
            try:
                return self.cache.incr(key)
            except ValueError:
                # The window expired between `add` and `incr`
                continue

        return 1

    def wait(self):
        """
        Seconds until the window resets, for the `Retry-After` header
        """
        return self.duration

    def get_cache_key(self, request, view):
        try:
            data = request.data
        except APIException:
            # Unparseable body; the view will reject it, and no mail can be sent
            # for a request that never yields an address
            return None

        email = data.get('email') if hasattr(data, 'get') else None
        if not isinstance(email, str) or not email.strip():
            return None

        # Hash rather than store the address: throttle keys live in Redis and
        # surface in its logs and monitoring, and a raw address there would
        # disclose exactly which inboxes have been probed
        ident = hashlib.sha256(email.strip().lower().encode()).hexdigest()
        # The cache key format is inherited from `SimpleRateThrottle.cache_format`
        # and follows the pattern: 'throttle_<scope>_<ident>'
        return self.cache_format % {'scope': self.scope, 'ident': ident}


def clear_login_failed_rate(request, username):
    user = User.objects.get(username=username)
    password_cache_key = get_adapter()._get_login_attempts_cache_key(
        request, username=username
    )
    _clear(
        request,
        app='allauth.account',
        action='login_failed',
        key=password_cache_key,
        per='key',
        user=user,
    )


def create_429_response(exc):
    # imitate drf handling of throttled exception for non-drf endpoints
    headers = {}
    if getattr(exc, 'auth_header', None):
        headers['WWW-Authenticate'] = exc.auth_header
    if getattr(exc, 'wait', None):
        headers['Retry-After'] = '%d' % exc.wait

    if isinstance(exc.detail, (list, dict)):
        data = exc.detail
    else:
        data = {'detail': exc.detail}
    return JsonResponse(data, status=status.HTTP_429_TOO_MANY_REQUESTS, headers=headers)


def get_login_failed_retry_after():
    rates = get_rates(app='allauth.account', action='login_failed')
    if not rates:
        return None
    return max([rate.duration for rate in rates])


@contextmanager
def rate_limit_login_failed(request, username):
    cache_key = get_adapter()._get_login_attempts_cache_key(request, username=username)
    login_failed_history_manager = ratelimit.consume(
        request=request,
        app='allauth.account',
        action='login_failed',
        key=cache_key,
        limit_get=True,
    )
    if not login_failed_history_manager:
        raise Throttled(wait=get_login_failed_retry_after())
    yield login_failed_history_manager.rollback


# TODO: replace these with allauth's methods once we upgrade past 65.23.4
def _check_rate_limit(user, error_key: str | None = None):
    key = f'mfa-auth-user-{str(user.pk)}'
    request = context.request
    usage = ratelimit.consume(
        request, app='allauth.account', action='login_failed', key=key
    )
    if not usage:
        raise get_adapter().validation_error(error_key or 'too_many_login_attempts')

    def clear_usage() -> None:
        # Undo this successful attempt, preserving earlier failures for the IP.
        usage.rollback()
        _clear(
            request, app='allauth.account', action='login_failed', per='key', key=key
        )

    return clear_usage


def _clear(
    request,
    *,
    app: str,
    action: str,
    config: dict[str, str] | None = None,
    per: str | None = None,
    key=None,
    user=None,
) -> None:
    rates = get_rates(app=app, action=action, config=config)
    for rate in rates:
        if per is not None and rate.per != per:
            continue
        cache_key = get_cache_key(
            request, app=app, action=action, rate=rate, key=key, user=user
        )
        with cache_lock(cache_key) as locked:
            if locked:
                cache.delete(cache_key)

from __future__ import annotations

import hashlib
import smtplib
from functools import wraps
from smtplib import (
    SMTPAuthenticationError,
    SMTPException,
    SMTPRecipientsRefused,
    SMTPResponseException,
)
from time import monotonic
from typing import Optional, Union

import requests
from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives, get_connection, send_mail
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.backends.smtp import EmailBackend as UpstreamEmailBackend
from django.template.loader import get_template
from django.utils.translation import activate
from django.utils.translation import gettext as t

from kpi.exceptions import (
    MailerConnectionSessionLimitError,
    MailerError,
    MailerProviderQuotaExhaustedError,
    MailerProviderRateThrottledError,
    SMTPOAuthTokenError,
)
from kpi.utils.log import logging


def with_smtp_connection(func):
    """
    Open a single connection for the whole duration of the decorated method

    The connection is exposed as `self.connection` and closed on the way out.
    Without it, every message goes through `send_mail()`, which opens and tears
    down a connection per email. That handshake caps the real throughput far
    below what the provider allows and makes large sends run into their task
    time limit.
    """

    @wraps(func)
    def wrapper(self, *args, **kwargs):
        # `get_connection()` instantiates `settings.EMAIL_BACKEND`, so it either
        # returns a backend or raises before the assignment. Every backend
        # inherits `open()` and `close()` from `BaseEmailBackend`, where they
        # are no-ops for the ones holding no socket.
        self.connection = get_connection()
        self.connection.open()
        try:
            return func(self, *args, **kwargs)
        finally:
            try:
                self.connection.close()
            except Exception as e:
                logging.warning(f'Error while closing the email connection: {e}')
            self.connection = None

    return wrapper


def get_smtp_oauth_access_token() -> str:
    """
    Return an access token to authenticate with the SMTP server over XOAUTH2

    The token comes from the OAuth 2.0 client credentials grant. It is cached,
    and thus shared across workers, until shortly before it expires, so that
    opening a connection does not cost a round trip to the identity provider.
    """

    cache_key = _get_smtp_oauth_cache_key()
    if access_token := cache.get(cache_key):
        return access_token

    try:
        response = requests.post(
            settings.EMAIL_OAUTH_TOKEN_URL,
            data={
                'grant_type': 'client_credentials',
                'client_id': settings.EMAIL_OAUTH_CLIENT_ID,
                'client_secret': settings.EMAIL_OAUTH_CLIENT_SECRET,
                'scope': settings.EMAIL_OAUTH_SCOPE,
            },
            timeout=settings.EMAIL_OAUTH_TOKEN_REQUEST_TIMEOUT,
        )
        # Also raises a `RequestException` if the body is not JSON
        payload = response.json()
    except requests.RequestException as e:
        raise SMTPOAuthTokenError(f'Token request failed: {e}') from e

    if not isinstance(payload, dict):
        payload = {}

    access_token = payload.get('access_token')
    if not isinstance(access_token, str) or not access_token:
        raise SMTPOAuthTokenError(
            payload.get('error_description')
            or payload.get('error')
            or f'Token request failed with HTTP {response.status_code}'
        )

    # `expires_in` is optional. Without a usable one, there is no telling how
    # long the token can be reused, so it is not cached at all
    try:
        expires_in = int(payload.get('expires_in', 0))
    except (TypeError, ValueError):
        expires_in = 0
    cache_timeout = expires_in - settings.EMAIL_OAUTH_TOKEN_EXPIRY_MARGIN
    if cache_timeout > 0:
        cache.set(cache_key, access_token, cache_timeout)

    return access_token


def _get_smtp_oauth_cache_key() -> str:
    """
    Return the cache key of the access token issued for the current settings

    The settings that determine which token gets issued are part of the key,
    so that a token cached before a reconfiguration is never handed out
    afterwards.
    """

    token_request = (
        settings.EMAIL_OAUTH_TOKEN_URL,
        settings.EMAIL_OAUTH_CLIENT_ID,
        settings.EMAIL_OAUTH_SCOPE,
    )
    digest = hashlib.sha256(repr(token_request).encode()).hexdigest()
    return f'smtp_oauth_access_token:{digest}'


class SMTPAuthMixin:
    """
    Authenticate `smtplib` connections over XOAUTH2 when configured, and raise
    the alarm whenever authentication fails

    Django's SMTP backend calls `login()` with `EMAIL_HOST_USER` and
    `EMAIL_HOST_PASSWORD`. When `EMAIL_OAUTH_TOKEN_URL` is set, the password is
    ignored and an access token is sent instead.
    """

    def login(self, user, password, *, initial_response_ok=True):
        try:
            if settings.EMAIL_OAUTH_TOKEN_URL:
                return self._login_xoauth2(user, initial_response_ok)
            return super().login(
                user, password, initial_response_ok=initial_response_ok
            )
        except SMTPException as e:
            # Logged here rather than left to callers, because Django swallows
            # the error when `fail_silently` is set. Without authentication, no
            # email goes out at all, which breaks e.g. account registration
            logging.critical(f'SMTP authentication failed for {user}: {e}')
            raise

    def _login_xoauth2(self, user, initial_response_ok):
        access_token = get_smtp_oauth_access_token()
        # https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth#sasl-xoauth2  # noqa: E501
        auth_string = f'user={user}\x01auth=Bearer {access_token}\x01\x01'

        def respond(challenge=None):
            # Credentials go out first, either as the initial response or in
            # reply to the server's empty challenge. A rejected token gets a
            # second challenge carrying the error details, which the server
            # expects to be acknowledged with an empty response before it
            # reports the failure
            return '' if challenge else auth_string

        self.ehlo_or_helo_if_needed()
        try:
            return self.auth(
                'XOAUTH2', respond, initial_response_ok=initial_response_ok
            )
        except SMTPAuthenticationError:
            # Do not keep handing out a token the server refuses, e.g. one
            # issued before the client was granted permission to send.
            cache.delete(_get_smtp_oauth_cache_key())
            raise


class AuthenticatedSMTP(SMTPAuthMixin, smtplib.SMTP):
    pass


class AuthenticatedSMTPSSL(SMTPAuthMixin, smtplib.SMTP_SSL):
    pass


class EmailBackend(UpstreamEmailBackend):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if settings.EMAIL_OAUTH_TOKEN_URL:
            # Django only calls `login()` when it has a password. Under OAuth,
            # the client secret plays that part, so that `SMTPAuthMixin` still
            # gets to authenticate the connection
            self.password = settings.EMAIL_OAUTH_CLIENT_SECRET
            if not (self.username and self.password):
                logging.critical(
                    'SMTP authentication failed: EMAIL_HOST_USER and '
                    'EMAIL_OAUTH_CLIENT_SECRET are required when '
                    'EMAIL_OAUTH_TOKEN_URL is set'
                )

    @property
    def connection_class(self):
        # Hooks into authentication without reimplementing Django's `open()`
        return AuthenticatedSMTPSSL if self.use_ssl else AuthenticatedSMTP

    def _send(self, email_message):

        # Always inject the SES config set header
        config_set = settings.AWS_SES_CONFIGURATION_SET

        if config_set:
            email_message.extra_headers = email_message.extra_headers or {}
            email_message.extra_headers.setdefault(
                'X-SES-CONFIGURATION-SET',
                config_set,
            )

        return super()._send(email_message)


class EmailMessage:

    def __init__(
        self,
        to: Union[str, list],
        subject: str,
        plain_text_content_or_template: str,
        template_variables: dict | None = None,
        html_content_or_template: str | None = None,
        language: str | None = None,
        from_: str | None = None,
    ):
        default_language = settings.LANGUAGE_CODE

        self.to = to
        if isinstance(to, str):
            self.to = [to]

        self.from_ = settings.DEFAULT_FROM_EMAIL if not from_ else from_

        if language:
            # Localize templates
            activate(language)

        self.subject = t(subject)

        if template_variables is None:
            self.text_message = plain_text_content_or_template
        else:
            self.text_message = get_template(
                plain_text_content_or_template
            ).render(template_variables)

        self.html_message = None

        if html_content_or_template:
            self.html_message = (
                html_content_or_template
                if not template_variables
                else get_template(html_content_or_template).render(
                    template_variables
                )
            )

        if language:
            activate(default_language)

    def to_multi_alternative(self):
        message = EmailMultiAlternatives(
            self.subject, self.text_message, self.from_, self.to
        )
        if self.html_message:
            message.attach_alternative(self.html_message, 'text/html')
        return message


class Mailer:

    SMTP_ALIVE_STATUS_CODE = 250

    # (status code or None, substring to match in the response text,
    # exception to raise). Checked in order, first match wins. `None` for
    # the code means "match on text alone" - used where a provider's docs
    # don't pin down a single reliable leading SMTP code. The code alone is
    # never enough on its own either: SES returns the same 454 for both a
    # transient rate limit and an exhausted daily quota, distinguished only
    # by wording.
    #
    # Sources:
    # - SES: https://docs.aws.amazon.com/ses/latest/dg/manage-sending-quotas-errors.html
    # - SendGrid: https://twilio.com/docs/sendgrid/for-developers/sending-email/smtp-errors-and-troubleshooting  # noqa: E501
    # - Office365/Exchange: https://learn.microsoft.com/en-us/troubleshoot/exchange/email-delivery/ndr/non-delivery-reports-in-exchange-online.  # noqa: E501
    #   Enhanced codes there are listed without a paired basic SMTP code; 550
    #   is Microsoft's documented convention for a 5.x.x enhanced code
    #   returned live at submission time.
    #
    # An unmatched response keeps today's plain failure behavior
    # (`MailerError`), no pause.
    THROTTLE_SIGNATURES = (
        # AWS
        (454, 'Daily message quota', MailerProviderQuotaExhaustedError),
        (454, 'Maximum sending rate', MailerProviderRateThrottledError),
        # SendGrid
        (451, 'Maximum credits exceeded', MailerProviderQuotaExhaustedError),
        (450, 'too frequent connects', MailerProviderRateThrottledError),
        (
            452,
            'Too many recipients received this hour',
            MailerProviderRateThrottledError,
        ),
        (421, 'temporarily deferred', MailerProviderRateThrottledError),
        (
            421,
            'Maximum message count per session reached',
            MailerConnectionSessionLimitError,
        ),
        # Office365
        (None, 'Submission quota exceeded', MailerProviderQuotaExhaustedError),
        (None, 'reached your daily limit', MailerProviderQuotaExhaustedError),
        (None, 'per hour message receive limit', MailerProviderRateThrottledError),
    )

    @classmethod
    def send(
        cls,
        email_messages: Union[EmailMessage, list[EmailMessage]],
        connection: Optional[BaseEmailBackend] = None,
        idle_timeout: Optional[float] = None,
    ) -> None:
        """
        Send one or several messages, optionally reusing an existing connection.

        Raises a `MailerError` (or a more specific subclass, e.g.
        `MailerProviderRateThrottledError`) on failure instead of returning a bool,
        so callers can react to *why* a send failed rather than treating
        every failure the same way. Returns normally on success.

        When `connection` is omitted, a new one is opened and closed for every
        call, which costs a full SMTP handshake per message. Callers sending in
        bulk should open a connection once and pass it in: Django only closes
        the connection it opened itself, so an already-open one stays up across
        calls and each message still reports its own success.

        `idle_timeout`, only meaningful alongside a reused `connection`,
        proactively checks and repairs a connection that has sat idle longer
        than the given number of seconds before attempting the send, rather
        than discovering it is dead after the fact.
        """

        if connection is not None and idle_timeout is not None:
            cls._reopen_if_idle(connection, idle_timeout)

        if isinstance(email_messages, EmailMessage):
            cls._send_single(email_messages, connection)
        else:
            cls._send_batch(email_messages, connection)

        if connection is not None:
            connection._mailer_last_used = monotonic()

    @classmethod
    def _classify_smtp_exception(
        cls, exc: Union[SMTPException, OSError]
    ) -> MailerError:
        """
        Turn a raw `smtplib`/socket exception into a typed `MailerError`

        Only exceptions that carry an SMTP status code can be matched against
        `THROTTLE_SIGNATURES`. Everything else (e.g. a dropped connection)
        becomes a plain `MailerError`.
        """

        if isinstance(exc, SMTPRecipientsRefused):
            # One (code, message) pair per recipient. Every caller here sends to
            # a single recipient, so the first refusal is the only one that matters.
            code, msg = next(iter(exc.recipients.values()))
        elif isinstance(exc, SMTPResponseException):
            code, msg = exc.smtp_code, exc.smtp_error
        else:
            return MailerError(str(exc))

        text = cls._decode_smtp_text(msg)
        text_lower = text.lower()
        for signature_code, substring, exception_class in cls.THROTTLE_SIGNATURES:
            if (
                signature_code is None or code == signature_code
            ) and substring.lower() in text_lower:
                return exception_class(f'{code} {text}')

        return MailerError(f'{code} {text}')

    @staticmethod
    def _decode_smtp_text(value: Union[bytes, str]) -> str:
        if isinstance(value, bytes):
            return value.decode('utf-8', errors='replace')
        return str(value)

    @staticmethod
    def _dispatch_single(
        email_message: EmailMessage, connection: Optional[BaseEmailBackend]
    ):
        send_mail(
            email_message.subject,
            email_message.text_message,
            email_message.from_,
            email_message.to,
            html_message=email_message.html_message,
            fail_silently=False,
            connection=connection,
        )

    @classmethod
    def _is_connection_alive(cls, connection: BaseEmailBackend) -> bool:
        """
        Tell whether the connection can still carry another message

        `Mailer.send()` raises on every SMTP error, so callers wrapping it
        with a reused connection need this to tell a dropped socket apart
        from a message the server merely refused. Only the former is worth
        reconnecting for: a refused recipient leaves the connection perfectly
        usable, and tearing it down would cost a full handshake on every
        failure.
        """

        if not hasattr(connection, 'connection'):
            # Not an SMTP backend. The file and console backends used outside
            # production hold no socket that could have dropped.
            return True

        if connection.connection is None:
            return False

        try:
            code, _ = connection.connection.noop()
        except (OSError, SMTPException):
            return False

        return code == cls.SMTP_ALIVE_STATUS_CODE

    @classmethod
    def _reopen_if_idle(cls, connection: BaseEmailBackend, idle_timeout: float):
        last_used = getattr(connection, '_mailer_last_used', None)
        if last_used is None or monotonic() - last_used <= idle_timeout:
            return
        if not cls._is_connection_alive(connection):
            logging.warning(
                'SMTP connection idle past timeout, reconnecting proactively'
            )
            cls._reset_connection(connection)

    @staticmethod
    def _reset_connection(connection: BaseEmailBackend):
        """
        Close and reopen a connection in place

        Django leaves a connection it did not open itself untouched, so a
        socket dropped mid-run stays broken until it is explicitly replaced.
        Only the underlying socket is renewed, so callers holding this
        backend keep a valid reference.
        """

        try:
            connection.close()
        except Exception as e:
            # Django re-raises when quitting a socket that has already
            # dropped, which would mask the error that led us here in the
            # first place.
            logging.warning(f'Error while closing the email connection: {e}')

        connection.open()

    @classmethod
    def _send_batch(
        cls,
        email_messages: list[EmailMessage],
        connection: Optional[BaseEmailBackend],
    ):
        # Django `send_mass_mail()` does not support HTML
        messages = [em.to_multi_alternative() for em in email_messages]
        try:
            if connection is not None:
                connection.send_messages(messages)
            else:
                with get_connection() as new_connection:
                    new_connection.send_messages(messages)
        except (SMTPException, OSError) as e:
            # No retry here: Django's `send_messages()` gives no per-message
            # success/failure back, so retrying a partially-sent batch risks
            # re-sending messages that already went out.
            raise cls._classify_smtp_exception(e) from e

    @classmethod
    def _send_single(
        cls, email_message: EmailMessage, connection: Optional[BaseEmailBackend]
    ):
        try:
            cls._dispatch_single(email_message, connection)
        except (SMTPException, OSError) as e:
            if connection is not None and not cls._is_connection_alive(connection):
                # A dropped connection can happen right after the server
                # already accepted the message but before we read its
                # acknowledgement, so we can't tell a lost send apart from a
                # lost confirmation. Resending would risk a duplicate: just
                # reconnect for the records still to come and report this
                # one failed.
                logging.warning('SMTP connection lost, reconnecting')
                cls._reset_connection(connection)
            raise cls._classify_smtp_exception(e) from e

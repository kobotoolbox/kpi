import json
from base64 import b64encode
from smtplib import (
    SMTPAuthenticationError,
    SMTPException,
    SMTPRecipientsRefused,
    SMTPResponseException,
    SMTPServerDisconnected,
)
from time import monotonic
from unittest.mock import MagicMock, Mock, patch

import requests
from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.test import TestCase, override_settings

from kpi.exceptions import (
    MailerConnectionSessionLimitError,
    MailerError,
    MailerProviderQuotaExhaustedError,
    MailerProviderRateThrottledError,
    SMTPOAuthTokenError,
)
from kpi.utils.mailer import (
    AuthenticatedSMTP,
    AuthenticatedSMTPSSL,
    EmailBackend,
)
from kpi.utils.mailer import EmailMessage as MailerEmailMessage
from kpi.utils.mailer import (
    Mailer,
    _get_smtp_oauth_cache_key,
    get_smtp_oauth_access_token,
    with_smtp_connection,
)

OAUTH_SETTINGS = {
    'EMAIL_OAUTH_TOKEN_URL': 'https://login.example.com/tenant/oauth2/v2.0/token',
    'EMAIL_OAUTH_CLIENT_ID': 'client-id',
    'EMAIL_OAUTH_CLIENT_SECRET': 'secret',
    'EMAIL_OAUTH_SCOPE': 'https://outlook.office365.com/.default',
}


def token_response(payload: dict, status_code: int = 200) -> Mock:
    return Mock(status_code=status_code, json=Mock(return_value=payload))


def xoauth2_command(user: str, access_token: str) -> str:
    auth_string = f'user={user}\x01auth=Bearer {access_token}\x01\x01'
    return 'XOAUTH2 ' + b64encode(auth_string.encode()).decode()


def fake_send(email_message):
    """
    Fake _send that replaces SMTP sending and asserts the header.
    """

    if settings.AWS_SES_CONFIGURATION_SET:
        assert 'X-SES-CONFIGURATION-SET' in email_message.extra_headers
        assert (
            email_message.extra_headers['X-SES-CONFIGURATION-SET'] == 'foo-config-set'
        )
    else:
        assert 'X-SES-CONFIGURATION-SET' not in email_message.extra_headers

    return True


class TestEmailBackend(TestCase):

    @override_settings(
        EMAIL_BACKEND='kpi.utils.mailer.EmailBackend',
        AWS_SES_CONFIGURATION_SET='foo-config-set',
    )
    def test_aws_configuration_set_header_added(self):

        mocked_send = Mock(side_effect=fake_send)

        with (
            patch('kpi.utils.mailer.AuthenticatedSMTP', MagicMock()),
            patch(
                'django.core.mail.backends.smtp.EmailBackend.close', return_value=None
            ),
            patch('django.core.mail.backends.smtp.EmailBackend._send', new=mocked_send),
        ):
            msg = EmailMessage(
                'Test',
                'Hello',
                'from@example.com',
                ['to@example.com'],
            )

            assert msg.send() == 1

        mocked_send.assert_called_once()

    @override_settings(
        EMAIL_BACKEND='kpi.utils.mailer.EmailBackend',
        AWS_SES_CONFIGURATION_SET=None,
    )
    def test_no_headers_added_if_aws_configuration_set_is_not_set(self):

        mocked_send = Mock(side_effect=fake_send)

        with (
            patch('kpi.utils.mailer.AuthenticatedSMTP', MagicMock()),
            patch(
                'django.core.mail.backends.smtp.EmailBackend.close', return_value=None
            ),
            patch('django.core.mail.backends.smtp.EmailBackend._send', new=mocked_send),
        ):
            msg = EmailMessage(
                'Test',
                'Hello',
                'from@example.com',
                ['to@example.com'],
            )

            assert msg.send() == 1

    def test_connection_class_matches_the_transport_security(self):
        backend = EmailBackend(use_tls=False, use_ssl=False)
        assert backend.connection_class is AuthenticatedSMTP

        backend = EmailBackend(use_tls=False, use_ssl=True)
        assert backend.connection_class is AuthenticatedSMTPSSL

    @override_settings(**OAUTH_SETTINGS)
    def test_oauth_client_secret_replaces_the_password(self):
        # Without a password, Django would never attempt to log in
        assert EmailBackend(password='').password == 'secret'

    @override_settings(EMAIL_OAUTH_TOKEN_URL=None)
    def test_password_is_kept_without_oauth(self):
        assert EmailBackend(password='password').password == 'password'

    def test_incomplete_oauth_configuration_is_logged_as_critical(self):
        incomplete_configurations = {
            'missing mailbox': ({}, ''),
            'missing client secret': (
                {'EMAIL_OAUTH_CLIENT_SECRET': None},
                'sender@example.com',
            ),
        }

        for case, (overrides, username) in incomplete_configurations.items():
            with (
                self.subTest(case=case),
                override_settings(**{**OAUTH_SETTINGS, **overrides}),
                self.assertLogs('console_logger', level='CRITICAL') as logs,
            ):
                EmailBackend(username=username)

            assert 'SMTP authentication failed' in logs.output[0]

    @override_settings(**OAUTH_SETTINGS)
    def test_complete_oauth_configuration_logs_nothing(self):
        with self.assertNoLogs('console_logger', level='CRITICAL'):
            EmailBackend(username='sender@example.com')


@override_settings(**OAUTH_SETTINGS)
class TestSMTPOAuthAccessToken(TestCase):
    """
    Cover how access tokens are obtained from the identity provider and cached
    """

    def setUp(self):
        cache.delete(_get_smtp_oauth_cache_key())

    def test_token_is_requested_with_the_client_credentials_grant(self):
        response = token_response({'access_token': 'token', 'expires_in': 3600})

        with patch('requests.post', return_value=response) as mock_post:
            assert get_smtp_oauth_access_token() == 'token'

        assert mock_post.call_args.args == (OAUTH_SETTINGS['EMAIL_OAUTH_TOKEN_URL'],)
        assert mock_post.call_args.kwargs['data'] == {
            'grant_type': 'client_credentials',
            'client_id': 'client-id',
            'client_secret': 'secret',
            'scope': OAUTH_SETTINGS['EMAIL_OAUTH_SCOPE'],
        }

    def test_token_is_cached_until_shortly_before_it_expires(self):
        response = token_response({'access_token': 'token', 'expires_in': 3600})

        with patch('requests.post', return_value=response) as mock_post:
            get_smtp_oauth_access_token()
            assert get_smtp_oauth_access_token() == 'token'

        assert mock_post.call_count == 1
        ttl = cache.ttl(_get_smtp_oauth_cache_key())
        assert 0 < ttl <= 3600 - settings.EMAIL_OAUTH_TOKEN_EXPIRY_MARGIN

    def test_refusal_raises_the_identity_provider_description(self):
        response = token_response(
            {
                'error': 'invalid_client',
                'error_description': 'AADSTS7000222: client secret keys expired',
            },
            status_code=401,
        )

        with (
            patch('requests.post', return_value=response),
            self.assertRaisesRegex(SMTPOAuthTokenError, 'AADSTS7000222'),
        ):
            get_smtp_oauth_access_token()

        assert cache.get(_get_smtp_oauth_cache_key()) is None

    def test_refusal_without_description_raises_the_error_code(self):
        response = token_response({'error': 'invalid_client'}, status_code=401)

        with (
            patch('requests.post', return_value=response),
            self.assertRaisesRegex(SMTPOAuthTokenError, 'invalid_client'),
        ):
            get_smtp_oauth_access_token()

    def test_unexpected_response_is_reported_as_a_refusal(self):
        unexpected_payloads = [
            ['access_token'],
            'access_token',
            {'access_token': None},
            {'access_token': ''},
            {'access_token': 123},
        ]

        for payload in unexpected_payloads:
            with (
                self.subTest(payload=payload),
                patch('requests.post', return_value=token_response(payload)),
                self.assertRaisesRegex(SMTPOAuthTokenError, 'HTTP 200'),
            ):
                get_smtp_oauth_access_token()

    def test_token_with_unusable_expiry_is_not_cached(self):
        response = token_response({'access_token': 'token', 'expires_in': 'soon'})

        with patch('requests.post', return_value=response):
            assert get_smtp_oauth_access_token() == 'token'

        assert cache.get(_get_smtp_oauth_cache_key()) is None

    def test_refusal_without_description_raises_the_status_code(self):
        response = token_response({}, status_code=500)

        with (
            patch('requests.post', return_value=response),
            self.assertRaisesRegex(SMTPOAuthTokenError, 'HTTP 500'),
        ):
            get_smtp_oauth_access_token()

    def test_unreachable_identity_provider_raises(self):
        with (
            patch('requests.post', side_effect=requests.ConnectionError('down')),
            self.assertRaisesRegex(SMTPOAuthTokenError, 'down'),
        ):
            get_smtp_oauth_access_token()


@patch.object(AuthenticatedSMTP, 'ehlo_or_helo_if_needed', Mock())
class TestSMTPAuthMixin(TestCase):
    """
    Cover XOAUTH2 authentication and the alarm raised on every failure
    """

    def setUp(self):
        cache.delete(_get_smtp_oauth_cache_key())
        # An empty host leaves `smtplib` unconnected
        self.smtp = AuthenticatedSMTP()
        self.smtp.docmd = Mock()

    @override_settings(**OAUTH_SETTINGS)
    def test_xoauth2_authenticates_with_the_access_token(self):
        self.smtp.docmd.return_value = (235, b'2.7.0 Authentication successful')

        with patch(
            'kpi.utils.mailer.get_smtp_oauth_access_token', return_value='token'
        ) as mock_get_token:
            assert self.smtp.login('sender@example.com', 'unused')[0] == 235

        mock_get_token.assert_called_once_with()
        self.smtp.docmd.assert_called_once_with(
            'AUTH', xoauth2_command('sender@example.com', 'token')
        )

    @override_settings(**OAUTH_SETTINGS)
    def test_rejected_token_is_logged_as_critical_and_discarded(self):
        error_challenge = b64encode(json.dumps({'status': '401'}).encode())
        self.smtp.docmd.side_effect = [
            (334, error_challenge),
            (535, b'5.7.3 Authentication unsuccessful'),
        ]
        cache.set(_get_smtp_oauth_cache_key(), 'stale-token')

        with (
            self.assertLogs('console_logger', level='CRITICAL') as logs,
            self.assertRaises(SMTPAuthenticationError),
        ):
            self.smtp.login('sender@example.com', 'unused')

        # The error challenge is acknowledged with an empty response
        self.smtp.docmd.assert_called_with('')
        assert 'SMTP authentication failed for sender@example.com' in logs.output[0]
        assert cache.get(_get_smtp_oauth_cache_key()) is None

    @override_settings(**OAUTH_SETTINGS)
    def test_token_failure_is_logged_as_critical(self):
        with (
            patch(
                'kpi.utils.mailer.get_smtp_oauth_access_token',
                side_effect=SMTPOAuthTokenError('AADSTS7000222'),
            ),
            self.assertLogs('console_logger', level='CRITICAL') as logs,
            self.assertRaises(SMTPOAuthTokenError),
        ):
            self.smtp.login('sender@example.com', 'unused')

        assert 'AADSTS7000222' in logs.output[0]
        self.smtp.docmd.assert_not_called()

    @override_settings(EMAIL_OAUTH_TOKEN_URL=None)
    def test_basic_auth_is_used_without_oauth(self):
        with (
            patch('smtplib.SMTP.login', return_value=(235, b'OK')) as mock_login,
            patch('kpi.utils.mailer.get_smtp_oauth_access_token') as mock_get_token,
        ):
            self.smtp.login('sender@example.com', 'password')

        mock_login.assert_called_once_with(
            'sender@example.com', 'password', initial_response_ok=True
        )
        mock_get_token.assert_not_called()

    @override_settings(EMAIL_OAUTH_TOKEN_URL=None)
    def test_basic_auth_failure_is_logged_as_critical(self):
        with (
            patch(
                'smtplib.SMTP.login',
                side_effect=SMTPAuthenticationError(535, b'Bad credentials'),
            ),
            self.assertLogs('console_logger', level='CRITICAL'),
            self.assertRaises(SMTPAuthenticationError),
        ):
            self.smtp.login('sender@example.com', 'password')

    @override_settings(**OAUTH_SETTINGS, EMAIL_USE_TLS=False, EMAIL_USE_SSL=False)
    def test_failure_is_logged_even_when_the_backend_fails_silently(self):
        backend = EmailBackend(
            host='smtp.example.com',
            port=587,
            username='sender@example.com',
            fail_silently=True,
        )

        with (
            patch.object(AuthenticatedSMTP, 'connect', return_value=(220, b'')),
            patch(
                'kpi.utils.mailer.get_smtp_oauth_access_token',
                side_effect=SMTPOAuthTokenError('AADSTS7000222'),
            ),
            self.assertLogs('console_logger', level='CRITICAL'),
        ):
            # Django reports a silenced failure by returning `None`
            assert backend.open() is None


class TestConnectionHelpers(TestCase):
    """
    Cover the connection reuse helpers backing bulk sending.
    """

    def test_smtp_connection_is_opened_once_and_closed(self):
        connection = MagicMock()

        class Sender:
            @with_smtp_connection
            def run(self):
                # The connection is available for the whole call
                assert self.connection is connection
                return 'done'

        with patch('kpi.utils.mailer.get_connection', return_value=connection):
            assert Sender().run() == 'done'

        assert connection.open.call_count == 1
        assert connection.close.call_count == 1

    def test_smtp_connection_is_closed_when_the_method_raises(self):
        connection = MagicMock()

        class Sender:
            @with_smtp_connection
            def run(self):
                raise ValueError('boom')

        with patch('kpi.utils.mailer.get_connection', return_value=connection):
            with self.assertRaises(ValueError):
                Sender().run()

        assert connection.close.call_count == 1

    def test_closing_error_does_not_mask_the_original_one(self):
        connection = MagicMock()
        connection.close.side_effect = SMTPException('cannot quit')

        class Sender:
            @with_smtp_connection
            def run(self):
                raise ValueError('the real error')

        with patch('kpi.utils.mailer.get_connection', return_value=connection):
            with self.assertRaises(ValueError) as context:
                Sender().run()

        assert str(context.exception) == 'the real error'

    def test_connection_is_released_after_the_call(self):
        connection = MagicMock()

        class Sender:
            @with_smtp_connection
            def run(self):
                return None

        sender = Sender()
        with patch('kpi.utils.mailer.get_connection', return_value=connection):
            sender.run()

        # Leaving a closed connection behind would make later sends fail
        assert sender.connection is None

    def test_live_connection_is_alive(self):
        connection = MagicMock()
        connection.connection.noop.return_value = (250, b'OK')

        assert Mailer._is_connection_alive(connection) is True

    def test_dropped_connection_is_not_alive(self):
        connection = MagicMock()
        connection.connection.noop.side_effect = SMTPServerDisconnected()

        assert Mailer._is_connection_alive(connection) is False

    def test_unopened_connection_is_not_alive(self):
        connection = MagicMock()
        connection.connection = None

        assert Mailer._is_connection_alive(connection) is False

    def test_non_smtp_backend_is_always_alive(self):
        # File and console backends hold no socket that could have dropped
        connection = Mock(spec=[])

        assert Mailer._is_connection_alive(connection) is True

    def test_reset_connection_reopens_in_place(self):
        connection = MagicMock()

        Mailer._reset_connection(connection)

        assert connection.close.call_count == 1
        assert connection.open.call_count == 1

    def test_reset_connection_reopens_despite_a_closing_error(self):
        connection = MagicMock()
        connection.close.side_effect = SMTPServerDisconnected()

        Mailer._reset_connection(connection)

        assert connection.open.call_count == 1


class TestClassifySmtpException(TestCase):
    """
    Cover how raw `smtplib` exceptions are turned into typed `MailerError`s.
    """

    def test_ses_rate_throttle_signature_matches(self):
        exc = SMTPResponseException(
            454, b'Throttling failure: Maximum sending rate exceeded.'
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)
        assert not isinstance(error, MailerProviderQuotaExhaustedError)

    def test_ses_quota_throttle_signature_matches(self):
        exc = SMTPResponseException(
            454, b'Throttling failure: Daily message quota exceeded.'
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderQuotaExhaustedError)
        assert not isinstance(error, MailerProviderRateThrottledError)

    def test_signature_matches_regardless_of_response_text_casing(self):
        exc = SMTPResponseException(
            454, b'Throttling failure: DAILY MESSAGE QUOTA exceeded.'
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderQuotaExhaustedError)

    def test_sendgrid_too_frequent_connects_signature_matches(self):
        exc = SMTPResponseException(
            450, b'too frequent connects from 1.2.3.4, please try again later.'
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)

    def test_sendgrid_hourly_throttle_signature_matches(self):
        exc = SMTPResponseException(
            452, b'Too many recipients received this hour (throttled)'
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)

    def test_sendgrid_temporarily_deferred_signature_matches(self):
        exc = SMTPResponseException(421, b'Message from (1.2.3.4) temporarily deferred')

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)

    def test_ses_max_message_count_per_session_signature_matches(self):
        exc = SMTPResponseException(
            421,
            b'Connection closed by server. Maximum message count per '
            b'session reached.',
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerConnectionSessionLimitError)
        assert not isinstance(error, MailerProviderRateThrottledError)

    def test_sendgrid_credits_exceeded_signature_matches(self):
        exc = SMTPResponseException(
            451, b'Authentication failed: Maximum credits exceeded'
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderQuotaExhaustedError)

    def test_office365_submission_quota_exceeded_signature_matches(self):
        exc = SMTPResponseException(550, b'5.2.2 Submission quota exceeded')

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderQuotaExhaustedError)

    def test_office365_daily_recipient_limit_signature_matches(self):
        exc = SMTPResponseException(
            550,
            b"5.1.90 Your message can't be sent because you've reached your "
            b"daily limit for message recipients",  # noqa: Q000
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderQuotaExhaustedError)

    def test_office365_recipient_hourly_limit_from_sender_signature_matches(self):
        exc = SMTPResponseException(
            550,
            b"5.2.121 Recipient's per hour message receive limit from "
            b"specific sender exceeded",  # noqa: Q000
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)

    def test_office365_recipient_hourly_limit_signature_matches(self):
        exc = SMTPResponseException(
            550, b"5.2.122 Recipient's per hour message receive limit exceeded"
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)

    def test_office365_unrelated_access_denied_does_not_match(self):
        # Office365 has several unrelated 550 messages (e.g. a
        # compromised/blocked account); only the catalogued phrasings above
        # are throttling/quota signals.
        exc = SMTPResponseException(550, b'Access denied, bad outbound sender')

        error = Mailer._classify_smtp_exception(exc)

        assert type(error) is MailerError

    def test_unmatched_code_falls_back_to_plain_error(self):
        exc = SMTPResponseException(550, b'Mailbox unavailable')

        error = Mailer._classify_smtp_exception(exc)

        assert type(error) is MailerError

    def test_unmatched_text_on_a_catalogued_code_falls_back_to_plain_error(self):
        exc = SMTPResponseException(454, b'Some other transient failure')

        error = Mailer._classify_smtp_exception(exc)

        assert type(error) is MailerError

    def test_smtp_recipients_refused_uses_the_recipient_code(self):
        exc = SMTPRecipientsRefused(
            {'to@example.com': (454, b'Maximum sending rate exceeded.')}
        )

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)

    def test_connection_level_exception_returns_a_plain_error(self):
        exc = SMTPServerDisconnected('Connection unexpectedly closed')

        error = Mailer._classify_smtp_exception(exc)

        assert type(error) is MailerError

    def test_text_is_decoded_whether_bytes_or_str(self):
        exc = SMTPResponseException(454, 'Maximum sending rate exceeded.')

        error = Mailer._classify_smtp_exception(exc)

        assert isinstance(error, MailerProviderRateThrottledError)


class TestMailerSendSingle(TestCase):
    """
    Cover `Mailer.send()` for a single `EmailMessage`.
    """

    def setUp(self):
        self.message = MailerEmailMessage(
            to='to@example.com',
            subject='Subject',
            plain_text_content_or_template='Body',
        )

    def test_send_succeeds_without_raising(self):
        with patch('kpi.utils.mailer.send_mail') as send_mail_mock:
            Mailer.send(self.message)

        send_mail_mock.assert_called_once()

    def test_no_connection_raises_immediately_without_retry(self):
        with (
            patch(
                'kpi.utils.mailer.send_mail',
                side_effect=SMTPResponseException(550, b'Mailbox unavailable'),
            ) as send_mail_mock,
            self.assertRaises(MailerError),
        ):
            Mailer.send(self.message)

        # No connection was passed in, so there is nothing to reconnect
        send_mail_mock.assert_called_once()

    def test_refused_recipient_does_not_reset_the_connection(self):
        connection = MagicMock()
        with (
            patch(
                'kpi.utils.mailer.send_mail',
                side_effect=SMTPResponseException(550, b'Mailbox unavailable'),
            ) as send_mail_mock,
            patch('kpi.utils.mailer.Mailer._is_connection_alive', return_value=True),
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
            self.assertRaises(MailerError),
        ):
            Mailer.send(self.message, connection=connection)

        assert reset_mock.call_count == 0
        assert send_mail_mock.call_count == 1

    def test_dead_connection_is_reset_but_the_message_is_not_retried(self):
        # A dropped connection can happen right after the server already
        # accepted the message but before we read its acknowledgement, so a
        # resend risks a duplicate (see DEV-2675/PR #7435). The connection is
        # still repaired for the records still to come.
        connection = MagicMock()
        with (
            patch(
                'kpi.utils.mailer.send_mail',
                side_effect=SMTPServerDisconnected(),
            ) as send_mail_mock,
            patch('kpi.utils.mailer.Mailer._is_connection_alive', return_value=False),
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
            self.assertRaises(MailerError),
        ):
            Mailer.send(self.message, connection=connection)

        assert reset_mock.call_count == 1
        assert send_mail_mock.call_count == 1

    def test_dropped_socket_is_reset_and_classified_as_a_plain_error(self):
        # A raw OSError (e.g. ConnectionResetError) carries no SMTP status
        # code, but is still a dropped-connection signal like SMTPServerDisconnected.
        connection = MagicMock()
        with (
            patch(
                'kpi.utils.mailer.send_mail',
                side_effect=ConnectionResetError(),
            ) as send_mail_mock,
            patch('kpi.utils.mailer.Mailer._is_connection_alive', return_value=False),
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
            self.assertRaises(MailerError),
        ):
            Mailer.send(self.message, connection=connection)

        assert reset_mock.call_count == 1
        assert send_mail_mock.call_count == 1

    def test_throttled_signature_propagates_its_specific_type(self):
        connection = MagicMock()
        with (
            patch(
                'kpi.utils.mailer.send_mail',
                side_effect=SMTPResponseException(
                    454, b'Throttling failure: Maximum sending rate exceeded.'
                ),
            ),
            patch('kpi.utils.mailer.Mailer._is_connection_alive', return_value=True),
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
        ):
            with self.assertRaises(MailerProviderRateThrottledError):
                Mailer.send(self.message, connection=connection)

        # A throttled message is not a dropped connection, no reconnecting
        assert reset_mock.call_count == 0

    def test_send_updates_the_connection_last_used_timestamp(self):
        connection = MagicMock(spec=[])

        with patch('kpi.utils.mailer.send_mail'):
            Mailer.send(self.message, connection=connection)

        assert isinstance(connection._mailer_last_used, float)


class TestMailerSendBatch(TestCase):
    """
    Cover `Mailer.send()` for a list of `EmailMessage`s.
    """

    def setUp(self):
        self.messages = [
            MailerEmailMessage(
                to='to@example.com',
                subject='Subject',
                plain_text_content_or_template='Body',
            )
        ]

    def test_batch_send_succeeds_without_raising(self):
        connection = MagicMock()

        Mailer.send(self.messages, connection=connection)

        connection.send_messages.assert_called_once()

    def test_batch_failure_is_not_retried(self):
        connection = MagicMock()
        connection.send_messages.side_effect = SMTPResponseException(
            454, b'Throttling failure: Maximum sending rate exceeded.'
        )

        with (
            patch('kpi.utils.mailer.Mailer._is_connection_alive') as alive_mock,
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
            self.assertRaises(MailerProviderRateThrottledError),
        ):
            Mailer.send(self.messages, connection=connection)

        # The batch branch never probes or resets: retrying risks
        # re-sending messages that already went out earlier in the list
        assert alive_mock.call_count == 0
        assert reset_mock.call_count == 0
        assert connection.send_messages.call_count == 1

    def test_batch_dropped_socket_is_classified_as_a_plain_error(self):
        connection = MagicMock()
        connection.send_messages.side_effect = ConnectionResetError()

        with (
            patch('kpi.utils.mailer.Mailer._is_connection_alive') as alive_mock,
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
            self.assertRaises(MailerError),
        ):
            Mailer.send(self.messages, connection=connection)

        assert alive_mock.call_count == 0
        assert reset_mock.call_count == 0
        assert connection.send_messages.call_count == 1


class TestMailerIdleTimeout(TestCase):
    """
    Cover the proactive idle-timeout check on a reused connection.
    """

    def test_reopen_if_idle_skips_when_never_used(self):
        connection = MagicMock(spec=[])

        with patch('kpi.utils.mailer.Mailer._is_connection_alive') as alive_mock:
            Mailer._reopen_if_idle(connection, idle_timeout=10)

        assert alive_mock.call_count == 0

    def test_reopen_if_idle_skips_within_the_timeout(self):
        connection = MagicMock(spec=[])
        connection._mailer_last_used = monotonic()

        with patch('kpi.utils.mailer.Mailer._is_connection_alive') as alive_mock:
            Mailer._reopen_if_idle(connection, idle_timeout=10)

        assert alive_mock.call_count == 0

    def test_reopen_if_idle_resets_a_stale_dead_connection(self):
        connection = MagicMock(spec=[])
        connection._mailer_last_used = monotonic() - 20

        with (
            patch('kpi.utils.mailer.Mailer._is_connection_alive', return_value=False),
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
        ):
            Mailer._reopen_if_idle(connection, idle_timeout=10)

        assert reset_mock.call_count == 1

    def test_reopen_if_idle_leaves_a_stale_but_alive_connection_untouched(self):
        connection = MagicMock(spec=[])
        connection._mailer_last_used = monotonic() - 20

        with (
            patch('kpi.utils.mailer.Mailer._is_connection_alive', return_value=True),
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
        ):
            Mailer._reopen_if_idle(connection, idle_timeout=10)

        assert reset_mock.call_count == 0

    def test_send_proactively_reopens_a_stale_connection_before_sending(self):
        connection = MagicMock(spec=[])
        connection._mailer_last_used = monotonic() - 20
        message = MailerEmailMessage(
            to='to@example.com',
            subject='Subject',
            plain_text_content_or_template='Body',
        )

        with (
            patch('kpi.utils.mailer.Mailer._is_connection_alive', return_value=False),
            patch('kpi.utils.mailer.Mailer._reset_connection') as reset_mock,
            patch('kpi.utils.mailer.send_mail'),
        ):
            Mailer.send(message, connection=connection, idle_timeout=10)

        assert reset_mock.call_count == 1

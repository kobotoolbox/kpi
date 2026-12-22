from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.core.context import request_context
from ddt import data, ddt, unpack
from django.conf import settings
from django.core import mail
from django.db import connection
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from model_bakery import baker
from rest_framework import status

from kobo.apps.accounts.email_previews import (
    ACTIVATE_URL,
    EMAIL_CHANGE,
    PASSWORD_RESET,
    PASSWORD_RESET_URL,
    PREVIEWS,
    RESEND,
    SIGNUP,
    html_body,
    render_email,
    render_preview,
)
from kobo.apps.accounts.models import EmailContent
from .utils import HEADLESS_PASSWORD_REQUEST_URL, NEW_PASSWORD_ROUTE

# A phrase unique to each confirmation email's wording
CONFIRMATION_EMAILS = (
    (SIGNUP, 'Welcome to KoboToolbox'),
    (RESEND, 'Since you were unable to use your previous account activation link'),
    (
        EMAIL_CHANGE,
        'To confirm the email address associated with your KoboToolbox account',
    ),
)
ACCOUNT_EMAILS = CONFIRMATION_EMAILS + (
    (PASSWORD_RESET, 'We’ve received a password reset request'),
)


@ddt
class AccountEmailTemplateTestCase(TestCase):
    """
    Each account email ships an HTML body alongside its plain-text one

    allauth attaches the HTML purely because a `_message.html` sits next to the
    `_message.txt`; nothing in `AccountAdapter` arranges it. Pinning that down
    turns a lost HTML body into a failure instead of a silent downgrade.
    """

    def setUp(self):
        self.user = baker.make(
            settings.AUTH_USER_MODEL, username='kobo_user', email='user@example.com'
        )

    @data(*ACCOUNT_EMAILS)
    @unpack
    def test_email_has_both_bodies(self, template_prefix, unique_phrase):
        message = render_email(template_prefix, self.user)

        assert message.subject
        assert unique_phrase in message.body
        assert unique_phrase in html_body(message)

    @data(*CONFIRMATION_EMAILS)
    @unpack
    def test_both_bodies_carry_the_activation_link(self, template_prefix, _phrase):
        message = render_email(template_prefix, self.user)

        assert ACTIVATE_URL in message.body
        assert 'href="%s"' % ACTIVATE_URL in html_body(message)

    @data(*ACCOUNT_EMAILS)
    @unpack
    def test_html_body_uses_the_shared_chrome(self, template_prefix, _phrase):
        """
        All extend `base_message.html`, so all get its footer
        """

        html = html_body(render_email(template_prefix, self.user))

        assert '<!doctype html>' in html
        assert 'KoboToolbox-CleanLogo.png' in html
        assert 'kobotoolbox.org/privacy/' in html

    @data(
        (SIGNUP, 'Activate my account'),
        (RESEND, 'Activate my account'),
        (EMAIL_CHANGE, 'Confirm my email address'),
        (PASSWORD_RESET, 'Reset my password'),
    )
    @unpack
    def test_button_label_is_sentence_case(self, template_prefix, label):
        html = html_body(render_email(template_prefix, self.user))

        assert '>%s</a>' % label in html

    @data(*CONFIRMATION_EMAILS)
    @unpack
    def test_default_expiry_reads_24_hours(self, template_prefix, _phrase):
        message = render_email(template_prefix, self.user)

        assert 'expire in 24 hours' in message.body
        assert 'expires in 24 hours' in html_body(message)

    @data(*CONFIRMATION_EMAILS)
    @unpack
    @override_settings(ACCOUNT_EMAIL_CONFIRMATION_EXPIRE_DAYS=3)
    def test_expiry_follows_the_setting(self, template_prefix, _phrase):
        message = render_email(template_prefix, self.user)

        assert 'expire in 72 hours' in message.body
        assert 'expires in 72 hours' in html_body(message)
        assert '24 hours' not in message.body + html_body(message)

    @override_settings(ACCOUNT_EMAIL_CONFIRMATION_EXPIRE_DAYS=2)
    def test_sent_email_states_the_expiry(self):
        """The real send path, so the adapter's context is covered too"""
        address = EmailAddress.objects.create(
            user=self.user, email=self.user.email, primary=True, verified=False
        )
        request = RequestFactory().post('/')
        # allauth reads the request from its own context, not from the argument
        with request_context(request):
            EmailConfirmationHMAC(address).send(request=request, signup=True)

        (message,) = mail.outbox
        assert 'expire in 48 hours' in message.body
        assert 'expires in 48 hours' in html_body(message)

    @data(*ACCOUNT_EMAILS)
    @unpack
    def test_plain_text_greeting_is_not_html_escaped(self, template_prefix, _phrase):
        """
        Nothing renders the plain-text body as HTML, so a name with punctuation
        has to arrive as typed rather than as `O&#x27;Connor`
        """
        self.user.first_name = "O'Connor & Sons <Ltd>"
        body = render_email(template_prefix, self.user).body

        assert "Hi O'Connor & Sons <Ltd>," in body

    @data(*ACCOUNT_EMAILS)
    @unpack
    def test_html_body_escapes_the_username(self, template_prefix, _phrase):
        """
        The greeting falls back to the username, which the account holder chose
        """
        self.user.username = '<script>alert(1)</script>'
        html = html_body(render_email(template_prefix, self.user))

        assert '<script>' not in html
        assert '&lt;script&gt;' in html

    def test_password_reset_bodies_carry_the_link_and_username(self):
        message = render_email(PASSWORD_RESET, self.user)
        html = html_body(message)

        assert PASSWORD_RESET_URL in message.body
        assert 'href="%s"' % PASSWORD_RESET_URL in html
        # Accounts can share an address, so the username tells them apart
        assert 'Your username is kobo_user.' in message.body
        assert 'Your username is kobo_user.' in html

    @override_settings(ACCOUNT_RATE_LIMITS=False)
    def test_forgot_password_sends_an_html_email(self):
        """
        The real send path, as the "Forgot password" screen triggers it
        """

        response = self.client.post(
            HEADLESS_PASSWORD_REQUEST_URL,
            {'email': self.user.email},
            content_type='application/json',
        )
        assert response.status_code == status.HTTP_200_OK

        (message,) = mail.outbox
        html = html_body(message)
        assert f'href="http://testserver{NEW_PASSWORD_ROUTE}' in html
        assert 'Your username is kobo_user.' in html


class SignupEmailAdminOverrideTestCase(TestCase):
    """
    An instance admin's `EmailContent` edits have to reach the HTML body too

    Most clients show the HTML part, so honouring the override only in the
    plain-text body would look to a self-hosting admin like their customisation
    had stopped working.
    """

    template_prefix = SIGNUP

    def setUp(self):
        self.user = baker.make(
            settings.AUTH_USER_MODEL, username='kobo_user', email='user@example.com'
        )

    def override(self, **sections):
        for section_name, content in sections.items():
            EmailContent.objects.create(
                email_name=EmailContent.EmailOptions.ACTIVATION_EMAIL,
                section_name=section_name,
                content=content,
            )

    def test_custom_sections_replace_the_defaults(self):
        self.override(
            section_one='Activate here: ##activate_url##',
            section_two='Written for ##user##',
        )
        html = html_body(render_email(self.template_prefix, self.user))

        assert 'Activate here:' in html
        assert 'Written for kobo_user' in html
        # The designed defaults step aside entirely; the wording is the admin's
        assert 'Welcome to KoboToolbox, kobo_user!' not in html
        assert 'Activate my account' not in html
        assert 'Help Center' not in html

    def test_placeholders_become_links_and_paragraphs_survive(self):
        self.override(section_one='First line.\n\nLink: ##activate_url##')
        html = html_body(render_email(self.template_prefix, self.user))

        assert '<p>First line.</p>' in html
        # `urlize` percent-encodes the href but leaves the visible text intact
        assert '>%s</a>' % ACTIVATE_URL in html

    def test_admin_markup_is_escaped(self):
        """Admins edit plain text; treating it as HTML would be an injection"""
        self.override(section_one='<script>alert(1)</script>')
        html = html_body(render_email(self.template_prefix, self.user))

        assert '<script>' not in html
        assert '&lt;script&gt;' in html

    def test_sections_are_read_once_per_render(self):
        """
        The admin sections are needed in two blocks, and both are served by a
        single read; see the `email_sections` tag
        """
        self.override(section_one='Activate here: ##activate_url##')
        with CaptureQueriesContext(connection) as captured:
            render_to_string(
                f'{self.template_prefix}_message.html',
                {'user': self.user, 'activate_url': ACTIVATE_URL},
            )

        reads = [
            query['sql']
            for query in captured.captured_queries
            if 'accounts_emailcontent' in query['sql']
        ]
        assert len(reads) == 1, reads

    def test_blank_sections_drop_the_text(self):
        """
        A row that exists but is empty means "say nothing here", matching the
        plain-text template's behaviour
        """
        self.override(section_one='', section_two='')
        html = html_body(render_email(self.template_prefix, self.user))

        assert 'Welcome to KoboToolbox, kobo_user!' not in html
        assert 'Activate my account' not in html
        assert 'Help Center' not in html
        # Still a complete document, just without those two sections
        assert '<!doctype html>' in html
        assert 'kobotoolbox.org/privacy/' in html


class EmailPreviewTestCase(TestCase):
    """
    The browser previews of these emails keep working

    A broken preview surfaces only when somebody opens it, possibly long after
    whatever broke it.
    """

    def test_every_variant_renders(self):
        for preview in PREVIEWS:
            with self.subTest(preview.slug):
                message = render_preview(preview)
                link = (
                    PASSWORD_RESET_URL
                    if preview.template_prefix == PASSWORD_RESET
                    else ACTIVATE_URL
                )

                assert message.subject
                assert link in message.body
                assert link in html_body(message)

    def test_rendering_leaves_the_instance_own_content_alone(self):
        """
        The customized variants write `EmailContent` rows and roll them back. If
        any of that escaped, opening a preview would rewrite the activation email
        a self-hosting admin had set up.
        """
        row = EmailContent.objects.create(
            email_name=EmailContent.EmailOptions.ACTIVATION_EMAIL,
            section_name=EmailContent.SectionOptions.SECTION_ONE,
            content='set by an admin',
        )

        for preview in PREVIEWS:
            render_preview(preview)

        assert list(EmailContent.objects.values_list('pk', flat=True)) == [row.pk]
        row.refresh_from_db()
        assert row.content == 'set by an admin'

from constance.test import override_config
from django.test import TestCase
from django.utils import translation

from kobo.apps.accounts.signup_fields import SignupExtraFieldsForm
from kobo.static_lists import USER_METADATA_DEFAULT_LABELS


class SignupExtraFieldsFormTestCase(TestCase):
    """
    `USER_METADATA_FIELDS` decides whether the newsletter checkbox is asked
    for, whether it is required, and its label in each language
    """

    @override_config(USER_METADATA_FIELDS=[{'name': 'name', 'required': True}])
    def test_newsletter_is_absent_when_not_configured(self):
        assert 'newsletter_subscription' not in SignupExtraFieldsForm().fields

    @override_config(
        USER_METADATA_FIELDS=[{'name': 'newsletter_subscription', 'required': True}]
    )
    def test_newsletter_without_custom_label_can_be_required(self):
        field = SignupExtraFieldsForm().fields['newsletter_subscription']

        assert field.required
        assert field.label == USER_METADATA_DEFAULT_LABELS['newsletter_subscription']

    @override_config(
        USER_METADATA_FIELDS=[
            {
                'name': 'newsletter_subscription',
                'required': False,
                'label': {
                    'default': 'Send me news',
                    'fr': 'Envoyez-moi des nouvelles',
                },
            }
        ]
    )
    def test_newsletter_label_falls_back_to_the_default_one(self):
        for language, label in [
            ('fr', 'Envoyez-moi des nouvelles'),
            ('es', 'Send me news'),
        ]:
            with translation.override(language):
                field = SignupExtraFieldsForm().fields['newsletter_subscription']

            assert not field.required
            assert field.label == label

    @override_config(
        USER_METADATA_FIELDS=[
            {
                'name': 'newsletter_subscription',
                'label': {'fr': 'Envoyez-moi des nouvelles'},
            }
        ]
    )
    def test_newsletter_label_without_default_is_still_shown(self):
        with translation.override('fr'):
            field = SignupExtraFieldsForm().fields['newsletter_subscription']

        assert field.label == 'Envoyez-moi des nouvelles'

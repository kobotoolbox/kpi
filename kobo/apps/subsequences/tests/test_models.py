import uuid
from copy import deepcopy
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError
from django.test import TestCase
from freezegun import freeze_time

from kobo.apps.kobo_auth.shortcuts import User
from kpi.models import Asset
from ..actions import (
    AutomaticGoogleTranscriptionAction,
    AutomaticGoogleTranslationAction,
)
from ..constants import SUBMISSION_UUID_FIELD
from ..exceptions import InvalidAction, InvalidXPath
from ..models import (
    BulkActionItemStatus,
    BulkActionStatus,
    QuestionAdvancedFeature,
    SubmissionSupplement,
    SubsequenceBulkAction,
    SubsequenceBulkActionItem,
)
from .constants import EMPTY_SUPPLEMENT


class MockNLPService:
    def __init__(self, submission, asset, *args, **kwargs):
        self.submission = submission
        self.asset = asset

    def process_data(self, *args, **kwargs):
        pass


class SubmissionSupplementTestCase(TestCase):

    EXPECTED_SUBMISSION_SUPPLEMENT = {
        '_version': '20250820',
        'group_name/question_name': {
            'manual_transcription': {
                '_dateCreated': '2024-04-08T15:27:00Z',
                '_dateModified': '2024-04-08T15:31:00Z',
                '_versions': [
                    {
                        '_data': {
                            'language': 'ar',
                            'value': 'مجنون',
                        },
                        '_dateCreated': '2024-04-08T15:31:00Z',
                        '_dateAccepted': '2024-04-08T15:31:00Z',
                        '_uuid': '51ff33a5-62d6-48ec-94b2-2dfb406e1dee',
                    },
                    {
                        '_data': {
                            'language': 'ar',
                            'value': 'هائج',
                        },
                        '_dateCreated': '2024-04-08T15:27:00Z',
                        '_dateAccepted': '2024-04-08T15:27:00Z',
                        '_uuid': '123e4567-e89b-12d3-a456-426614174000',
                    },
                ],
            },
            'manual_translation': {
                'en': {
                    '_dateCreated': '2024-04-08T15:27:00Z',
                    '_dateModified': '2024-04-08T15:27:00Z',
                    '_versions': [
                        {
                            '_data': {
                                'language': 'en',
                                'value': 'berserk',
                            },
                            '_dateCreated': '2024-04-08T15:27:00Z',
                            '_dateAccepted': '2024-04-08T15:27:00Z',
                            '_uuid': '22b04ce8-61c2-4383-836f-5d5f0ad73645',
                            '_dependency': {
                                '_uuid': '123e4567-e89b-12d3-a456-426614174000',
                                '_actionId': 'manual_transcription',
                            },
                        }
                    ],
                },
                'es': {
                    '_dateCreated': '2024-04-08T15:29:00Z',
                    '_dateModified': '2024-04-08T15:32:00Z',
                    '_versions': [
                        {
                            '_data': {
                                'language': 'es',
                                'value': 'enloquecido',
                            },
                            '_dateCreated': '2024-04-08T15:32:00Z',
                            '_dateAccepted': '2024-04-08T15:32:00Z',
                            '_uuid': 'd69b9263-04fd-45b4-b011-2e166cfefd4a',
                            '_dependency': {
                                '_uuid': '51ff33a5-62d6-48ec-94b2-2dfb406e1dee',
                                '_actionId': 'manual_transcription',
                            },
                        },
                        {
                            '_data': {
                                'language': 'es',
                                'value': 'loco',
                            },
                            '_dateCreated': '2024-04-08T15:29:00Z',
                            '_dateAccepted': '2024-04-08T15:29:00Z',
                            '_uuid': '30d0f39c-a1dd-43fe-999a-844f12f83d31',
                            '_dependency': {
                                '_uuid': '123e4567-e89b-12d3-a456-426614174000',
                                '_actionId': 'manual_transcription',
                            },
                        },
                    ],
                },
            },
        },
    }

    def setUp(self):
        # Create owner user
        self.owner = User.objects.create_user(
            username='alice',
            email='alice@example.com',
            password='password',
        )

        # Create Asset with minimal advanced_features
        self.asset = Asset.objects.create(
            owner=self.owner,
            name='Test Asset',
        )
        self.xpath = 'group_name/question_name'
        QuestionAdvancedFeature.objects.create(
            question_xpath=self.xpath,
            action='manual_transcription',
            params=[{'language': 'en'}],
            asset=self.asset,
        )
        QuestionAdvancedFeature.objects.create(
            question_xpath=self.xpath,
            action='manual_translation',
            params=[{'language': 'fr'}, {'language': 'es'}],
            asset=self.asset,
        )

        # Mock submission with minimal info needed for subsequence actions
        self.submission_root_uuid = '123e4567-e89b-12d3-a456-426614174000'
        self.submission = {
            SUBMISSION_UUID_FIELD: self.submission_root_uuid,
            self.xpath: 'audio.m4a',
        }

    def _add_manual_nlp_action(
        self,
        nlp_action: str,
        language: str,
        value: str,
    ):
        SubmissionSupplement.revise_data(
            self.asset,
            self.submission,
            incoming_data={
                '_version': '20250820',
                self.xpath: {
                    f'manual_{nlp_action}': {'language': language, 'value': value}
                },
            },
        )

    def _add_automatic_nlp_action(
        self, nlp_action: str, language: str, value: str, accept=False
    ):
        service = (
            AutomaticGoogleTranscriptionAction
            if nlp_action == 'transcription'
            else AutomaticGoogleTranslationAction
        )
        with patch.object(
            MockNLPService,
            'process_data',
            return_value={'value': value, 'status': 'complete'},
        ):
            with patch.object(
                service, 'get_nlp_service_class', return_value=MockNLPService
            ):
                SubmissionSupplement.revise_data(
                    self.asset,
                    self.submission,
                    incoming_data={
                        '_version': '20250820',
                        self.xpath: {
                            f'automatic_google_{nlp_action}': {'language': language}
                        },
                    },
                )
                if accept:
                    SubmissionSupplement.revise_data(
                        self.asset,
                        self.submission,
                        incoming_data={
                            '_version': '20250820',
                            self.xpath: {
                                f'automatic_google_{nlp_action}': {
                                    'language': language,
                                    'accepted': True,
                                }
                            },
                        },
                    )

    def _enable_nlp_action(self, action: str, languages: list[str]):
        feature, _ = QuestionAdvancedFeature.objects.get_or_create(
            asset=self.asset,
            action=action,
            question_xpath=self.xpath,
            defaults={'params': []},
        )
        for lang in languages:
            if {'language': lang} not in feature.params:
                feature.params.append({'language': lang})
        feature.save()

    def test_retrieve_empty_data(self):
        assert (
            SubmissionSupplement.retrieve_data(self.asset, self.submission_root_uuid)
            == EMPTY_SUPPLEMENT
        )

    def test_retrieve_data_with_invalid_arguments(self):
        with pytest.raises(ValueError):
            SubmissionSupplement.retrieve_data(
                self.asset, submission_root_uuid=None, prefetched_supplement=None
            )

    def test_retrieve_data_output_returns_pending_review_for_unaccepted_answer(self):
        """
        Unaccepted NLP results are no longer suppressed from the output

        When a transcription or translation version has a value but no
        `_dateAccepted`, `retrieve_data(for_output=True)` must include it
        with `pendingReview: True` so the FE can render the "Review" button.
        `value` is intentionally blanked out (empty string) from the pending
        payload so the unreviewed result isn't leaked, while still letting
        formpack exports read `value` unconditionally without crashing.
        """
        self._add_manual_nlp_action('transcription', 'en', 'Hello')
        self._add_manual_nlp_action('translation', 'es', 'Hola')
        ss = SubmissionSupplement.objects.get(
            asset=self.asset, submission_uuid=self.submission_root_uuid
        )
        # Clear _dateAccepted to simulate an unaccepted result
        ss.content[self.xpath]['manual_transcription']['_versions'][0][
            '_dateAccepted'
        ] = None
        ss.content[self.xpath]['manual_translation']['es']['_versions'][0][
            '_dateAccepted'
        ] = None
        ss.save()

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        transcription_data = output[self.xpath].get('transcript')
        translation_data = output[self.xpath].get('translation')

        # Pending transcription: pendingReview present, value blanked out
        assert transcription_data is not None
        assert transcription_data.get('pendingReview') is True
        assert transcription_data['value'] == ''
        assert transcription_data['languageCode'] == 'en'

        # Pending translation: pendingReview present, value blanked out
        assert translation_data is not None
        assert translation_data['es'].get('pendingReview') is True
        assert translation_data['es']['value'] == ''
        assert translation_data['es']['languageCode'] == 'es'

    def test_retrieve_data_for_output_selects_most_recent_transcript(self):
        # Enable manual transcriptions in French
        self._enable_nlp_action('manual_transcription', ['fr'])
        self._enable_nlp_action('automatic_google_transcription', ['en', 'es'])

        self._add_manual_nlp_action('transcription', 'en', 'Hello')
        self._add_automatic_nlp_action('transcription', 'en', 'Hello automatic', True)
        self._add_automatic_nlp_action('transcription', 'es', 'Hola', True)
        self._add_manual_nlp_action('transcription', 'fr', 'Bonjour')

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        transcription_data = output[self.xpath].get('transcript')
        assert transcription_data == {
            'value': 'Bonjour',
            'languageCode': 'fr',
            'regionCode': None,
        }

    def test_retrieve_data_for_output_selects_most_recent_translation_by_language(self):
        # Enable automatic translations in Spanish and German
        self._enable_nlp_action('automatic_google_translation', ['es', 'de'])
        # translations require a transcription
        self._add_manual_nlp_action('transcription', 'en', 'Hi')

        self._add_manual_nlp_action('translation', 'es', 'Hola')
        self._add_manual_nlp_action('translation', 'fr', 'Bonjour')
        self._add_automatic_nlp_action('translation', 'es', 'Hola automatico', True)
        self._add_automatic_nlp_action('translation', 'de', 'Guten tag', True)

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        translations = output[self.xpath]['translation']
        # most recent Spanish translation
        assert translations['es']['value'] == 'Hola automatico'
        assert translations['fr']['value'] == 'Bonjour'
        assert translations['de']['value'] == 'Guten tag'

    def test_retrieve_data_for_output_deletion_suppresses_older_sibling_transcript(
        self,
    ):
        """
        Regression test for DEV-3068

        Deleting the manual transcript must not resurrect the older accepted
        automatic transcript from a sibling action. Without the deletion
        competing in the cross-action arbitration, the stale automatic result
        would reappear in the data table.
        """
        self._enable_nlp_action('manual_transcription', ['en'])
        self._enable_nlp_action('automatic_google_transcription', ['en'])

        # Older accepted automatic transcript
        self._add_automatic_nlp_action('transcription', 'en', 'Hello auto', accept=True)
        # Manual transcript then its deletion, the deletion being newest overall
        self._add_manual_nlp_action('transcription', 'en', 'Hello manual')
        self._add_manual_nlp_action('transcription', 'en', None)

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        assert output[self.xpath].get('transcript') is None

    def test_retrieve_data_for_output_newer_sibling_beats_deletion(self):
        """
        A deletion must not suppress a newer result from a sibling action

        When a manual deletion is followed by a newer accepted automatic
        transcript, the automatic value must show; otherwise a stale deletion
        would wrongly blank out a fresh result.
        """
        self._enable_nlp_action('manual_transcription', ['en'])
        self._enable_nlp_action('automatic_google_transcription', ['en'])

        # Manual transcript then its deletion, both older
        self._add_manual_nlp_action('transcription', 'en', 'Hello')
        self._add_manual_nlp_action('transcription', 'en', None)
        # Newer accepted automatic transcript
        self._add_automatic_nlp_action('transcription', 'en', 'Auto hello', accept=True)

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        transcript = output[self.xpath].get('transcript')
        assert transcript is not None
        assert transcript['value'] == 'Auto hello'

    def test_retrieve_data_for_output_deletion_suppresses_sibling_translation(self):
        """
        A per-language deletion must suppress only its own sibling translation

        Deleting the manual Spanish translation must omit the Spanish column
        without resurrecting the older accepted automatic Spanish translation,
        while leaving the untouched German translation intact.
        """
        self._enable_nlp_action('manual_translation', ['es', 'de'])
        self._enable_nlp_action('automatic_google_translation', ['es', 'de'])
        # translations require a transcription
        self._add_manual_nlp_action('transcription', 'en', 'Hi')

        # Older accepted automatic translations
        self._add_automatic_nlp_action('translation', 'es', 'Hola auto', accept=True)
        self._add_automatic_nlp_action('translation', 'de', 'Guten tag', accept=True)
        # Manual Spanish translation then its deletion, the deletion being newest
        self._add_manual_nlp_action('translation', 'es', 'Hola manual')
        self._add_manual_nlp_action('translation', 'es', None)

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        translations = output[self.xpath].get('translation', {})
        assert 'es' not in translations
        assert translations['de']['value'] == 'Guten tag'

    def test_retrieve_data_for_output_deleted_latest_version_returns_empty(self):
        """
        When the latest transcription version is deleted (value is None / status
        'deleted'), the question must be omitted from the output entirely even
        if an older non-deleted version exists
        """
        self._enable_nlp_action('automatic_google_transcription', ['en'])
        # Add a completed transcription first
        self._add_automatic_nlp_action('transcription', 'en', 'Hello', accept=True)

        # Now simulate a deletion by writing a null-value version on top
        ss = SubmissionSupplement.objects.get(
            asset=self.asset, submission_uuid=self.submission_root_uuid
        )
        deleted_version = {
            '_data': {'language': 'en', 'status': 'deleted', 'value': None},
            '_dateCreated': '2099-01-01T00:00:00.000000Z',
            '_uuid': 'aaaaaaaa-0000-0000-0000-000000000000',
        }
        ss.content[self.xpath]['automatic_google_transcription']['_versions'].insert(
            0, deleted_version
        )
        ss.save()

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        assert output[self.xpath].get('transcript') is None

    def test_retrieve_data_for_output_auto_pending_beats_manual_accepted(self):
        """
        An unaccepted automatic transcription (pending review) with a more recent
        creation date must win over an older accepted manual transcription

        The FE should see `pendingReview: True` so it can prompt the user to
        review the new automatic result, regardless of the earlier manual accept
        """
        self._enable_nlp_action('manual_transcription', ['en'])
        self._enable_nlp_action('automatic_google_transcription', ['en'])

        # Add an accepted manual transcription first (older creation date)
        self._add_manual_nlp_action('transcription', 'en', 'Manual Hello')

        # Add an automatic transcription (newer)
        self._add_automatic_nlp_action(
            'transcription', 'en', 'Auto Hello', accept=False
        )

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        transcript = output[self.xpath].get('transcript')

        assert transcript is not None
        assert transcript.get('pendingReview') is True
        assert transcript['value'] == ''
        assert transcript['languageCode'] == 'en'

    def test_retrieve_data_for_output_pending_transcript_names_its_action(self):
        """
        A pending transcript must say which action made it, because accepting it
        in bulk only works through that same action. When several actions have a
        pending transcript, it must be the one whose transcript is displayed
        """

        google_version = {
            '_data': {'language': 'en', 'status': 'complete', 'value': 'Google'},
            '_dateCreated': '2026-01-01T00:00:00Z',
            '_uuid': '123e4567-e89b-12d3-a456-426614174001',
        }
        gemini_version = {
            '_data': {'language': 'en', 'status': 'complete', 'value': 'Gemini'},
            '_dateCreated': '2026-01-02T00:00:00Z',
            '_uuid': '123e4567-e89b-12d3-a456-426614174002',
        }
        versions_by_action = {
            'automatic_google_transcription': google_version,
            'automatic_gemini_transcription': gemini_version,
        }
        for action_id in versions_by_action:
            self._enable_nlp_action(action_id, ['en'])

        for action_ids, displayed_action_id in (
            (['automatic_google_transcription'], 'automatic_google_transcription'),
            (['automatic_gemini_transcription'], 'automatic_gemini_transcription'),
            (list(versions_by_action), 'automatic_gemini_transcription'),
        ):
            with self.subTest(action_ids=action_ids):
                supplement = {
                    '_version': '20250820',
                    self.xpath: {
                        action_id: {
                            '_dateCreated': '2026-01-01T00:00:00Z',
                            '_dateModified': '2026-01-01T00:00:00Z',
                            '_versions': [versions_by_action[action_id]],
                        }
                        for action_id in action_ids
                    },
                }
                output = SubmissionSupplement.retrieve_data(
                    self.asset, prefetched_supplement=supplement, for_output=True
                )
                transcript = output[self.xpath]['transcript']
                assert transcript['pendingReview'] is True
                assert transcript['actionId'] == displayed_action_id

    def test_retrieve_data_for_output_accepted_transcript_has_no_pending_review(self):
        """
        An accepted transcription must not include `pendingReview` and must
        include `value`, the existing behaviour must remain intact
        """
        self._add_manual_nlp_action('transcription', 'en', 'Hello World')

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        transcript = output[self.xpath].get('transcript')

        assert transcript is not None
        assert 'pendingReview' not in transcript
        assert 'actionId' not in transcript
        assert transcript['value'] == 'Hello World'
        assert transcript['languageCode'] == 'en'

    def test_retrieve_data_for_output_in_progress_version_returns_empty(self):
        """
        A transcription whose latest version is still in-progress (`value`
        absent from `_data`) must be omitted from the output
        """
        self._enable_nlp_action('automatic_google_transcription', ['en'])
        ss_content = {
            '_version': '20250820',
            self.xpath: {
                'automatic_google_transcription': {
                    '_dateCreated': '2026-01-01T00:00:00.000000Z',
                    '_dateModified': '2026-01-01T00:00:00.000000Z',
                    '_versions': [
                        {
                            '_dateCreated': '2026-01-01T00:00:00.000000Z',
                            '_uuid': 'bbbbbbbb-0000-0000-0000-000000000000',
                            '_data': {
                                'language': 'en',
                                'status': 'in_progress',
                                # no 'value' key, still processing
                            },
                        }
                    ],
                }
            },
        }
        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=self.submission_root_uuid,
            content=ss_content,
        )

        output = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid, for_output=True
        )
        assert output[self.xpath].get('transcript') is None

    def test_retrieve_data_with_stale_questions(self):
        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=self.submission_root_uuid,
            content=deepcopy(self.EXPECTED_SUBMISSION_SUPPLEMENT),
        )
        self.asset.advanced_features_set.all().delete()
        submission_supplement = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid
        )
        assert submission_supplement == {self.xpath: {}, '_version': '20250820'}

    def test_retrieve_data_skips_unconfigured_action(self):
        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=self.submission_root_uuid,
            content=deepcopy(self.EXPECTED_SUBMISSION_SUPPLEMENT),
        )
        self.asset.advanced_features_set.filter(action='manual_translation').delete()
        submission_supplement = SubmissionSupplement.retrieve_data(
            self.asset, self.submission_root_uuid
        )
        assert self.xpath in submission_supplement
        assert 'manual_transcription' in submission_supplement[self.xpath]
        assert 'manual_translation' not in submission_supplement[self.xpath]

    # skip until we update how we migrate advanced_actions
    @pytest.mark.skip()
    def test_retrieve_data_from_migrated_data(self):
        submission_supplement = {
            self.xpath: {
                'transcript': {
                    'languageCode': 'ar',
                    'value': 'فارغ',
                    'dateCreated': '2024-04-08T15:27:00Z',
                    'dateModified': '2024-04-08T15:31:00Z',
                    'revisions': [
                        {
                            'languageCode': 'ar',
                            'value': 'هائج',
                            'dateModified': '2024-04-08T15:27:00Z',
                        }
                    ],
                },
                'translation': [
                    {
                        'languageCode': 'en',
                        'value': 'berserk',
                        'dateCreated': '2024-04-08T15:27:00Z',
                        'dateModified': '2024-04-08T15:27:00Z',
                    },
                    {
                        'languageCode': 'es',
                        'value': 'enloquecido',
                        'dateCreated': '2024-04-08T15:29:00Z',
                        'dateModified': '2024-04-08T15:32:00Z',
                        'revisions': [
                            {
                                'languageCode': 'es',
                                'value': 'loco',
                                'dateModified': '2024-04-08T15:29:00Z',
                            }
                        ],
                    },
                ],
            },
        }

        SubmissionSupplement.objects.create(
            asset=self.asset,
            submission_uuid=self.submission_root_uuid,
            content=submission_supplement,
        )
        submission_supplement = SubmissionSupplement.retrieve_data(
            self.asset, submission_root_uuid=self.submission_root_uuid
        )
        assert submission_supplement == self.EXPECTED_SUBMISSION_SUPPLEMENT

    def test_retrieve_data_with_submission_root_uuid(self):
        self.test_revise_data()
        submission_supplement = SubmissionSupplement.retrieve_data(
            self.asset, submission_root_uuid=self.submission_root_uuid
        )
        assert submission_supplement == self.EXPECTED_SUBMISSION_SUPPLEMENT

    def test_revise_data(self):
        assert not SubmissionSupplement.objects.filter(
            submission_uuid=self.submission_root_uuid
        ).exists()

        fake_uuids = [
            uuid.UUID('123e4567-e89b-12d3-a456-426614174000'),
            uuid.UUID('22b04ce8-61c2-4383-836f-5d5f0ad73645'),
            uuid.UUID('30d0f39c-a1dd-43fe-999a-844f12f83d31'),
            uuid.UUID('51ff33a5-62d6-48ec-94b2-2dfb406e1dee'),
            uuid.UUID('d69b9263-04fd-45b4-b011-2e166cfefd4a'),
        ]

        self._enable_nlp_action('manual_transcription', ['ar'])
        self._enable_nlp_action('manual_translation', ['en'])

        with patch('uuid.uuid4', side_effect=fake_uuids):

            frozen_datetime_now = datetime(
                2024, 4, 8, 15, 27, 0, tzinfo=ZoneInfo('UTC')
            )
            with freeze_time(frozen_datetime_now):

                # 1) First call with transcription (ar) and translation (en)
                SubmissionSupplement.revise_data(
                    self.asset,
                    self.submission,
                    {
                        '_version': '20250820',
                        self.xpath: {
                            'manual_transcription': {
                                'language': 'ar',
                                'value': 'هائج',
                            },
                            'manual_translation': {
                                'language': 'en',
                                'value': 'berserk',
                            },
                        },
                    },
                )

            # Make sure a SubmissionSupplement object has been created
            assert SubmissionSupplement.objects.filter(
                submission_uuid=self.submission_root_uuid
            ).exists()

            # 2) Call with translation es = "loco"
            frozen_datetime_now = datetime(
                2024, 4, 8, 15, 29, 0, tzinfo=ZoneInfo('UTC')
            )
            with freeze_time(frozen_datetime_now):
                SubmissionSupplement.revise_data(
                    self.asset,
                    self.submission,
                    {
                        '_version': '20250820',
                        self.xpath: {
                            'manual_translation': {
                                'language': 'es',
                                'value': 'loco',
                            },
                        },
                    },
                )

            assert (
                SubmissionSupplement.objects.filter(
                    submission_uuid=self.submission_root_uuid
                ).count()
                == 1
            )

            # 3) Call with transcription ar = 'مجنون'
            frozen_datetime_now = datetime(
                2024, 4, 8, 15, 31, 0, tzinfo=ZoneInfo('UTC')
            )
            with freeze_time(frozen_datetime_now):
                submission_supplement = SubmissionSupplement.revise_data(
                    self.asset,
                    self.submission,
                    {
                        '_version': '20250820',
                        self.xpath: {
                            'manual_transcription': {
                                'language': 'ar',
                                'value': 'مجنون',
                            },
                        },
                    },
                )

            # 4) Call with translation es = "enloquecido"
            frozen_datetime_now = datetime(
                2024, 4, 8, 15, 32, 0, tzinfo=ZoneInfo('UTC')
            )
            with freeze_time(frozen_datetime_now):
                submission_supplement = SubmissionSupplement.revise_data(
                    self.asset,
                    self.submission,
                    {
                        '_version': '20250820',
                        self.xpath: {
                            'manual_translation': {
                                'language': 'es',
                                'value': 'enloquecido',
                            },
                        },
                    },
                )

            assert submission_supplement == self.EXPECTED_SUBMISSION_SUPPLEMENT

    def test_revise_data_raise_error_wrong_action(self):

        with pytest.raises(InvalidAction):
            SubmissionSupplement.revise_data(
                self.asset,
                self.submission,
                {
                    '_version': '20250820',
                    self.xpath: {'my_other_action': {'param': 'foo'}},
                },
            )

    def test_revise_data_raise_error_wrong_question_name(self):

        with pytest.raises(InvalidXPath):
            SubmissionSupplement.revise_data(
                self.asset,
                self.submission,
                {
                    '_version': '20250820',
                    'group_name/other_question_name': {
                        'manual_translation': {
                            'language': 'en',
                            'value': 'crazy',
                        }
                    },
                },
            )


class SubsequenceBulkActionModelTestCase(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username='bob',
            email='bob@example.com',
            password='password',
        )
        self.asset = Asset.objects.create(owner=self.owner, name='Bulk Asset')

    def test_make_params_hash_is_deterministic(self):
        hash1 = SubsequenceBulkAction.make_params_hash(
            {'language': 'en', 'locale': 'en-US'}
        )
        hash2 = SubsequenceBulkAction.make_params_hash(
            {'locale': 'en-US', 'language': 'en'}
        )

        assert hash1 == hash2

    def test_create_with_items_populates_children(self):
        parent = SubsequenceBulkAction.create_with_items(
            asset=self.asset,
            action_id='automatic_google_transcription',
            question_xpath='q1',
            params={'language': 'en', 'locale': 'en-US'},
            created_by=self.owner.username,
            submission_root_uuids=['uuid-1', 'uuid-2'],
        )

        items = list(parent.items.order_by('submission_root_uuid'))
        assert len(items) == 2
        assert items[0].action_id == parent.action_id
        assert items[0].question_xpath == parent.question_xpath
        assert items[0].hash == SubsequenceBulkAction.make_params_hash(parent.params)
        assert items[0].status == BulkActionItemStatus.PENDING
        assert items[1].hash == items[0].hash

    def test_create_with_items_persists_auto_accept(self):
        parent = SubsequenceBulkAction.create_with_items(
            asset=self.asset,
            action_id='automatic_google_transcription',
            question_xpath='q1',
            params={'language': 'en', 'locale': 'en-US'},
            created_by=self.owner.username,
            submission_root_uuids=['uuid-1'],
            auto_accept=True,
        )

        parent.refresh_from_db()
        assert parent.auto_accept is True

    def test_parent_status_in_progress_propagates_only_pending_items(self):
        parent = SubsequenceBulkAction.objects.create(
            asset=self.asset,
            action_id='automatic_google_transcription',
            question_xpath='q1',
            params={'language': 'en'},
            created_by=self.owner.username,
            status=BulkActionStatus.PENDING,
        )
        params_hash = parent.make_params_hash(parent.params)
        pending = SubsequenceBulkActionItem.objects.create(
            parent=parent,
            submission_root_uuid='uuid-1',
            action_id=parent.action_id,
            question_xpath=parent.question_xpath,
            status=BulkActionItemStatus.PENDING,
            hash=params_hash,
        )
        complete = SubsequenceBulkActionItem.objects.create(
            parent=parent,
            submission_root_uuid='uuid-2',
            action_id=parent.action_id,
            question_xpath=parent.question_xpath,
            status=BulkActionItemStatus.COMPLETE,
            hash=params_hash,
        )

        parent.status = BulkActionStatus.IN_PROGRESS
        parent.save()

        pending.refresh_from_db()
        complete.refresh_from_db()
        assert pending.status == BulkActionItemStatus.IN_PROGRESS
        assert complete.status == BulkActionItemStatus.COMPLETE

    def test_parent_status_cancelled_preserves_terminal_items(self):
        parent = SubsequenceBulkAction.objects.create(
            asset=self.asset,
            action_id='automatic_google_translation',
            question_xpath='q1',
            params={'language': 'fr'},
            created_by=self.owner.username,
            status=BulkActionStatus.PENDING,
        )
        params_hash = parent.make_params_hash(parent.params)
        pending = SubsequenceBulkActionItem.objects.create(
            parent=parent,
            submission_root_uuid='uuid-1',
            action_id=parent.action_id,
            question_xpath=parent.question_xpath,
            status=BulkActionItemStatus.PENDING,
            hash=params_hash,
        )
        in_progress = SubsequenceBulkActionItem.objects.create(
            parent=parent,
            submission_root_uuid='uuid-2',
            action_id=parent.action_id,
            question_xpath=parent.question_xpath,
            status=BulkActionItemStatus.IN_PROGRESS,
            hash=params_hash,
        )
        failed = SubsequenceBulkActionItem.objects.create(
            parent=parent,
            submission_root_uuid='uuid-3',
            action_id=parent.action_id,
            question_xpath=parent.question_xpath,
            status=BulkActionItemStatus.FAILED,
            hash=params_hash,
        )

        parent.status = BulkActionStatus.CANCELLED
        parent.save()

        pending.refresh_from_db()
        in_progress.refresh_from_db()
        failed.refresh_from_db()
        assert pending.status == BulkActionItemStatus.CANCELLED
        assert in_progress.status == BulkActionItemStatus.CANCELLED
        assert failed.status == BulkActionItemStatus.FAILED

    def test_create_with_items_raises_error_on_empty_submissions(self):
        with pytest.raises(ValueError, match='at least one submission'):
            SubsequenceBulkAction.create_with_items(
                asset=self.asset,
                action_id='automatic_google_transcription',
                question_xpath='q1',
                params={'language': 'en'},
                created_by=self.owner.username,
                submission_root_uuids=[],
            )

    def test_save_with_update_fields_excluding_status_does_not_propagate(self):
        """
        Test that changing status in memory but excluding it from update_fields
        does not cause inconsistent propagation to children
        """
        parent = SubsequenceBulkAction.objects.create(
            asset=self.asset,
            action_id='automatic_google_transcription',
            question_xpath='q1',
            params={'language': 'en'},
            created_by=self.owner.username,
            status=BulkActionStatus.PENDING,
        )
        params_hash = parent.make_params_hash(parent.params)
        item = SubsequenceBulkActionItem.objects.create(
            parent=parent,
            submission_root_uuid='uuid-1',
            action_id=parent.action_id,
            question_xpath=parent.question_xpath,
            status=BulkActionItemStatus.PENDING,
            hash=params_hash,
        )

        parent.status = BulkActionStatus.IN_PROGRESS
        parent.save(update_fields=['params'])

        parent.refresh_from_db()
        item.refresh_from_db()
        assert parent.status == BulkActionItemStatus.PENDING
        assert item.status == BulkActionItemStatus.PENDING


class SubsequenceBulkActionConstraintTestCase(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username='carol',
            email='carol@example.com',
            password='password',
        )
        self.asset = Asset.objects.create(owner=self.owner, name='Constraint Asset')
        self.params = {'language': 'en'}
        self.params_hash = SubsequenceBulkAction.make_params_hash(self.params)

    def test_active_item_uniqueness_constraint_blocks_duplicates(self):
        parent = SubsequenceBulkAction.objects.create(
            asset=self.asset,
            action_id='automatic_google_transcription',
            question_xpath='q1',
            params=self.params,
            created_by=self.owner.username,
        )
        SubsequenceBulkActionItem.objects.create(
            parent=parent,
            submission_root_uuid='uuid-1',
            action_id=parent.action_id,
            question_xpath=parent.question_xpath,
            status=BulkActionItemStatus.PENDING,
            hash=self.params_hash,
        )

        with pytest.raises(IntegrityError):
            SubsequenceBulkActionItem.objects.create(
                parent=parent,
                submission_root_uuid='uuid-1',
                action_id=parent.action_id,
                question_xpath=parent.question_xpath,
                status=BulkActionItemStatus.IN_PROGRESS,
                hash=self.params_hash,
            )

    def test_atomic_create_with_items_rolls_back_parent_on_constraint_failure(self):
        existing_parent = SubsequenceBulkAction.objects.create(
            asset=self.asset,
            action_id='automatic_google_transcription',
            question_xpath='q1',
            params=self.params,
            created_by=self.owner.username,
        )
        SubsequenceBulkActionItem.objects.create(
            parent=existing_parent,
            submission_root_uuid='uuid-1',
            action_id=existing_parent.action_id,
            question_xpath=existing_parent.question_xpath,
            status=BulkActionItemStatus.PENDING,
            hash=self.params_hash,
        )

        previous_count = SubsequenceBulkAction.objects.count()
        with pytest.raises(IntegrityError):
            SubsequenceBulkAction.create_with_items(
                asset=self.asset,
                action_id='automatic_google_transcription',
                question_xpath='q1',
                params=self.params,
                created_by=self.owner.username,
                submission_root_uuids=['uuid-1', 'uuid-2'],
            )

        assert SubsequenceBulkAction.objects.count() == previous_count

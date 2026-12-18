import base64
import copy
import math
import os
import time
import uuid
from datetime import timedelta
from io import BytesIO
from unittest.mock import ANY, DEFAULT, call, patch

import jsonschema
import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError
from constance.test import override_config
from ddt import data, ddt, unpack
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from freezegun import freeze_time
from openai import OpenAIError
from PIL import Image
from rest_framework import status
from rest_framework.reverse import reverse

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.organizations.constants import UsageType
from kobo.apps.subsequences.actions import ManualQualAction
from kobo.apps.subsequences.actions.automatic_bedrock_qual import AutomaticBedrockQual
from kobo.apps.subsequences.actions.automatic_bedrock_qual_utils import (
    OSS120,
    ClaudeSonnet,
)
from kobo.apps.subsequences.constants import (
    QUESTION_TYPE_INTEGER,
    QUESTION_TYPE_SELECT_MULTIPLE,
    QUESTION_TYPE_SELECT_ONE,
    QUESTION_TYPE_TEXT,
    TEXT_SOURCE_TYPE,
    Action,
)
from kobo.apps.subsequences.exceptions import (
    AnalysisQuestionIncorrectlyConfigured,
    AnalysisQuestionNotFound,
    InvalidImageDimensions,
    InvalidImageFile,
    ManualQualNotFound,
)
from kobo.apps.subsequences.models import QuestionAdvancedFeature
from kobo.apps.subsequences.prompts import (
    IMAGE_SOURCE_PROMPTS_BY_QUESTION_TYPE,
    PROMPTS_BY_QUESTION_TYPE,
    InvalidResponseFromLLMException,
    analysis_question_placeholder,
    choices_list_placeholder,
    example_format_placeholder,
    hint_placeholder,
    num_choice_placeholder,
    response_placeholder,
)
from kobo.apps.subsequences.tests.constants import (
    BEDROCK_CHOICE_APATHY_UUID,
    BEDROCK_CHOICE_EMPATHY_UUID,
    BEDROCK_CHOICE_NO_UUID,
    BEDROCK_CHOICE_YES_UUID,
    BEDROCK_QUAL_INTEGER_UUID,
    BEDROCK_QUAL_SELECT_MULTIPLE_UUID,
    BEDROCK_QUAL_SELECT_ONE_UUID,
    BEDROCK_QUAL_TEXT_UUID,
    BEDROCK_VALIDATION_MAIN_UUID,
    FIXTURE_AUTOMATIC_QUAL_IMAGE_TEXT_UUID,
)
from kobo.apps.subsequences.tests.utils import MockMantleClient, MockRuntimeClient
from kobo.apps.subsequences.throttling import AutomaticQARateThrottle
from kobo.apps.trackers.models import NLPUsageCounter
from kpi.constants import PERM_CHANGE_SUBMISSIONS, PERM_VIEW_SUBMISSIONS
from kpi.exceptions import AttachmentNotFoundException, UsageLimitExceededException
from kpi.models import Asset
from kpi.tests.base_test_case import BaseTestCase

valid_external_data = []


def easy_choice_format(choices):
    formatted_choices = []
    for choice in choices:
        formatted = choice['label']
        if hint := choice.get('hint'):
            formatted = f'{formatted} ({hint})'
        formatted_choices.append(formatted)
    return ','.join(formatted_choices)


@ddt
class BaseAutomaticBedrockQualTestCase(BaseTestCase):
    fixtures = ['test_data', 'asset_with_settings_and_qa']

    def setUp(self):
        self.asset = Asset.objects.get(uid='aNp9yMt4zKpUtTeZUnozYG')
        self.feature = QuestionAdvancedFeature.objects.get(
            asset=self.asset,
            action=Action.AUTOMATIC_BEDROCK_QUAL,
            question_xpath='q1',
        )
        self.action = self.feature.to_action()
        self.image_feature = QuestionAdvancedFeature.objects.get(
            asset=self.asset,
            action=Action.AUTOMATIC_BEDROCK_QUAL,
            question_xpath='settings_fixture_image',
        )
        self.image_action = self.image_feature.to_action()
        mock_clients = {
            'mantle': MockMantleClient(text='LLM Text'),
            'runtime': MockRuntimeClient(text='LLM Text'),
        }
        patched_clients = patch.object(
            AutomaticBedrockQual,
            'get_clients_for_models',
            return_value=mock_clients,
        )
        patched_clients.start()
        self.addCleanup(patched_clients.stop)

    def _add_submission(self, include_image=False):
        # add a submission
        u = self.asset.owner
        self.client.force_login(u)
        self.asset.save()
        self.asset.deploy(backend='mock', active=True)
        uuid_ = uuid.uuid4()
        submission_uuid = str(uuid_)
        submission_data = {
            'q1': 'answer',
            '_uuid': submission_uuid,
            '_submitted_by': 'someuser',
        }
        if include_image:
            submission_data['settings_fixture_image'] = 'IMG_4266-11_38_22.jpg'
            submission_data['_attachments'] = [
                {
                    'id': 1,
                    'filename': 'IMG_4266-11_38_22.jpg',
                    'mimetype': 'image/jpeg',
                    'question_xpath': 'settings_fixture_image',
                },
            ]

        self.asset.deployment.mock_submissions([submission_data])
        return submission_uuid

    def _add_manual_transcription(self, submission_uuid) -> dict:
        supplement_details_url = reverse(
            'api_v2:submission-supplement',
            args=[self.asset.uid, submission_uuid],
        )

        payload = {
            '_version': '20250820',
            'q1': {
                Action.MANUAL_TRANSCRIPTION: {
                    'language': 'en',
                    'value': 'This is a transcript.',
                },
            },
        }
        response = self.client.patch(
            supplement_details_url, data=payload, format='json'
        )
        transcript = response.data['q1'][Action.MANUAL_TRANSCRIPTION]['_versions'][0]
        return transcript


@ddt
class TestBedrockAutomaticBedrockQual(BaseAutomaticBedrockQualTestCase):

    @data(
        # uuid, extra, should pass
        (BEDROCK_VALIDATION_MAIN_UUID, False, True),
        ('notAUuid?!@#$', False, False),
        (BEDROCK_VALIDATION_MAIN_UUID, True, False),
    )
    @unpack
    def test_valid_params(self, q_uuid, add_extra_prop, should_pass):
        param = {'uuid': q_uuid}
        if add_extra_prop:
            param['something'] = 'else'
        if should_pass:
            AutomaticBedrockQual.validate_params([param])
        else:
            with pytest.raises(jsonschema.exceptions.ValidationError):
                AutomaticBedrockQual.validate_params([param])

    def test_create_action_fails_if_no_manual_qual(self):
        QuestionAdvancedFeature.objects.get(
            action=Action.MANUAL_QUAL, question_xpath='q1', asset=self.asset
        ).delete()
        with pytest.raises(ManualQualNotFound):
            feature = QuestionAdvancedFeature.objects.get(
                asset=self.asset,
                action=Action.AUTOMATIC_BEDROCK_QUAL,
                question_xpath='q1',
            )
            feature.to_action()

    def test_update_params(self):
        current_params = [copy.deepcopy(param) for param in self.action.params]
        new_uuid = str(uuid.uuid4())
        self.action.update_params(
            [{'uuid': BEDROCK_QUAL_TEXT_UUID}, {'uuid': new_uuid}]
        )
        assert self.action.params == [*current_params, {'uuid': new_uuid}]

    def test_valid_user_data(self):
        for param in self.action.get_question_params():
            if param['type'] == 'qualNote':
                continue
            uuid_ = param['uuid']
            self.action.validate_data({'uuid': uuid_})
            self.action.validate_data({'uuid': uuid_, 'verified': True})

    def test_invalid_user_data_no_uuid(self):
        with pytest.raises(jsonschema.exceptions.ValidationError):
            self.action.validate_data({})

    def test_invalid_user_data_extra_field(self):
        with pytest.raises(jsonschema.exceptions.ValidationError):
            self.action.validate_data(
                {'uuid': BEDROCK_QUAL_TEXT_UUID, 'other': 'stuff'}
            )

    def test_invalid_user_data_type_note(self):
        with pytest.raises(jsonschema.exceptions.ValidationError):
            self.action.validate_data({'uuid': 'uuid-qual-note'})

    # uuid, value, status, error, good
    @data(
        (BEDROCK_QUAL_TEXT_UUID, 'Hi', 'complete', None, True),
        (BEDROCK_QUAL_TEXT_UUID, '', 'complete', None, True),
        (BEDROCK_QUAL_TEXT_UUID, None, 'complete', None, False),
        (BEDROCK_QUAL_TEXT_UUID, None, 'failed', 'error', True),
        (BEDROCK_QUAL_TEXT_UUID, None, 'failed', None, False),
        (BEDROCK_QUAL_TEXT_UUID, 'Hi', 'failed', 'error', False),
        (BEDROCK_QUAL_INTEGER_UUID, 1, 'complete', None, True),
        (BEDROCK_QUAL_INTEGER_UUID, 0, 'complete', None, True),
        (BEDROCK_QUAL_INTEGER_UUID, None, 'failed', 'error', True),
        (BEDROCK_QUAL_INTEGER_UUID, 1, 'failed', 'error', False),
        (
            BEDROCK_QUAL_SELECT_ONE_UUID,
            BEDROCK_CHOICE_YES_UUID,
            'complete',
            None,
            True,
        ),
        (BEDROCK_QUAL_SELECT_ONE_UUID, '', 'complete', None, True),
        (BEDROCK_QUAL_SELECT_ONE_UUID, None, 'complete', None, False),
        (BEDROCK_QUAL_SELECT_ONE_UUID, 'uuid-bad', 'complete', None, False),
        (BEDROCK_QUAL_SELECT_ONE_UUID, None, 'failed', 'error', True),
        (
            BEDROCK_QUAL_SELECT_ONE_UUID,
            BEDROCK_CHOICE_NO_UUID,
            'failed',
            'error',
            False,
        ),
        (
            BEDROCK_QUAL_SELECT_MULTIPLE_UUID,
            [BEDROCK_CHOICE_EMPATHY_UUID],
            'complete',
            None,
            True,
        ),
        (BEDROCK_QUAL_SELECT_MULTIPLE_UUID, [], 'complete', None, True),
        (BEDROCK_QUAL_SELECT_MULTIPLE_UUID, None, 'complete', None, False),
        (BEDROCK_QUAL_SELECT_MULTIPLE_UUID, ['uuid-bad'], 'complete', None, False),
        (BEDROCK_QUAL_SELECT_MULTIPLE_UUID, None, 'failed', 'error', True),
        (
            BEDROCK_QUAL_SELECT_MULTIPLE_UUID,
            [BEDROCK_CHOICE_APATHY_UUID],
            'failed',
            'error',
            False,
        ),
    )
    @unpack
    def test_valid_external_data(self, uuid, value, status, error, accept):
        data = {'uuid': uuid, 'status': status}
        if value is not None:
            data['value'] = value
        if error:
            data['error'] = error
        if accept:
            self.action.validate_external_data(data)
        else:
            with pytest.raises(jsonschema.exceptions.ValidationError):
                self.action.validate_external_data(data)

    def test_update_supplement_api(self):
        sub_uuid = self._add_submission()
        transcript_dict = self._add_manual_transcription(sub_uuid)
        supplement_details_url = reverse(
            'api_v2:submission-supplement',
            args=[self.asset.uid, sub_uuid],
        )

        payload = {
            '_version': '20250820',
            'q1': {
                Action.AUTOMATIC_BEDROCK_QUAL: {
                    'uuid': BEDROCK_QUAL_TEXT_UUID,
                },
            },
        }

        response = self.client.patch(
            supplement_details_url, data=payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK
        transcript_uuid = transcript_dict['_uuid']
        version = response.data['q1'][Action.AUTOMATIC_BEDROCK_QUAL][
            BEDROCK_QUAL_TEXT_UUID
        ]['_versions'][0]
        version_data = version['_data']
        assert version_data['value'] == 'LLM Text'
        assert version_data['status'] == 'complete'
        assert version['_dependency']['_uuid'] == transcript_uuid
        assert version['_dependency']['_actionId'] == Action.MANUAL_TRANSCRIPTION
        assert 'verified' in version
        assert not version['verified']
        assert version.get('_dateVerified') is None

    def test_update_supplement_api_with_image(self):
        sub_uuid = self._add_submission(include_image=True)
        supplement_details_url = reverse(
            'api_v2:submission-supplement',
            args=[self.asset.uid, sub_uuid],
        )

        payload = {
            '_version': '20250820',
            'settings_fixture_image': {
                Action.AUTOMATIC_BEDROCK_QUAL: {
                    'uuid': FIXTURE_AUTOMATIC_QUAL_IMAGE_TEXT_UUID,
                },
            },
        }
        response = self.client.patch(
            supplement_details_url, data=payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK
        version = response.data['settings_fixture_image'][
            Action.AUTOMATIC_BEDROCK_QUAL
        ][FIXTURE_AUTOMATIC_QUAL_IMAGE_TEXT_UUID]['_versions'][0]
        version_data = version['_data']
        assert version_data['value'] == 'LLM Text'
        assert version_data['status'] == 'complete'
        assert 'verified' in version
        assert not version['verified']
        assert version.get('_dateVerified') is None

    def test_transform_data_filters_out_failed_versions(self):
        today = timezone.now()
        yesterday = today - timedelta(days=1)
        action_data = {
            BEDROCK_QUAL_TEXT_UUID: {
                '_versions': [
                    {
                        '_data': {
                            'uuid': BEDROCK_QUAL_TEXT_UUID,
                            'status': 'failed',
                            'error': 'Something went wrong',
                        },
                        '_dateCreated': today.isoformat(),
                        '_uuid': 'v2',
                        'verified': False,
                    },
                    {
                        '_data': {
                            'uuid': BEDROCK_QUAL_TEXT_UUID,
                            'value': 'Initial note',
                        },
                        '_dateCreated': yesterday.isoformat(),
                        '_dateAccepted': yesterday.isoformat(),
                        '_uuid': 'v1',
                        'verified': False,
                    },
                ],
                '_dateCreated': yesterday.isoformat(),
                '_dateModified': today.isoformat(),
            }
        }

        output = self.action.transform_data_for_output(action_data)
        assert len(output.keys()) == 1

        text_item = output.get(('qual', BEDROCK_QUAL_TEXT_UUID))
        # take the initial note because the most recent request to overwrite failed
        assert text_item['value'] == 'Initial note'
        assert 'error' not in text_item

    def test_text_source_reads_answer_from_submission(self):
        # Configure q1 as a `text` survey question so the qual action treats the
        # submission answer as its source instead of requiring a transcript.
        self.action.asset.content = {'survey': [{'type': 'text', 'name': 'q1'}]}
        submission_uuid = str(uuid.uuid4())
        raw_answer = 'The respondent felt very hopeful about the future.'
        submission = {
            'meta/rootUuid': f'uuid:{submission_uuid}',
            '_uuid': submission_uuid,
            'q1': raw_answer,
        }
        action_data = {'uuid': BEDROCK_QUAL_TEXT_UUID}

        # No TranscriptionNotFound is raised even though there is no transcript
        result = self.action.revise_data(submission, {}, action_data)

        version = result[BEDROCK_QUAL_TEXT_UUID]['_versions'][0]
        assert version['_data']['status'] == 'complete'
        assert version['_data']['value'] == 'LLM Text'
        # Dependency points at the submission itself, not a transcript
        assert version['_dependency'] == {
            '_actionId': 'submission',
            '_uuid': submission_uuid,
        }
        # The prompt is built from the raw submission answer
        prompt = self.action.generate_llm_text_prompt(
            {
                'uuid': BEDROCK_QUAL_TEXT_UUID,
                '_dependency': {
                    '_actionId': 'submission',
                    '_question_type': TEXT_SOURCE_TYPE,
                },
            },
            submission,
        )
        assert raw_answer in prompt


@ddt
@patch(
    'kobo.apps.subsequences.actions.automatic_bedrock_qual.format_choices',
    easy_choice_format,
)
class TestAutomaticBedrockQualExternalProcess(BaseAutomaticBedrockQualTestCase):

    def setUp(self):
        super().setUp()
        self.submission_uuid = self._add_submission()
        self.transcript_dict = self._add_manual_transcription(self.submission_uuid)

    def _dependency_dict_from_transcript_dict(self):
        return {
            '_uuid': self.transcript_dict['_uuid'],
            'value': self.transcript_dict['_data']['value'],
            'language': self.transcript_dict['_data']['language'],
            '_actionId': Action.MANUAL_TRANSCRIPTION,
        }

    def _get_question(self, uuid):
        question = [q for q in self.action.get_question_params() if q['uuid'] == uuid]
        return question[0]

    def _get_question_text_by_uuid(self, uuid):
        question = self._get_question(uuid)
        return question['labels']['_default']

    @data(BEDROCK_QUAL_TEXT_UUID, BEDROCK_QUAL_INTEGER_UUID)
    def test_generate_llm_text_prompt_without_choices(self, qa_question_uuid):
        mock_templates_by_type = {
            QUESTION_TYPE_INTEGER: f'{BEDROCK_QUAL_INTEGER_UUID} '
            f'transcript: {response_placeholder},'
            f' qa question: {analysis_question_placeholder}',
            QUESTION_TYPE_TEXT: f'{BEDROCK_QUAL_TEXT_UUID} '
            f'transcript: {response_placeholder},'
            f' qa question: {analysis_question_placeholder}',
        }
        transcript_text = self.transcript_dict['_data']['value']
        action_data = {
            'uuid': qa_question_uuid,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with patch.dict(PROMPTS_BY_QUESTION_TYPE, mock_templates_by_type):
            prompt = self.action.generate_llm_text_prompt(action_data, {})
        question_text = self._get_question_text_by_uuid(qa_question_uuid)
        expected = (
            f'{qa_question_uuid} transcript: {transcript_text},'
            f' qa question: {question_text}'
        )
        assert prompt == expected

    @data(BEDROCK_QUAL_SELECT_ONE_UUID, BEDROCK_QUAL_SELECT_MULTIPLE_UUID)
    def test_generate_llm_text_prompt_with_choices(self, qa_question_uuid):
        mock_templates_by_type = {
            QUESTION_TYPE_SELECT_ONE: f'{BEDROCK_QUAL_SELECT_ONE_UUID}'
            f' transcript: {response_placeholder},'
            f' qa question: {analysis_question_placeholder},'
            f' choices: {choices_list_placeholder},'
            f' count: {num_choice_placeholder},'
            f' format: {example_format_placeholder}',
            QUESTION_TYPE_SELECT_MULTIPLE: f'{BEDROCK_QUAL_SELECT_MULTIPLE_UUID}'
            f' transcript: {response_placeholder},'
            f' qa question: {analysis_question_placeholder},'
            f' choices: {choices_list_placeholder},'
            f' count: {num_choice_placeholder},'
            f' format: {example_format_placeholder}',
        }
        transcript_text = self.transcript_dict['_data']['value']
        action_data = {
            'uuid': qa_question_uuid,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        question = self._get_question(qa_question_uuid)
        question_text = self._get_question_text_by_uuid(qa_question_uuid)
        qa_choices = question['choices']
        choices_labels = [choice['labels']['_default'] for choice in qa_choices]
        choice_count = len(qa_choices)
        with patch.dict(PROMPTS_BY_QUESTION_TYPE, mock_templates_by_type):
            with patch(
                'kobo.apps.subsequences.actions.automatic_bedrock_qual.get_example_format',  # noqa: E501
                return_value='example format string',
            ):
                prompt = self.action.generate_llm_text_prompt(action_data, {})
        expected_choices_string = ','.join(choices_labels)
        assert prompt == (
            f'{qa_question_uuid} transcript: {transcript_text},'
            f' qa question: {question_text},'
            f' choices: {expected_choices_string},'
            f' count: {choice_count},'
            f' format: example format string'
        )

    def test_generate_llm_text_prompt_with_hints(self):
        manual = QuestionAdvancedFeature.objects.get(
            action='manual_qual', asset=self.asset, question_xpath='q1'
        )
        select_one_question = self._get_question(BEDROCK_QUAL_SELECT_ONE_UUID)
        select_one_question['hint'] = {'labels': {'_default': 'question hint'}}
        select_one_question['choices'][0]['hint'] = {
            'labels': {'_default': 'choice hint'}
        }
        choice_text = select_one_question['choices'][0]['labels']['_default']
        # just take the first choice (which now has a hint)
        select_one_question['choices'] = select_one_question['choices'][:-1]
        question_text = self._get_question_text_by_uuid(BEDROCK_QUAL_SELECT_ONE_UUID)

        manual.params = [select_one_question]
        manual.save(update_fields=['params'])
        action_data = {
            'uuid': BEDROCK_QUAL_SELECT_ONE_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }

        template = (
            f'question: {analysis_question_placeholder}{hint_placeholder},'
            f' choices: {choices_list_placeholder}'
        )
        with patch.dict(PROMPTS_BY_QUESTION_TYPE, {QUESTION_TYPE_SELECT_ONE: template}):
            with patch(
                'kobo.apps.subsequences.actions.automatic_bedrock_qual.format_hint',
                lambda hint: f'({hint})',
            ):
                prompt = self.action.generate_llm_text_prompt(action_data, {})

        assert prompt == (
            f'question: {question_text} (question hint), '
            f'choices: {choice_text} (choice hint)'
        )

    def test_generate_llm_text_prompt_escapes_xml(self):
        manual_qual = QuestionAdvancedFeature.objects.get(
            asset=self.asset, question_xpath='q1', action=Action.MANUAL_QUAL
        )
        manual_qual.params = [
            {
                'uuid': BEDROCK_QUAL_SELECT_ONE_UUID,
                'labels': {'_default': '<xml>question</xml>'},
                'hint': {'labels': {'_default': '<xml>hint</xml>'}},
                'type': 'qualSelectOne',
                'choices': [
                    {
                        'labels': {'_default': '<xml>choice</xml>'},
                        'uuid': BEDROCK_CHOICE_NO_UUID,
                        'hint': {'labels': {'_default': '<xml>choice hint</xml>'}},
                    }
                ],
            }
        ]
        manual_qual.save(update_fields=['params'])
        action = self.feature.to_action()
        template = (
            f'transcript: {response_placeholder}'
            f'question: {analysis_question_placeholder}{hint_placeholder},'
            f' choices: {choices_list_placeholder}'
        )
        action_data = {
            'uuid': BEDROCK_QUAL_SELECT_ONE_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        action_data['_dependency']['value'] = '<xml>transcript</xml>'

        with patch.dict(PROMPTS_BY_QUESTION_TYPE, {QUESTION_TYPE_SELECT_ONE: template}):
            with patch(
                'kobo.apps.subsequences.actions.automatic_bedrock_qual.format_hint',
                lambda hint: f'({hint})',
            ):
                prompt = action.generate_llm_text_prompt(action_data, {})
        assert prompt == (
            'transcript: &lt;xml&gt;transcript&lt;/xml&gt;'
            'question: &lt;xml&gt;question&lt;/xml&gt; (&lt;xml&gt;hint&lt;/xml&gt;), '
            'choices: &lt;xml&gt;choice&lt;/xml&gt;'
            ' (&lt;xml&gt;choice hint&lt;/xml&gt;)'
        )

    def test_generate_prompt_fails_if_no_manual_question(self):
        random_uuid = str(uuid.uuid4())
        self.action.params = [{'uuid': random_uuid}]
        action_data = {
            'uuid': random_uuid,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with pytest.raises(AnalysisQuestionNotFound):
            self.action.generate_llm_text_prompt(action_data, {})

    def test_generate_prompt_fails_if_no_visible_choices(self):
        # regression test. this really shouldn't happen if we're validating schemas
        # properly
        queryset = QuestionAdvancedFeature.objects.filter(
            asset=self.asset, question_xpath='q1', action=Action.MANUAL_QUAL
        )
        # use update to bypass schema validation
        queryset.update(
            params=[
                {
                    'type': 'qualSelectMultiple',
                    'uuid': 'b1f8c6a9-2d4e-4a73-8c5f-9e0b6d1a2374',
                    'labels': {'_default': 'What themes were present in the story?'},
                    'choices': [
                        {
                            'uuid': 'c4a9e2d1-7b6f-4a83-9d5e-1f8c3b2a0647',
                            'labels': {'_default': 'Empathy'},
                            'options': {'deleted': True},
                        },
                        {
                            'uuid': 'c4a9e2d1-7b6f-4a83-9d5e-1f8c3b2a0647',
                            'labels': {'_default': 'Apathy'},
                            'options': {'deleted': True},
                        },
                    ],
                }
            ]
        )
        # need to reload the action to pick up the new params for _dependencies
        action = QuestionAdvancedFeature.objects.get(
            asset=self.asset,
            action=Action.AUTOMATIC_BEDROCK_QUAL,
            question_xpath='q1',
        ).to_action()
        action_data = {
            'uuid': 'b1f8c6a9-2d4e-4a73-8c5f-9e0b6d1a2374',
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with pytest.raises(AnalysisQuestionIncorrectlyConfigured):
            action.generate_llm_text_prompt(action_data, {})

    def test_generate_image_request_data(self):
        mock_templates_by_type = {
            QUESTION_TYPE_TEXT: 'prompt',
        }

        submission_uuid = self._add_submission(include_image=True)
        submission = self.asset.deployment.get_submissions(
            user=self.asset.owner, query={'_uuid': submission_uuid}
        )[0]

        action_data = {
            'uuid': FIXTURE_AUTOMATIC_QUAL_IMAGE_TEXT_UUID,
            '_dependency': {'_question_type': 'image'},
        }
        with patch.dict(IMAGE_SOURCE_PROMPTS_BY_QUESTION_TYPE, mock_templates_by_type):
            with patch(
                'kobo.apps.subsequences.actions.automatic_bedrock_qual.base64.b64encode',  # noqa: E501
                return_value=b'123',
            ):
                request = self.image_action.construct_external_request(
                    action_data, submission
                )
        request_content = request['content']
        assert request_content[0] == {'type': 'input_text', 'text': 'prompt'}
        assert request_content[1]['type'] == 'input_image'
        assert request_content[1]['image_url'] == 'data:image/jpeg;base64,123'

    def test_generate_image_request_data_image_response_missing(self):
        submission = {
            '__version__': self.asset.latest_deployed_version.uid,
            '_uuid': str(uuid.uuid4()),
            '_submitted_by': 'someuser',
        }
        self.asset.deployment.mock_submissions([submission])
        action_data = {
            'uuid': FIXTURE_AUTOMATIC_QUAL_IMAGE_TEXT_UUID,
            '_dependency': {'_question_type': 'image'},
        }
        with self.assertRaises(AttachmentNotFoundException):
            self.image_action.construct_external_request(action_data, submission)

    def test_generate_image_request_data_image_file_missing(self):
        submission = {
            '__version__': self.asset.latest_deployed_version.uid,
            'settings_fixture_image': 'IMG_4266-11_38_22.jpg',
            '_uuid': str(uuid.uuid4()),
            '_attachments': [
                {
                    'id': 1,
                    'filename': 'IMG_4266-11_38_22.jpg',
                    'mimetype': 'image/jpeg',
                    'question_xpath': 'settings_fixture_image',
                },
            ],
            '_submitted_by': 'someuser',
        }
        self.asset.deployment.mock_submissions([submission])
        submission = self.asset.deployment.get_submissions(
            user=self.asset.owner, query={'_id': submission['_id']}
        )[0]
        attachment = self.asset.deployment.get_attachment(
            submission_id_or_uuid=submission['_id'],
            user=User.objects.get(username='someuser'),
            xpath='settings_fixture_image',
        )
        attachment.media_file.delete()

        action_data = {
            'uuid': FIXTURE_AUTOMATIC_QUAL_IMAGE_TEXT_UUID,
            '_dependency': {'_question_type': 'image'},
        }
        with self.assertRaises(AttachmentNotFoundException):
            self.image_action.construct_external_request(action_data, submission)

    @data(
        # question uuid, parsing method name
        (BEDROCK_QUAL_TEXT_UUID, 'parse_text_response'),
        (BEDROCK_QUAL_SELECT_ONE_UUID, 'parse_choices_response'),
        (BEDROCK_QUAL_SELECT_MULTIPLE_UUID, 'parse_choices_response'),
        (BEDROCK_QUAL_INTEGER_UUID, 'parse_integer_response'),
    )
    @unpack
    def test_parsing_errors_from_external_process(self, question_uuid, method_to_patch):
        action_data = {
            'uuid': question_uuid,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with patch(
            f'kobo.apps.subsequences.actions.automatic_bedrock_qual.{method_to_patch}',
            side_effect=InvalidResponseFromLLMException('Cannot parse'),
        ):
            return_value = self.action.run_external_process(
                {}, {}, action_data=action_data
            )
        assert return_value.get('status') == 'failed'
        assert return_value.get('error') == 'Cannot parse'

    def test_client_error_from_external_process(self):
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }

        mock_clients = {
            'runtime': MockRuntimeClient(
                error=ClientError({'Error': {'Message': 'Bad'}}, '')
            )
        }

        # mock error on invoke
        with patch.object(
            self.action,
            'get_clients_for_models',
            return_value=mock_clients,
        ):
            return_value = self.action.run_external_process(
                {}, {}, action_data=action_data
            )
        assert return_value.get('status') == 'failed'
        # ClientError adds a bunch of text to the error message, just make sure the
        # original message is there
        assert 'Bad' in return_value.get('error')

    def test_run_external_process_only_passes_visible_choices(self):
        mock_templates_by_type = {
            QUESTION_TYPE_SELECT_MULTIPLE: f'choices: {choices_list_placeholder}'
            f' count: {num_choice_placeholder}',
        }
        action_data = {
            'uuid': BEDROCK_QUAL_SELECT_MULTIPLE_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        action_params = self.action._action_dependencies['params'][ManualQualAction.ID]
        action_params[1]['choices'][0]['options'] = {'deleted': True}

        with patch.dict(PROMPTS_BY_QUESTION_TYPE, mock_templates_by_type):
            with patch(
                'kobo.apps.subsequences.actions.automatic_bedrock_qual.format_choices',
                lambda choices: ','.join([choice['label'] for choice in choices]),
            ):
                prompt = self.action.generate_llm_text_prompt(action_data, {})
        assert prompt == 'choices: Apathy count: 1'

    def test_run_external_process_does_not_call_default_if_primary_succeeds(self):
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with patch.object(
            self.action, 'get_response_from_llm', return_value='response'
        ) as patched_get_response_from_llm:
            self.action.run_external_process({}, {}, action_data=action_data)
        patched_get_response_from_llm.assert_called_once_with(ANY, ANY, OSS120)

    @data(InvalidResponseFromLLMException, ClientError)
    def test_run_external_process_calls_default_if_primary_fails(self, error_class):
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        if error_class == InvalidResponseFromLLMException:
            args = ['Bad']
        else:
            args = [{}, '']
        with patch.object(
            self.action, 'get_response_from_llm', return_value='response'
        ) as patched_get_response_from_llm:
            with patch(
                'kobo.apps.subsequences.actions.automatic_bedrock_qual.parse_text_response',  # noqa: E501
                # first call errors, second call succeeds
                side_effect=[
                    error_class(*args),
                    DEFAULT,
                ],
            ):
                self.action.run_external_process({}, {}, action_data=action_data)
        # make sure get_response_from_llm was called twice with
        # the two different models in the correct order
        patched_get_response_from_llm.assert_has_calls(
            [call(ANY, ANY, OSS120), call(ANY, ANY, ClaudeSonnet)], any_order=False
        )
        assert len(patched_get_response_from_llm.call_args) == 2

    @override_settings(STRIPE_ENABLED=False)
    def test_run_external_process_updates_llm_usage(self):
        """
        Test that counter gets updated even if STRIPE_ENABLED is False
        """
        today = timezone.now().date()
        current_counters = NLPUsageCounter.objects.filter(
            user=self.asset.owner, asset=self.asset, date=today
        )
        assert current_counters.count() == 0
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with patch.object(
            self.action, 'get_response_from_llm', return_value='response'
        ):
            self.action.run_external_process({}, {}, action_data=action_data)
        today = timezone.now().date()
        counter = NLPUsageCounter.objects.get(
            user=self.asset.owner, asset=self.asset, date=today
        )
        assert counter.counters['bedrock_llm_requests'] == 1

    def test_llm_usage_not_updated_if_client_creation_fails(self):
        """
        Test that counter gets updated even if STRIPE_ENABLED is False
        """
        today = timezone.now().date()
        current_counters = NLPUsageCounter.objects.filter(
            user=self.asset.owner, asset=self.asset, date=today
        )
        assert current_counters.count() == 0
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with patch.object(
            self.action, 'get_clients_for_models', side_effect=OpenAIError
        ):
            self.action.run_external_process({}, {}, action_data=action_data)
        today = timezone.now().date()
        current_counters = NLPUsageCounter.objects.filter(
            user=self.asset.owner, asset=self.asset, date=today
        )
        assert current_counters.count() == 0

    def test_error_when_llm_returns_none(self):
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }
        with patch.object(self.action, 'get_response_from_llm', return_value=None):
            result = self.action.run_external_process({}, {}, action_data=action_data)

        assert result.get('status') == 'failed'
        assert result.get('error') == 'LLM returned empty response'

    def test_timeout_primary_model_fallback_to_backup(self):
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }

        # Simulate a timeout error from the primary model
        timeout_error = ReadTimeoutError(
            endpoint_url='https://bedrock-runtime.aws.amazon.com',
            operation_name='invoke_model',
            message='Read timeout on endpoint URL: (ReadTimeoutError)'
        )

        with patch.object(
            self.action,
            'get_response_from_llm',
            side_effect=timeout_error,
        ) as patched_get_response_from_llm:
            result = self.action.run_external_process({}, {}, action_data=action_data)

        # Verify that the backup model was called after the timeout
        patched_get_response_from_llm.assert_has_calls(
            [call(ANY, ANY, OSS120), call(ANY, ANY, ClaudeSonnet)], any_order=False
        )

        # Verify it exited gracefully
        assert result.get('status') == 'failed'
        assert 'timeout' in result.get('error')

    def test_connect_timeout_primary_model_fallback_to_backup(self):
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': self._dependency_dict_from_transcript_dict(),
        }

        # Simulate a connect timeout error from the primary model
        timeout_error = ConnectTimeoutError(
            endpoint_url='https://bedrock-runtime.aws.amazon.com',
            error='Connect timeout on endpoint URL'
        )

        with patch.object(
            self.action,
            'get_response_from_llm',
            side_effect=timeout_error,
        ) as patched_get_response_from_llm:
            result = self.action.run_external_process({}, {}, action_data=action_data)

        # Verify that the backup model was called after the primary connection failed
        patched_get_response_from_llm.assert_has_calls(
            [call(ANY, ANY, OSS120), call(ANY, ANY, ClaudeSonnet)], any_order=False
        )

        #  Verify it exited gracefully
        assert result.get('status') == 'failed'
        assert 'Connect timeout' in result.get('error')


@ddt
class TestAutomaticBedrockQualForImages(BaseAutomaticBedrockQualTestCase):

    def setUp(self):
        super().setUp()
        self.asset.content = {
            'survey': [{'type': 'image', 'name': 'q1', 'label': 'q1'}]
        }
        self.asset.save()
        self.asset.deploy(backend='mock')
        submission = {
            '__version__': self.asset.latest_deployed_version.uid,
            'q1': 'yellow_rectangle.png',
            '_uuid': str(uuid.uuid4()),
            '_attachments': [
                {
                    'id': 1,
                    'filename': 'yellow_rectangle.png',
                    'mimetype': 'image/png',
                    'question_xpath': 'q1',
                },
            ],
            '_submitted_by': 'someuser',
        }
        self.asset.deployment.mock_submissions([submission])
        self.submission = self.asset.deployment.get_submissions(
            user=self.asset.owner, query={'_id': submission['_id']}
        )[0]

    def test_generate_image_request_data(self):
        mock_templates_by_type = {
            QUESTION_TYPE_TEXT: 'prompt',
        }

        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': {'_question_type': 'image'},
        }
        with patch.dict(IMAGE_SOURCE_PROMPTS_BY_QUESTION_TYPE, mock_templates_by_type):
            with patch(
                'kobo.apps.subsequences.actions.automatic_bedrock_qual.base64.b64encode',  # noqa: E501
                return_value=b'123',
            ):
                request = self.action.construct_external_request(
                    action_data, self.submission
                )

        request_content = request['content']
        assert request_content[0] == {'type': 'input_text', 'text': 'prompt'}
        assert request_content[1]['type'] == 'input_image'
        assert request_content[1]['image_url'] == 'data:image/jpeg;base64,123'

    def test_generate_image_request_data_image_response_missing(self):
        self.asset.content = {
            'survey': [{'type': 'image', 'name': 'q1', 'label': 'q1'}]
        }
        self.asset.save()
        self.asset.deploy(backend='mock')
        submission = {
            '__version__': self.asset.latest_deployed_version.uid,
            '_uuid': str(uuid.uuid4()),
            '_submitted_by': 'someuser',
        }
        self.asset.deployment.mock_submissions([submission])
        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': {'_question_type': 'image'},
        }
        with self.assertRaises(AttachmentNotFoundException):
            self.action.construct_external_request(action_data, submission)

    def test_generate_image_request_data_image_file_missing(self):
        attachment = self.asset.deployment.get_attachment(
            submission_id_or_uuid=self.submission['_id'],
            user=User.objects.get(username='someuser'),
            xpath='q1',
        )
        attachment.media_file.delete()

        action_data = {
            'uuid': BEDROCK_QUAL_TEXT_UUID,
            '_dependency': {'_question_type': 'image'},
        }
        with self.assertRaises(AttachmentNotFoundException):
            self.action.construct_external_request(action_data, self.submission)

    def test_resize_image(self):
        attachment = self.submission['_attachments'][0]
        original_file = os.path.join(
            settings.BASE_DIR, 'kpi', 'fixtures', 'attachments', 'yellow_rectangle.png'
        )
        with Image.open(original_file) as image:
            original_height, original_width = image.height, image.width
            original_pixel_count = image.height * image.width
        with patch(
            'kobo.apps.subsequences.actions.automatic_bedrock_qual.MAX_IMAGE_PIXELS',
            math.floor(original_pixel_count * 0.9),
        ):
            image_bytes = self.action.format_image_for_llm(attachment)
        reencoded = base64.b64decode(image_bytes)
        with Image.open(BytesIO(reencoded)) as new_image:
            new_height, new_width = new_image.height, new_image.width
        assert new_height < original_height
        assert new_width < original_width
        assert (original_height / original_width) == (new_height / new_width)

    def test_unscalable_image(self):
        attachment = self.submission['_attachments'][0]
        original_file = os.path.join(
            settings.BASE_DIR, 'kpi', 'fixtures', 'attachments', 'yellow_rectangle.png'
        )
        with Image.open(original_file) as image:
            # ensure a non-square image
            assert image.size[0] != image.size[1]
        with patch(
            'kobo.apps.subsequences.actions.automatic_bedrock_qual.MAX_IMAGE_PIXELS',
            1,  # non-square image cannot be resized to 1x1
        ):
            with self.assertRaises(InvalidImageDimensions):
                self.action.format_image_for_llm(attachment)

    @data('audio_conversion_test_clip.3gp', 'yellow_rectangle_truncated.png')
    def test_bad_image_file(self, image_filename):
        submission = {
            '__version__': self.asset.latest_deployed_version.uid,
            'q1': image_filename,
            '_uuid': str(uuid.uuid4()),
            '_attachments': [
                {
                    'id': 1,
                    'filename': image_filename,
                    # force an image mimetype
                    'mimetype': 'image/png',
                    'question_xpath': 'q1',
                },
            ],
            '_submitted_by': 'someuser',
        }
        self.asset.deployment.mock_submissions([submission])
        submission = self.asset.deployment.get_submissions(
            user=self.asset.owner, query={'_id': submission['_id']}
        )[0]
        action_data = {'uuid': BEDROCK_QUAL_TEXT_UUID}
        with self.assertRaises(InvalidImageFile):
            with self.assertRaises(AttachmentNotFoundException):
                self.action.revise_data(submission, {}, action_data)


@override_settings(CACHES={
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    }
})
class TestAutomaticQAThrottling(BaseAutomaticBedrockQualTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        # SimpleRateThrottle.timer is a direct reference to time.time captured
        # at import time. freeze_time patches time.time at the module level but
        # cannot reach this stored reference. We replace it with a lambda that
        # calls time.time() dynamically so freeze_time can take effect.
        patcher = patch.object(
            AutomaticQARateThrottle, 'timer', new=staticmethod(lambda: time.time())
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.submission_uuid = self._add_submission()
        self.transcript_dict = self._add_manual_transcription(self.submission_uuid)
        self.supplement_details_url = reverse(
            'api_v2:submission-supplement',
            args=[self.asset.uid, self.submission_uuid],
        )
        self.qa_payload = {
            '_version': '20250820',
            'q1': {
                Action.AUTOMATIC_BEDROCK_QUAL: {
                    'uuid': BEDROCK_QUAL_TEXT_UUID
                }
            }
        }

    @override_config(AUTOMATIC_QA_REQUESTS_PER_SECOND=5)
    @freeze_time('2026-03-16 12:00:00')
    def test_automatic_qa_throttles_after_limit(self):
        """
        Test that after a certain number of requests to trigger automatic QA,
        the user is throttled and receives a 429 response
        """

        # Simulate 5 successful requests
        for i in range(5):
            response = self.client.patch(
                self.supplement_details_url, data=self.qa_payload, format='json'
            )
            assert response.status_code == status.HTTP_200_OK

        # The 6th request should be throttled
        response = self.client.patch(
            self.supplement_details_url, data=self.qa_payload, format='json'
        )
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert 'detail' in response.data
        assert 'Request was throttled' in response.data['detail']

    @override_config(AUTOMATIC_QA_REQUESTS_PER_SECOND=5)
    @freeze_time('2026-03-16 12:00:00')
    def test_manual_actions_are_not_throttled(self):
        """
        Test that if a user makes requests that trigger manual actions,
        they are not throttled
        """
        payload = {
            '_version': '20250820',
            'q1': {
                Action.MANUAL_QUAL: {
                    'uuid': 'a94c2b17-5f6e-4d88-8b31-2e9a7c6f54d0',
                    'value': 10
                }
            }
        }

        for i in range(10):
            response = self.client.patch(
                self.supplement_details_url, data=payload, format='json'
            )
            assert response.status_code == status.HTTP_200_OK

    @override_config(AUTOMATIC_QA_REQUESTS_PER_SECOND=5)
    @freeze_time('2026-03-16 12:00:00')
    def test_throttling_is_per_user(self):
        """
        Test that if one user hits the automatic QA throttle, it does not affect
        other users
        """

        # Exhaust the limit for UserA
        for _ in range(5):
            self.client.patch(
                self.supplement_details_url, data=self.qa_payload, format='json'
            )

        # Verify UserA is throttled
        response = self.client.patch(
            self.supplement_details_url, data=self.qa_payload, format='json'
        )
        assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS

        # Create and log in as UserB
        user_b = User.objects.create_user(username='user_b', password='password')
        self.asset.assign_perm(user_b, PERM_VIEW_SUBMISSIONS)
        self.asset.assign_perm(user_b, PERM_CHANGE_SUBMISSIONS)
        self.client.force_login(user_b)

        # UserB should not be throttled even though UserA is throttled
        response = self.client.patch(
            self.supplement_details_url, data=self.qa_payload, format='json'
        )
        assert response.status_code == status.HTTP_200_OK


@ddt
class AutomaticBedrockQualLimitTestCase(BaseAutomaticBedrockQualTestCase):
    @override_config(USAGE_LIMIT_ENFORCEMENT=True)
    @data(
        ({'uuid': BEDROCK_QUAL_TEXT_UUID, 'verified': True}, False),
        ({'uuid': BEDROCK_QUAL_TEXT_UUID, 'verified': False}, False),

        # Requesting a new generation SHOULD raise exception
        ({'uuid': BEDROCK_QUAL_TEXT_UUID}, True),
    )
    @unpack
    def test_check_limit(self, action_data, should_raise):
        # Dynamically skip the enforcement assertion if Stripe is disabled,
        # this ensures the bypass paths are always tested locally
        if should_raise and not settings.STRIPE_ENABLED:
            pytest.skip('Stripe is not enabled')

        user = self.asset.owner
        with patch(
            'kobo.apps.stripe.utils.limit_enforcement.ServiceUsageCalculator',
        ) as patched_calculator:
            patched_calculator.return_value.get_usage_balances.return_value = {
                UsageType.LLM_REQUESTS: {'exceeded': True}
            }
            if should_raise:
                with pytest.raises(UsageLimitExceededException):
                    self.action.check_limits(user, action_data)
                # Explicitly verify the exception originated from superclass enforcement
                patched_calculator.return_value.get_usage_balances.assert_called_once()
            else:
                self.action.check_limits(user, action_data)
                patched_calculator.return_value.get_usage_balances.assert_not_called()

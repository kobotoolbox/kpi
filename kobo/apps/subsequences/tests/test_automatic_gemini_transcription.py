from unittest.mock import MagicMock, patch

from ..actions import (
    ACTION_IDS_TO_CLASSES,
    AUTOMATIC_TRANSCRIPTION_ACTION_IDS,
)
from ..actions.automatic_gemini_transcription import (
    AutomaticGeminiTranscriptionAction,
)
from ..actions.automatic_google_transcription import AutomaticGoogleTranscriptionAction
from ..constants import Action
from ..integrations.gemini.gemini_transcribe import GeminiTranscriptionService
from .constants import EMPTY_SUBMISSION, EMPTY_SUPPLEMENT

SERVICE_PATH = (
    'kobo.apps.subsequences.actions.automatic_gemini_transcription'
    '.GeminiTranscriptionService'
)


def test_action_is_registered():
    action_id = 'automatic_gemini_transcription'

    assert ACTION_IDS_TO_CLASSES[action_id] is AutomaticGeminiTranscriptionAction
    assert action_id in AUTOMATIC_TRANSCRIPTION_ACTION_IDS
    assert Action.AUTOMATIC_GEMINI_TRANSCRIPTION == action_id


def test_action_uses_the_gemini_service():
    action = AutomaticGeminiTranscriptionAction('q1', [{'language': 'fr'}])

    assert action.get_nlp_service_class() is GeminiTranscriptionService
    assert action.SERVICE_CODE == 'gemini'


def test_action_chunks_under_the_gemini_request_limit():
    params = [{'language': 'fr'}]
    gemini_action = AutomaticGeminiTranscriptionAction('q1', params)
    google_action = AutomaticGoogleTranscriptionAction('q1', params)

    # 15 minutes per request, minus a minute of margin
    assert gemini_action.chunk_hard_limit_seconds == 14 * 60
    assert (
        gemini_action.chunk_hard_limit_seconds < google_action.chunk_hard_limit_seconds
    )


def test_action_shares_the_schemas_of_automatic_transcription():
    params = [{'language': 'fr'}]
    gemini_action = AutomaticGeminiTranscriptionAction('q1', params)
    google_action = AutomaticGoogleTranscriptionAction('q1', params)

    assert gemini_action.result_schema == google_action.result_schema
    assert gemini_action.data_schema == google_action.data_schema
    assert gemini_action.action_class_config == google_action.action_class_config


def test_run_external_process_calls_the_gemini_service():
    xpath = 'group_name/question_name'
    action = AutomaticGeminiTranscriptionAction(xpath, [{'language': 'fr'}])
    mock_service = MagicMock()
    mock_service.process_data.return_value = {
        'value': 'Bonjour',
        'status': 'complete',
    }

    with patch(SERVICE_PATH, return_value=mock_service):
        result = action.run_external_process(
            EMPTY_SUBMISSION,
            {},
            {'language': 'fr', 'bulk_action_uid': 'bulk-action-uid'},
        )

    mock_service.process_data.assert_called_once_with(
        xpath,
        {'language': 'fr', 'bulk_action_uid': 'bulk-action-uid'},
        bulk_action_uid='bulk-action-uid',
    )
    assert result == {'value': 'Bonjour', 'status': 'complete'}


def test_revise_data_stores_the_transcript():
    action = AutomaticGeminiTranscriptionAction(
        'group_name/question_name', [{'language': 'fr'}]
    )
    mock_service = MagicMock()
    mock_service.process_data.return_value = {
        'value': 'Bonjour',
        'status': 'complete',
    }

    with patch(SERVICE_PATH, return_value=mock_service):
        supplement = action.revise_data(
            EMPTY_SUBMISSION,
            EMPTY_SUPPLEMENT,
            {'language': 'fr', 'locale': 'fr-CA'},
        )

    latest_version = supplement['_versions'][0]['_data']
    assert latest_version['language'] == 'fr'
    assert latest_version['locale'] == 'fr-CA'
    assert latest_version['status'] == 'complete'
    assert latest_version['value'] == 'Bonjour'

from datetime import timedelta
from unittest.mock import MagicMock, patch

import httpx2
import pytest
from django.core.cache import cache
from django.test import override_settings
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.languages.models.transcription import TranscriptionService
from kobo.apps.organizations.constants import UsageType
from kobo.apps.subsequences.exceptions import ServiceQuotaExceededError
from kobo.apps.subsequences.integrations.gemini.gemini_transcribe import (
    GOOGLE_CLOUD_SCOPES,
    MAX_AUDIO_LENGTH,
    GeminiTranscriptionService,
)
from kobo.apps.subsequences.integrations.rate_limit import ServiceRateLimitExceeded
from kobo.apps.subsequences.models import (
    BulkActionItemStatus,
    SubsequenceBulkAction,
    SubsequenceBulkActionItem,
)
from kobo.apps.subsequences.utils.chunked_transcription import CANCELLED_ERROR
from kpi.exceptions import UsageLimitExceededException
from kpi.models import Asset

MODULE = 'kobo.apps.subsequences.integrations.gemini.gemini_transcribe'

# The run a call belongs to, required by `process_data()`
RUN = {'version_uuid': 'version-1', 'is_launch': True}


def _get_response(text):
    """
    A response shaped like the real one: the transcript comes twice in the
    same part, as `text` and as `audio_transcription`
    """
    return genai_types.GenerateContentResponse(
        candidates=[
            genai_types.Candidate(
                content=genai_types.Content(
                    parts=[
                        genai_types.Part(
                            text=text,
                            audio_transcription=genai_types.Transcription(text=text),
                        )
                    ]
                )
            )
        ]
    )


def _get_api_error(error_class, code, headers=None):
    return error_class(
        code,
        {'error': {'code': code, 'message': 'Something went wrong'}},
        response=MagicMock(headers=headers or {}),
    )


@pytest.fixture
def service():
    """
    A service with every outside call replaced: language lookup, audio
    conversion, Cloud Storage, usage limit and counters, and the Gemini client

    It runs as in a Celery worker, the only place a request is sent from
    """
    service = object.__new__(GeminiTranscriptionService)
    service.submission_root_uuid = 'submission-1'
    service.asset = MagicMock(owner_id=1)
    service.bucket = MagicMock()
    service.credentials = None
    service._get_attachment = MagicMock()
    service.get_converted_audio = MagicMock(
        return_value=(b'flac', timedelta(seconds=90))
    )
    service.update_counters = MagicMock()
    service.client = MagicMock()
    service.client.models.generate_content.return_value = _get_response(' Hello world ')
    service._get_client = MagicMock(return_value=service.client)

    language_service = MagicMock()
    language_service.get_configuration.return_value = MagicMock(language_code='fr-CA')
    with patch(
        f'{MODULE}.TranscriptionService.objects.get',
        return_value=language_service,
    ), patch(
        'kobo.apps.subsequences.integrations.google.base.raise_if_usage_limit_exceeded'
    ) as mock_raise_if_exceeded, patch(
        f'{MODULE}.require_service_quota'
    ) as mock_require_quota, patch(
        f'{MODULE}.get_gemini_location', return_value='global'
    ), patch(
        'kobo.apps.subsequences.integrations.google.audio.constance'
    ) as mock_constance, patch(
        f'{MODULE}.celery_app'
    ) as mock_celery_app, override_settings(
        GS_BUCKET_NAME='bucket'
    ):
        mock_constance.config.ASR_MT_GOOGLE_STORAGE_BUCKET_PREFIX = 'prefix'
        service.mock_celery_app = mock_celery_app
        service.mock_raise_if_exceeded = mock_raise_if_exceeded
        service.mock_require_quota = mock_require_quota
        yield service
    cache.clear()


@pytest.mark.django_db
def test_process_data_fails_when_service_is_not_configured():
    service = object.__new__(GeminiTranscriptionService)

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {
        'status': 'failed',
        'error': 'Gemini transcription service is not configured.',
    }


@pytest.mark.django_db
def test_process_data_fails_when_language_is_not_supported():
    TranscriptionService.objects.create(name='Gemini', code='gemini')
    service = object.__new__(GeminiTranscriptionService)

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {
        'status': 'failed',
        'error': 'Transcription is not supported for language "fr"',
    }


def test_process_data_returns_the_transcript(service):
    result = service.process_data('audio', {'language': 'fr', 'locale': 'fr-CA'}, **RUN)

    assert result == {'status': 'complete', 'value': 'Hello world'}
    service._get_attachment.assert_called_once_with('audio')
    service.get_converted_audio.assert_called_once_with(
        service._get_attachment.return_value
    )

    service._get_client.assert_called_once_with('global')
    call = service.client.models.generate_content.call_args
    assert call.kwargs['model'] == 'gemini-3.5-transcribe'
    (part,) = call.kwargs['contents']
    assert part.file_data.mime_type == 'audio/flac'
    assert part.file_data.file_uri.startswith('gs://bucket/prefix/gemini/')
    assert part.file_data.file_uri.endswith('/input.flac')
    assert call.kwargs['config'].audio_transcription_config.language_codes == ['fr-CA']

    # The audio is uploaded to the URI sent to Gemini
    blob_path = service.bucket.blob.call_args.args[0]
    assert part.file_data.file_uri == f'gs://bucket/{blob_path}'
    service.bucket.blob.return_value.upload_from_string.assert_called_once_with(
        b'flac', content_type='audio/flac'
    )


def test_process_data_counts_usage_once_the_transcript_is_back(service):
    service.process_data('audio', {'language': 'fr'}, **RUN)

    service.mock_raise_if_exceeded.assert_called_once_with(
        service.asset.owner, UsageType.ASR_SECONDS
    )
    service.mock_require_quota.assert_called_once_with('gemini_transcribe')
    service.update_counters.assert_called_once_with(90)
    assert service.counter_name == 'gemini_asr_seconds'


@pytest.mark.parametrize(
    'response',
    [
        genai_types.GenerateContentResponse(),
        genai_types.GenerateContentResponse(candidates=[genai_types.Candidate()]),
        _get_response(''),
    ],
)
def test_process_data_returns_an_empty_transcript_for_silence(service, response):
    service.client.models.generate_content.return_value = response

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {'status': 'complete', 'value': ''}


def test_process_data_reads_the_transcript_without_sdk_warning(service, monkeypatch):
    """
    `response.text` logs a warning about the real response, see
    `adapt_response()`
    """
    # The SDK only warns once per process: make sure it would warn here
    monkeypatch.setattr(genai_types, '_response_text_non_text_warning_logged', False)

    with patch.object(genai_types.logger, 'warning') as mock_warning:
        result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result['value'] == 'Hello world'
    mock_warning.assert_not_called()


@pytest.mark.parametrize('other_version_uuid', ['version-1', 'version-2', None])
def test_process_data_runs_one_request_at_a_time_per_recording(
    service, other_version_uuid
):
    """
    A request made while another one waits for Gemini must not send, and
    charge, the same recording again: a poll or a repeated request of the same
    run, or a second launch that arrived at the same time
    """
    results = []

    def make_another_request(*args, **kwargs):
        # Made while the first request is still waiting for Gemini
        results.append(
            service.process_data(
                'audio',
                {'language': 'fr'},
                version_uuid=other_version_uuid,
                is_launch=True,
            )
        )
        return _get_response('Hello world')

    service.client.models.generate_content.side_effect = make_another_request

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert results == [{'status': 'in_progress'}]
    assert result == {'status': 'complete', 'value': 'Hello world'}
    service.client.models.generate_content.assert_called_once()
    service.update_counters.assert_called_once_with(90)


def test_process_data_does_not_send_a_finished_run_again(service):
    """
    The transcript is saved after `process_data()` returns: a poll or a
    repeated request that arrives in between must not charge the run again
    """
    first = service.process_data('audio', {'language': 'fr'}, **RUN)

    second = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert first == {'status': 'complete', 'value': 'Hello world'}
    assert second == {'status': 'in_progress'}
    service.client.models.generate_content.assert_called_once()
    service.update_counters.assert_called_once_with(90)


@pytest.mark.parametrize('version_uuid', ['version-2', None])
def test_process_data_sends_another_run_of_the_same_recording(service, version_uuid):
    service.process_data('audio', {'language': 'fr'}, **RUN)

    result = service.process_data(
        'audio', {'language': 'fr'}, version_uuid=version_uuid, is_launch=True
    )

    assert result == {'status': 'complete', 'value': 'Hello world'}
    assert service.client.models.generate_content.call_count == 2


def test_process_data_frees_a_run_without_version_once_it_ends(service):
    run = {'version_uuid': None, 'is_launch': False}
    service.process_data('audio', {'language': 'fr'}, **run)

    result = service.process_data('audio', {'language': 'fr'}, **run)

    assert result == {'status': 'complete', 'value': 'Hello world'}


@pytest.mark.parametrize(
    'first_outcome',
    [
        _get_api_error(genai_errors.ServerError, 503),
        _get_api_error(genai_errors.ClientError, 400),
        _get_api_error(genai_errors.ClientError, 429),
        UsageLimitExceededException,
    ],
)
def test_process_data_frees_the_run_when_no_transcript_came_back(
    service, first_outcome
):
    """
    A run that failed or has to be retried must be free for the next attempt
    """
    if first_outcome is UsageLimitExceededException:
        service.mock_raise_if_exceeded.side_effect = [first_outcome, None]
        with pytest.raises(UsageLimitExceededException):
            service.process_data('audio', {'language': 'fr'}, **RUN)
    else:
        service.client.models.generate_content.side_effect = [
            first_outcome,
            _get_response('Hello world'),
        ]
        try:
            service.process_data('audio', {'language': 'fr'}, **RUN)
        except ServiceQuotaExceededError:
            pass

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {'status': 'complete', 'value': 'Hello world'}


def test_process_data_checks_usage_limit_before_converting_audio(service):
    service.mock_raise_if_exceeded.side_effect = UsageLimitExceededException

    with pytest.raises(UsageLimitExceededException):
        service.process_data('audio', {'language': 'fr'}, **RUN)

    service._get_attachment.assert_not_called()
    service.get_converted_audio.assert_not_called()


def test_process_data_leaves_a_web_launch_to_the_poll(service):
    """
    A web request must not wait for Gemini: it checks the usage limit and
    lets the poll scheduled by the caller send the audio
    """
    service.mock_celery_app.current_worker_task = None

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {'status': 'in_progress'}
    service.mock_raise_if_exceeded.assert_called_once()
    service.get_converted_audio.assert_not_called()
    service.client.models.generate_content.assert_not_called()

    # The poll, in Celery, then sends the run the web request left alone
    service.mock_celery_app.current_worker_task = MagicMock()
    poll = service.process_data(
        'audio', {'language': 'fr'}, version_uuid='version-1', is_launch=False
    )

    assert poll == {'status': 'complete', 'value': 'Hello world'}


def test_process_data_refuses_a_web_launch_over_the_usage_limit(service):
    service.mock_celery_app.current_worker_task = None
    service.mock_raise_if_exceeded.side_effect = UsageLimitExceededException

    with pytest.raises(UsageLimitExceededException):
        service.process_data('audio', {'language': 'fr'}, **RUN)


def test_process_data_does_not_check_the_limit_of_a_repeated_web_request(service):
    """
    A repeated request on a running transcription starts nothing new
    """
    service.mock_celery_app.current_worker_task = None

    result = service.process_data(
        'audio', {'language': 'fr'}, version_uuid='version-1', is_launch=False
    )

    assert result == {'status': 'in_progress'}
    service.mock_raise_if_exceeded.assert_not_called()
    service.client.models.generate_content.assert_not_called()


def _create_bulk_action_item(status, submission_root_uuid='submission-1'):
    owner = User.objects.create(username='gemini_bulk_owner')
    asset = Asset.objects.create(
        owner=owner, content={'survey': [{'type': 'audio', 'name': 'audio'}]}
    )
    bulk_action = SubsequenceBulkAction.objects.create(
        asset=asset,
        action_id='automatic_gemini_transcription',
        question_xpath='audio',
        params={'language': 'fr'},
        created_by=owner.username,
    )
    return SubsequenceBulkActionItem.objects.create(
        parent=bulk_action,
        submission_root_uuid=submission_root_uuid,
        action_id=bulk_action.action_id,
        question_xpath=bulk_action.question_xpath,
        status=status,
        hash=bulk_action.make_params_hash(bulk_action.params),
    )


@pytest.mark.django_db
def test_process_data_does_not_send_a_cancelled_bulk_item(service):
    """
    A retry that comes after the user cancelled must not charge the audio
    """
    item = _create_bulk_action_item(BulkActionItemStatus.CANCELLED)

    result = service.process_data(
        'audio', {'language': 'fr'}, bulk_action_uid=item.parent.uid, **RUN
    )

    assert result == {'status': 'failed', 'error': CANCELLED_ERROR}
    service.get_converted_audio.assert_not_called()
    service.client.models.generate_content.assert_not_called()
    service.update_counters.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    'status, submission_root_uuid',
    [
        (BulkActionItemStatus.IN_PROGRESS, 'submission-1'),
        # Another submission of the same bulk action was cancelled
        (BulkActionItemStatus.CANCELLED, 'submission-2'),
    ],
)
def test_process_data_sends_a_bulk_item_that_is_not_cancelled(
    service, status, submission_root_uuid
):
    item = _create_bulk_action_item(status, submission_root_uuid)

    result = service.process_data(
        'audio', {'language': 'fr'}, bulk_action_uid=item.parent.uid, **RUN
    )

    assert result == {'status': 'complete', 'value': 'Hello world'}


@pytest.mark.django_db
def test_process_data_keeps_a_transcript_back_before_the_cancel(service):
    """
    The run was charged before the user cancelled: its transcript, which the
    caller is about to save, must not be replaced by a failure
    """
    item = _create_bulk_action_item(BulkActionItemStatus.IN_PROGRESS)
    run = {'bulk_action_uid': item.parent.uid, **RUN}
    service.process_data('audio', {'language': 'fr'}, **run)
    item.status = BulkActionItemStatus.CANCELLED
    item.save()

    result = service.process_data('audio', {'language': 'fr'}, **run)

    assert result == {'status': 'in_progress'}
    service.client.models.generate_content.assert_called_once()


def test_process_data_fails_when_audio_is_too_long(service):
    service.get_converted_audio.return_value = (
        b'flac',
        MAX_AUDIO_LENGTH + timedelta(seconds=1),
    )

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result['status'] == 'failed'
    assert 'too long' in result['error']
    service.bucket.blob.assert_not_called()
    service.client.models.generate_content.assert_not_called()
    service.update_counters.assert_not_called()


def test_process_data_accepts_audio_of_exactly_the_limit(service):
    service.get_converted_audio.return_value = (b'flac', MAX_AUDIO_LENGTH)

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result['status'] == 'complete'


def test_process_data_defers_when_our_own_quota_is_exhausted(service):
    service.mock_require_quota.side_effect = ServiceRateLimitExceeded(
        'gemini_transcribe', 12
    )

    with pytest.raises(ServiceRateLimitExceeded) as exc_info:
        service.process_data('audio', {'language': 'fr'}, **RUN)

    assert exc_info.value.retry_after == 12
    # Refused before anything is uploaded or sent to Gemini
    service.bucket.blob.assert_not_called()
    service.client.models.generate_content.assert_not_called()
    service.update_counters.assert_not_called()


def test_process_data_raises_quota_error_on_429(service):
    service.client.models.generate_content.side_effect = _get_api_error(
        genai_errors.ClientError, 429, headers={'Retry-After': '7'}
    )

    with pytest.raises(ServiceQuotaExceededError) as exc_info:
        service.process_data('audio', {'language': 'fr'}, **RUN)

    assert exc_info.value.retry_after == 7
    service.update_counters.assert_not_called()


@override_settings(GOOGLE_SERVICE_QUOTA_RETRY_AFTER=100)
def test_process_data_uses_default_retry_delay_on_429_without_header(service):
    service.client.models.generate_content.side_effect = _get_api_error(
        genai_errors.ClientError, 429
    )

    with pytest.raises(ServiceQuotaExceededError) as exc_info:
        service.process_data('audio', {'language': 'fr'}, **RUN)

    assert exc_info.value.retry_after == 100


def test_process_data_fails_when_gemini_rejects_the_request(service):
    service.client.models.generate_content.side_effect = _get_api_error(
        genai_errors.ClientError, 400
    )

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {
        'status': 'failed',
        'error': 'Transcription failed with error Something went wrong',
    }
    service.update_counters.assert_not_called()


@pytest.mark.parametrize(
    'error',
    [
        _get_api_error(genai_errors.ServerError, 503),
        httpx2.ReadTimeout('Timed out'),
        httpx2.ConnectError('Unreachable'),
    ],
)
def test_process_data_stays_in_progress_when_gemini_is_unavailable(service, error):
    service.client.models.generate_content.side_effect = error

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {'status': 'in_progress'}
    service.update_counters.assert_not_called()


def test_process_data_fails_on_unexpected_error(service):
    service.client.models.generate_content.side_effect = ValueError('Boom')

    result = service.process_data('audio', {'language': 'fr'}, **RUN)

    assert result == {
        'status': 'failed',
        'error': 'Transcription failed with error Boom',
    }
    service.update_counters.assert_not_called()


@override_settings(GEMINI_REQUEST_TIMEOUT=240)
@patch(f'{MODULE}.constance')
@patch(f'{MODULE}.genai.Client')
def test_get_client_targets_agent_platform(mock_client, mock_constance):
    mock_constance.config.ASR_MT_GOOGLE_PROJECT_ID = 'project-1'
    service = object.__new__(GeminiTranscriptionService)
    service.credentials = None

    service._get_client('eu')

    kwargs = mock_client.call_args.kwargs
    assert kwargs['vertexai'] is True
    assert kwargs['project'] == 'project-1'
    assert kwargs['location'] == 'eu'
    # Falls back to Application Default Credentials
    assert kwargs['credentials'] is None
    # The SDK takes milliseconds
    assert kwargs['http_options'].timeout == 240_000


@patch(f'{MODULE}.constance')
@patch(f'{MODULE}.genai.Client')
def test_get_client_scopes_service_account_credentials(mock_client, mock_constance):
    service = object.__new__(GeminiTranscriptionService)
    service.credentials = MagicMock()

    with patch(f'{MODULE}.with_scopes_if_required') as mock_with_scopes:
        service._get_client('global')

    mock_with_scopes.assert_called_once_with(service.credentials, GOOGLE_CLOUD_SCOPES)
    assert mock_client.call_args.kwargs['credentials'] == (
        mock_with_scopes.return_value
    )


def test_request_timeout_stays_under_the_bulk_stuck_threshold(settings):
    """
    A bulk item whose request is still running after the threshold would be
    restarted, and transcribed (and paid for) twice
    """
    assert settings.GEMINI_REQUEST_TIMEOUT < settings.BULK_ACTION_STUCK_THRESHOLD

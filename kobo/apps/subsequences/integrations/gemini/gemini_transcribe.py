from __future__ import annotations

import posixpath
from datetime import timedelta
from typing import Any

import constance
import httpx2
from django.conf import settings
from django.core.cache import cache
from google import genai
from google.auth.credentials import with_scopes_if_required
from google.cloud.exceptions import GoogleCloudError
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from kobo.apps.languages.exceptions import LanguageNotSupported
from kobo.apps.languages.models.transcription import TranscriptionService
from kobo.apps.organizations.constants import UsageType
from kobo.celery import celery_app
from kpi.exceptions import (
    AttachmentNotFoundException,
    InvalidXPathException,
    NotSupportedFormatException,
    SubmissionNotFoundException,
    XPathNotFoundException,
)
from kpi.utils.log import logging
from ...exceptions import ServiceQuotaExceededError
from ...utils.chunked_transcription import CANCELLED_ERROR
from ..google.audio import GoogleStorageAudioMixin
from ..google.base import GoogleService
from ..google.locations import get_gemini_location
from ..google.rate_limit import get_google_retry_after_seconds
from ..rate_limit import ServiceRateLimitExceeded, require_service_quota

# Longest audio sent in one request. The model accepts up to 8 hours, but a
# request blocks its Celery worker and must end within `GEMINI_REQUEST_TIMEOUT`
# https://docs.cloud.google.com/gemini/platform/models/gemini/transcribe-1
MAX_AUDIO_LENGTH = timedelta(minutes=15)

GOOGLE_CLOUD_SCOPES = ['https://www.googleapis.com/auth/cloud-platform']


class GeminiTranscriptionService(GoogleStorageAudioMixin, GoogleService):
    """
    Transcribe the audio of a submission with Gemini

    Unlike Google Speech-to-Text, the model has no batch API: one request
    blocks until the transcript comes back, so there is no operation to save
    and poll. The request is therefore only sent from a Celery worker, see
    `process_data()`.
    """

    SERVICE_CODE = 'gemini'
    USAGE_TYPE = UsageType.ASR_SECONDS

    def adapt_response(self, response: Any) -> str:
        """
        Join the text of the response parts

        `response.text` is not used: the transcript also comes in the
        `audio_transcription` field of the same part, and the SDK logs a
        warning about it in every worker process.
        """
        if not response.candidates:
            return ''
        content = response.candidates[0].content
        parts = (content.parts if content else None) or []
        return ''.join(
            part.text for part in parts if part.text and not part.thought
        ).strip()

    def begin_google_operation(
        self,
        xpath: str,
        source_lang: str,
        target_lang: str | None,
        content: tuple[bytes, timedelta],
    ) -> tuple[object, int]:
        """
        Send the audio to Gemini and wait for the response
        """
        flac_content, duration = content
        location = get_gemini_location()
        logging.info(
            'Starting Gemini automatic transcription for '
            f'{self.submission_root_uuid=}, {xpath=}, {source_lang=}, '
            f'{location=}'
        )
        # Check Redis bucket and halt locally if we are exceeding allowed requests
        require_service_quota('gemini_transcribe')
        gcs_input_uri = self.store_file(
            flac_content,
            posixpath.join(
                self._get_storage_dir('gemini', xpath, source_lang), 'input.flac'
            ),
        )

        response = self._get_client(location).models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=[
                genai_types.Part.from_uri(
                    file_uri=gcs_input_uri, mime_type='audio/flac'
                )
            ],
            config=genai_types.GenerateContentConfig(
                audio_transcription_config=genai_types.AudioTranscriptionConfig(
                    language_codes=[source_lang],
                )
            ),
        )
        return response, int(duration.total_seconds())

    def cancel_google_operation(self, operation_name: str) -> None:
        """
        Nothing to cancel: a request is synchronous and leaves no operation
        """
        return

    @property
    def counter_name(self):
        return 'gemini_asr_seconds'

    def process_data(
        self,
        xpath: str,
        params: dict,
        bulk_action_uid: str | None = None,
        *,
        version_uuid: str | None,
        is_launch: bool,
    ) -> dict:
        """
        Transcribe the audio of one submission

        `version_uuid` and `is_launch` identify the run, see
        `GoogleService.process_data()`. A request leaves nothing to resume, so
        a launch and a poll do the same thing

        Outside Celery, the caller is a web request. Waiting for Gemini there
        would hold a web worker, and a request killed for running too long
        would leave its `in_progress` version without a poll to end it. So
        the call only checks the usage limit and returns `in_progress`: the
        poll the caller schedules sends the audio

        The same audio must not be sent, and charged, twice. A call gets
        `in_progress` instead when:
        - another request for the recording is still waiting for Gemini
        - the transcript of its run is already back, and the caller has not
          saved it yet

        Returns:
        - `complete` with the transcript
        - `failed` with a user-facing error for expected failures
        - `failed` when the bulk action was cancelled before the audio was
          sent
        - `in_progress` when Google could not be reached, so Celery retries,
          when another request is already running, or outside Celery

        Raises `ServiceQuotaExceededError` when our own token bucket or Google
        refuses the request, so the caller retries later.

        Usage is counted once the transcript is back: a failed or retried
        request must not be charged.
        """
        requested_language = params.get('locale') or params['language']
        try:
            language_service = TranscriptionService.objects.get(code=self.SERVICE_CODE)
        except TranscriptionService.DoesNotExist:
            return {
                'status': 'failed',
                'error': 'Gemini transcription service is not configured.',
            }

        try:
            language_config = language_service.get_configuration(requested_language)
        except LanguageNotSupported as err:
            message = str(err) or (
                f'Transcription is not supported for language "{requested_language}"'
            )
            return {'status': 'failed', 'error': message}

        source_language = language_config.language_code

        if not celery_app.current_worker_task:
            if is_launch:
                # Refused now, so the user gets the error in the response
                self._before_new_operation()
            return {'status': 'in_progress'}

        cache_key = self._get_cache_key(xpath, source_language, None)
        # Held while a request for this recording is at Gemini. `cache.add()`
        # only sets a missing key, so one caller gets it, and it expires on its
        # own if the worker dies before releasing it
        lock_key = f'{cache_key}::gemini_run'
        # Left behind by a run whose transcript is back. The caller saves the
        # transcript after this returns: a poll that arrives in between must
        # not take the run for one still to send
        done_key = f'{cache_key}::gemini_done::{version_uuid}' if version_uuid else None
        timeout = settings.BULK_ACTION_STUCK_THRESHOLD

        if not cache.add(lock_key, True, timeout):
            logging.info(
                f'Gemini transcription already running for {xpath=}, '
                f'{self.submission_root_uuid=}'
            )
            return {'status': 'in_progress'}

        try:
            # Read with the lock held, or a run could end between this check
            # and the lock
            if done_key and cache.get(done_key):
                return {'status': 'in_progress'}

            # Checked after the marker: a transcript that is already back is
            # charged, so it is still saved
            if self._is_bulk_action_cancelled(bulk_action_uid):
                return {'status': 'failed', 'error': CANCELLED_ERROR}

            result = self._transcribe(xpath, source_language)
            if done_key and result['status'] == 'complete':
                cache.set(done_key, True, timeout)
            return result
        finally:
            cache.delete(lock_key)

    def _get_client(self, location: str) -> genai.Client:
        """
        Create a client for the given location

        Without credentials in Constance, the client falls back to Application
        Default Credentials (local development).
        """
        credentials = self.credentials
        if credentials is not None:
            # The SDK only scopes the credentials it loads itself
            credentials = with_scopes_if_required(credentials, GOOGLE_CLOUD_SCOPES)

        timeout_ms = settings.GEMINI_REQUEST_TIMEOUT * 1000
        return genai.Client(
            vertexai=True,
            project=constance.config.ASR_MT_GOOGLE_PROJECT_ID,
            location=location,
            credentials=credentials,
            # The SDK takes the timeout in milliseconds
            http_options=genai_types.HttpOptions(timeout=timeout_ms),
        )

    def _is_bulk_action_cancelled(self, bulk_action_uid: str | None) -> bool:
        """
        Tell whether this submission was cancelled in its bulk action

        A request Gemini could not answer is retried for hours: without this
        check, a retry would still send and charge the audio after the user
        cancelled.
        """
        if not bulk_action_uid:
            return False

        # Imported here: the models import this module
        from ...models import BulkActionItemStatus, SubsequenceBulkActionItem

        return SubsequenceBulkActionItem.objects.filter(
            parent__uid=bulk_action_uid,
            submission_root_uuid=self.submission_root_uuid,
            status=BulkActionItemStatus.CANCELLED,
        ).exists()

    def _transcribe(self, xpath: str, source_language: str) -> dict:
        """
        Convert the audio, send it to Gemini and count the usage

        Called with the run lock held, see `process_data()`.
        """
        self._before_new_operation()
        try:
            attachment = self._get_attachment(xpath)
            converted_audio = self.get_converted_audio(attachment)
        except SubmissionNotFoundException:
            return {'status': 'failed', 'error': 'Submission not found'}
        except AttachmentNotFoundException:
            return {'status': 'failed', 'error': 'Attachment not found'}
        except (InvalidXPathException, XPathNotFoundException):
            return {'status': 'failed', 'error': 'Invalid question name XPath'}
        except NotSupportedFormatException:
            return {'status': 'failed', 'error': 'Unsupported format'}

        duration = converted_audio[1]
        if duration > MAX_AUDIO_LENGTH:
            return {
                'status': 'failed',
                'error': f'Audio file of duration {duration} is too long.',
            }

        try:
            response, amount = self.begin_google_operation(
                xpath,
                source_lang=source_language,
                target_lang=None,
                content=converted_audio,
            )
            value = self.adapt_response(response)
        except ServiceRateLimitExceeded as err:
            logging.info(
                'Deferred Gemini transcription because project quota is '
                f'exhausted for {xpath=}, retry_after={err.retry_after}'
            )
            raise
        except genai_errors.APIError as err:
            if err.code == 429:
                retry_after = get_google_retry_after_seconds(err)
                # Logged at info: a 429 is the shared capacity being busy and
                # is retried, not an error to report
                logging.info(
                    'Gemini transcription quota was exhausted for '
                    f'{xpath=}, retry_after={retry_after}: {err}'
                )
                raise ServiceQuotaExceededError(retry_after=retry_after) from err

            if isinstance(err, genai_errors.ServerError):
                logging.error(f'Gemini server error while transcribing {xpath=}: {err}')
                return {'status': 'in_progress'}

            logging.error(f'Gemini rejected transcription request for {xpath=}: {err}')
            return {
                'status': 'failed',
                'error': f'Transcription failed with error {err.message}',
            }
        except (GoogleCloudError, httpx2.HTTPError) as err:
            # Unable to reach Google or no answer in time, return
            # 'in_progress' to allow celery to retry
            logging.error(
                f'Google infrastructure error while transcribing {xpath=}: {err}'
            )
            return {'status': 'in_progress'}
        except Exception as err:
            return {
                'status': 'failed',
                'error': f'Transcription failed with error {str(err)}',
            }

        self.update_counters(amount)
        return {'status': 'complete', 'value': value}

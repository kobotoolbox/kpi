from __future__ import annotations

import math
import os
import posixpath
from collections.abc import Callable
from dataclasses import dataclass
from tempfile import TemporaryDirectory
from typing import Any

import constance
import httpx2
from django.conf import settings
from django.core.cache import cache
from google import genai
from google.api_core.exceptions import GoogleAPIError
from google.auth.credentials import with_scopes_if_required
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from kobo.apps.languages.exceptions import LanguageNotSupported
from kobo.apps.languages.models.transcription import TranscriptionService
from kobo.apps.openrosa.apps.logger.models.attachment import Attachment
from kobo.apps.organizations.constants import UsageType
from kobo.celery import celery_app
from kpi.exceptions import (
    AttachmentNotFoundException,
    FFMpegException,
    InvalidXPathException,
    NotSupportedFormatException,
    SubmissionNotFoundException,
    XPathNotFoundException,
)
from kpi.utils.audio_duration import get_audio_duration
from kpi.utils.log import logging
from ...constants import CANCELLED_ERROR
from ...exceptions import ServiceQuotaExceededError, TranscriptIncompleteError
from ...utils.chunked_transcription import (
    ChunkedTranscriptionEngine,
    ChunkedTranscriptionRun,
    JobReport,
)
from ..google.audio import GoogleStorageAudioMixin
from ..google.base import GoogleService
from ..google.locations import get_gemini_location
from ..google.rate_limit import get_google_retry_after_seconds
from ..rate_limit import ServiceRateLimitExceeded, require_service_quota

# Most tokens a transcript may take, per second of audio. On unclear audio the
# model can generate tokens until it runs out, with next to no text to show for
# it: the cap ends such a request early. Among the languages tested, the one
# using the most took 7.4 tokens per second, against 3 for French
MAX_OUTPUT_TOKENS_PER_SECOND = 15
# Keeps the cap out of the way of very short recordings
MIN_OUTPUT_TOKENS_CAP = 2048
# Most the model accepts
MAX_OUTPUT_TOKENS_CAP = 65536

# Name of the local rate limit checked before each request, see
# `NLP_SERVICE_RATE_LIMITS`
GEMINI_TRANSCRIBE_QUOTA = 'gemini_transcribe'

GOOGLE_CLOUD_SCOPES = ['https://www.googleapis.com/auth/cloud-platform']


@dataclass(frozen=True)
class GeminiChunkConfig:
    """
    How the chunks of a run are sent, and the bulk action the run belongs to,
    if any, whose cancellation stops it
    """

    language_code: str
    bulk_action_uid: str | None


class GeminiTranscriptionService(
    GoogleStorageAudioMixin, GoogleService, ChunkedTranscriptionEngine
):
    """
    Transcribe the audio of a submission with Gemini

    Unlike Google Speech-to-Text, the model has no batch API: one request
    blocks until the transcript comes back, so there is no operation to save
    and poll. The request is therefore only sent from a Celery worker, see
    `process_data()`.
    """

    SERVICE_CODE = 'gemini'
    USAGE_TYPE = UsageType.ASR_SECONDS
    STORAGE_FOLDER = 'gemini'

    # Longest piece of audio, in seconds, sent in one request: a longer
    # recording is cut into chunks first. The model accepts up to 8 hours, but
    # a request blocks its Celery worker and must end within
    # `GEMINI_REQUEST_TIMEOUT`
    # https://docs.cloud.google.com/gemini/platform/models/gemini/transcribe-1
    CHUNK_HARD_LIMIT_SECONDS = 55 * 60

    def adapt_response(self, response: Any) -> str:
        """
        Join the text of the response parts

        `response.text` is not used: the transcript also comes in the
        `audio_transcription` field of the same part, and the SDK logs a
        warning about it in every worker process.

        Raises `TranscriptIncompleteError` when the model stopped before the
        end of the audio, rather than passing off what it returned as the whole
        transcript.
        """

        if not response.candidates:
            return ''
        candidate = response.candidates[0]
        if candidate.finish_reason not in (None, genai_types.FinishReason.STOP):
            raise TranscriptIncompleteError(candidate.finish_reason.value)
        content = candidate.content
        parts = (content.parts if content else None) or []
        return ''.join(
            part.text for part in parts if part.text and not part.thought
        ).strip()

    def begin_google_operation(
        self,
        xpath: str,
        source_lang: str,
        target_lang: str | None,
        content: tuple[str, float],
    ) -> tuple[object, int]:
        """
        Upload the whole file, send it to Gemini and wait for the response

        `content` is the converted file's path on disk and its duration in
        seconds
        """

        flac_path, duration = content
        logging.info(
            'Starting Gemini automatic transcription for '
            f'{self.submission_root_uuid=}, {xpath=}, {source_lang=}'
        )
        # Check Redis bucket and halt locally if we are exceeding allowed requests
        require_service_quota(GEMINI_TRANSCRIBE_QUOTA)
        gcs_input_uri = self.store_file(
            flac_path,
            posixpath.join(self._get_storage_dir(xpath, source_lang), 'input.flac'),
        )
        response = self._generate_transcript(gcs_input_uri, duration, source_lang)
        return response, int(duration)

    def cancel_chunk(self, service_id: str) -> None:
        """
        Nothing to cancel, see `cancel_google_operation()`
        """

        return

    def cancel_google_operation(self, operation_name: str) -> None:
        """
        Nothing to cancel: a request is synchronous and leaves no operation
        """
        return

    def charge_usage(self, seconds: int) -> None:
        self.update_counters(seconds)

    def check_chunk(self, chunk) -> JobReport:
        """
        Never called: `start_chunk()` waits for the transcript, so it leaves no
        job to check on
        """

        raise NotImplementedError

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
        `GoogleService.process_data()`

        A recording longer than `CHUNK_HARD_LIMIT_SECONDS` is transcribed in
        chunks, see `ChunkedTranscriptionRun`. Any other is sent whole, in one
        request that leaves nothing to resume.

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
          when another request is already running, while the chunks of a long
          recording are prepared or sent, or outside Celery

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
        # Held while this recording is converted, uploaded and at Gemini.
        # `cache.add()` only sets a missing key, so one caller gets it. It
        # outlives the task holding it, or a second poll could send the same
        # audio, and expires on its own if the worker dies before releasing it
        lock_key = f'{cache_key}::gemini_run'
        # Left behind by a run whose transcript is back. The caller saves the
        # transcript after this returns: a poll that arrives in between must
        # not take the run for one still to send
        done_key = f'{cache_key}::gemini_done::{version_uuid}' if version_uuid else None

        if not cache.add(lock_key, True, settings.CELERY_TASK_TIME_LIMIT):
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

            chunked_run = ChunkedTranscriptionRun(
                self.asset, self.submission_root_uuid, xpath, version_uuid
            )
            # Checked after the marker: a transcript that is already back is
            # charged, so it is still saved
            if self._is_bulk_action_cancelled(bulk_action_uid):
                chunked_run.cancel(lambda: self)
                return {'status': 'failed', 'error': CANCELLED_ERROR}

            # Chunk rows mean this run's recording was long and is already split
            result = chunked_run.get_status(
                self, GeminiChunkConfig(source_language, bulk_action_uid)
            )
            if result is None:
                result = self._transcribe(
                    xpath, source_language, chunked_run, is_launch=is_launch
                )
            if done_key and result['status'] == 'complete':
                cache.set(done_key, True, settings.BULK_ACTION_STUCK_THRESHOLD)
            return result
        finally:
            cache.delete(lock_key)

    def start_chunk(self, chunk, config: GeminiChunkConfig) -> JobReport:
        """
        Transcribe `chunk` and report on it at once

        Never charged here: a chunked run is charged once it is transcribed
        """

        # One poll sends every chunk, which leaves time to cancel in between.
        # Reported as not sent: the next poll finds the bulk action cancelled,
        # and ends the run
        if self._is_bulk_action_cancelled(config.bulk_action_uid):
            return JobReport('in_progress')

        require_service_quota(GEMINI_TRANSCRIBE_QUOTA)
        return self._get_report(
            lambda: self._generate_transcript(
                chunk.file_path,
                chunk.end_offset - chunk.start_offset,
                config.language_code,
            ),
            f'chunk {chunk.index} of version {chunk.version_uuid}',
        )

    def _generate_transcript(
        self, gcs_uri: str, duration: float, source_lang: str
    ) -> genai_types.GenerateContentResponse:
        """
        Send the `duration` seconds of audio at `gcs_uri` to Gemini and wait for
        the response
        """

        max_output_tokens = math.ceil(duration * MAX_OUTPUT_TOKENS_PER_SECOND)
        max_output_tokens = max(
            MIN_OUTPUT_TOKENS_CAP, min(max_output_tokens, MAX_OUTPUT_TOKENS_CAP)
        )
        return self._get_client(get_gemini_location()).models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=[
                genai_types.Part.from_uri(file_uri=gcs_uri, mime_type='audio/flac')
            ],
            config=genai_types.GenerateContentConfig(
                audio_transcription_config=genai_types.AudioTranscriptionConfig(
                    language_codes=[source_lang],
                ),
                max_output_tokens=max_output_tokens,
            ),
        )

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

    def _get_report(self, send: Callable[[], Any], audio: str) -> JobReport:
        """
        Call `send()`, which returns the response of Gemini, and report on it

        Shared by whole files and chunks. `audio` names the audio in the logs.
        Raises `ServiceQuotaExceededError` when our own token bucket or Google
        refuses the request.
        """

        try:
            return JobReport('complete', transcript=self.adapt_response(send()))
        except ServiceRateLimitExceeded as err:
            logging.info(
                'Deferred Gemini transcription because project quota is '
                f'exhausted for {audio}, retry_after={err.retry_after}'
            )
            raise
        except TranscriptIncompleteError as err:
            logging.error(f'Gemini stopped before the end of {audio}: {err}')
            return JobReport(
                'failed',
                error=(
                    'Transcription failed: only part of the audio could be '
                    'transcribed'
                ),
                # The same audio stops at the same place
                retryable=False,
            )
        except genai_errors.APIError as err:
            if err.code == 429:
                retry_after = get_google_retry_after_seconds(err)
                # Logged at info: a 429 is the shared capacity being busy and
                # is retried, not an error to report
                logging.info(
                    'Gemini transcription quota was exhausted for '
                    f'{audio}, retry_after={retry_after}: {err}'
                )
                raise ServiceQuotaExceededError(retry_after=retry_after) from err

            if isinstance(err, genai_errors.ServerError):
                logging.error(f'Gemini server error while transcribing {audio}: {err}')
                return JobReport('in_progress')

            logging.error(f'Gemini rejected transcription request for {audio}: {err}')
            return JobReport(
                'failed',
                error=f'Transcription failed with error {err.message}',
                retryable=False,
            )
        except httpx2.ReadTimeout as err:
            # Not left in progress: Gemini has the audio, and each new try may
            # be billed, so they must be counted
            logging.error(f'Gemini did not answer in time for {audio}: {err}')
            return JobReport(
                'failed',
                error='Transcription failed: the service took too long to answer',
            )
        except (GoogleAPIError, httpx2.HTTPError) as err:
            # Unable to reach Google, 'in_progress' allows celery to retry
            logging.error(
                f'Google infrastructure error while transcribing {audio}: {err}'
            )
            return JobReport('in_progress')
        except Exception as err:
            return JobReport(
                'failed', error=f'Transcription failed with error {str(err)}'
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

    def _transcribe(
        self,
        xpath: str,
        source_language: str,
        chunked_run: ChunkedTranscriptionRun,
        *,
        is_launch: bool,
    ) -> dict:
        """
        Start the run: send a recording whole, or have `chunked_run` cut it if
        it is too long for that

        Called with the run lock held, see `process_data()`.
        """

        try:
            attachment = self._get_attachment(xpath)
            attachment.validate_transcodable()
        except SubmissionNotFoundException:
            return {'status': 'failed', 'error': 'Submission not found'}
        except AttachmentNotFoundException:
            return {'status': 'failed', 'error': 'Attachment not found'}
        except (InvalidXPathException, XPathNotFoundException):
            return {'status': 'failed', 'error': 'Invalid question name XPath'}
        except NotSupportedFormatException:
            return {'status': 'failed', 'error': 'Unsupported format'}

        # An unknown duration takes the whole-file path
        duration = get_audio_duration(attachment)
        is_long = duration is not None and duration > self.CHUNK_HARD_LIMIT_SECONDS

        # A chunked run is only charged at its end, so its limit is checked at
        # its launch and not again in the poll that prepares it
        if is_launch or not is_long:
            self._before_new_operation()

        if is_long:
            return chunked_run.start(self, attachment, is_launch=is_launch)
        return self._transcribe_whole_file(xpath, attachment, source_language)

    def _transcribe_whole_file(
        self, xpath: str, attachment: Attachment, source_language: str
    ) -> dict:
        """
        Convert the whole file, send it to Gemini and count the usage
        """

        # On disk, not in memory: up to an hour of audio converts to a few
        # hundred MB
        with TemporaryDirectory() as work_dir:
            flac_path = os.path.join(work_dir, 'audio.flac')
            try:
                duration = self.convert_audio_to_file(attachment, flac_path)
            except FFMpegException:
                logging.exception(f'Could not convert the audio for {xpath=}')
                return {
                    'status': 'failed',
                    'error': (
                        'Transcription failed: the audio file could not be processed'
                    ),
                }

            def send():
                response, _ = self.begin_google_operation(
                    xpath,
                    source_lang=source_language,
                    target_lang=None,
                    content=(flac_path, duration),
                )
                return response

            report = self._get_report(send, f'{xpath=}')

        if report.status == 'in_progress':
            return {'status': 'in_progress'}
        if report.status == 'failed':
            return {'status': 'failed', 'error': report.error}
        self.update_counters(int(duration))
        return {'status': 'complete', 'value': report.transcript}

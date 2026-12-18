from __future__ import annotations

import json
import os
import posixpath
from concurrent.futures import TimeoutError
from dataclasses import dataclass
from tempfile import TemporaryDirectory
from typing import Any, Union

import constance
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from google.api_core import client_options
from google.api_core.exceptions import (
    DeadlineExceeded,
    GoogleAPIError,
    InvalidArgument,
    NotFound,
    PermissionDenied,
    ResourceExhausted,
    RetryError,
    Unauthenticated,
)
from google.cloud import speech_v2 as speech
from google.cloud.exceptions import GoogleCloudError
from google.protobuf.json_format import MessageToDict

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
from kpi.utils.ffmpeg import convert_to_flac
from kpi.utils.log import logging
from ...constants import (
    CANCELLED_ERROR,
    GCS_UPLOAD_CHUNK_SIZE,
    GOOGLE_CACHE_TIMEOUT,
)
from ...exceptions import (
    ChunkStorageError,
    ChunkStorageRefusedError,
    GoogleTranscriptionServiceNotConfigured,
    ServiceQuotaExceededError,
    TranscriptionResultNotFound,
)
from ...utils.chunked_transcription import (
    ChunkedTranscriptionEngine,
    ChunkedTranscriptionRun,
    JobReport,
)
from ..rate_limit import ServiceRateLimitExceeded, require_service_quota
from .audio import GoogleStorageAudioMixin
from .base import GoogleService
from .locations import (
    get_asr_language_code_overrides,
    get_speech_location_for_model,
    get_speech_location_for_region,
)
from .rate_limit import get_google_retry_after_seconds

# Fallback STT model used when a language has no `model_code` set in the
# `TranscriptionServiceLanguageM2M` database table. 'chirp_3' is chosen over
# 'long' because it is available for every language in the 'us' and 'eu'
# multi-region endpoints, and it supports all recognition features
# (e.g. enable_automatic_punctuation)
DEFAULT_SPEECH_MODEL = 'chirp_3'

# Name of the local rate limit checked before each batch job is submitted, see
# `NLP_SERVICE_RATE_LIMITS`
SPEECH_BATCH_RECOGNIZE_QUOTA = 'speech_v2_batch_recognize'


@dataclass(frozen=True)
class SpeechConfig:
    """
    How Google is asked to transcribe a recording: the same for each of its
    batch jobs, whole file or chunks
    """

    language_code: str
    model: str
    location: str


class GoogleTranscriptionService(
    GoogleStorageAudioMixin, GoogleService, ChunkedTranscriptionEngine
):
    API_NAME = 'speech'
    API_VERSION = 'v2'
    API_RESOURCE = 'projects.locations.operations'
    USAGE_TYPE = UsageType.ASR_SECONDS

    # Longest piece of audio, in seconds, this engine is sent in one request: a
    # longer recording is cut into chunks first (see `kpi.utils.audio_chunking`),
    # and no chunk is ever longer. Each engine states its own, as required by
    # `ChunkedTranscriptionEngine`, since they disagree and one number for all
    # would chunk every engine at the lowest limit in the fleet
    #
    # `DEFAULT_SPEECH_MODEL`, the model this engine falls back to, refuses
    # audio longer than an hour. Five minutes under that leaves a margin for a
    # recording that turns out slightly longer than ffprobe reported
    CHUNK_HARD_LIMIT_SECONDS = 55 * 60

    def __init__(self, submission: dict, asset: 'kpi.models.Asset', *args, **kwargs):
        """
        This service takes a submission object as a GoogleService inheriting
        class. It uses Google Cloud Speech-to-Text v2 batch API.
        """
        super().__init__(submission=submission, asset=asset, *args, **kwargs)

    def adapt_response(self, response: Union[dict, list]) -> str:
        """
        Extract transcript segments from Google Speech-to-Text v2 JSON payloads

        We currently read results from JSON files stored in GCS, but the nested
        shape can vary slightly between inline responses and batch output files.
        This walker looks for `alternatives[0].transcript` anywhere under the
        common wrapper keys that Google uses for those payloads.
        """
        transcripts = []

        def _collect(payload):
            if isinstance(payload, dict):
                alternatives = payload.get('alternatives')
                if isinstance(alternatives, list) and alternatives:
                    transcript = alternatives[0].get('transcript')
                    if transcript:
                        transcripts.append(transcript.strip())
                        return

                for key in (
                    'response',
                    'results',
                    'transcript',
                    'inline_result',
                    'inlineResult',
                ):
                    if key in payload:
                        _collect(payload[key])
            elif isinstance(payload, list):
                for item in payload:
                    _collect(item)

        _collect(response)
        return ' '.join([item for item in transcripts if item]).strip()

    def begin_google_operation(
        self,
        xpath: str,
        source_lang: str,
        target_lang: str,
        content: Any,
        *,
        config: SpeechConfig,
    ) -> tuple[object, int]:
        """
        Upload the whole file and submit its batch job, sent as `config` says

        `content` is the converted file's path on disk and its duration in
        seconds. `source_lang` (`config.language_code`) places the file and
        the job's results in storage
        """
        flac_path, duration = content
        input_path, output_prefix = self._get_batch_paths(xpath, source_lang)

        logging.info(
            'Starting Google automatic transcription for '
            f'{self.submission_root_uuid=}, {xpath=}, {config=}'
        )
        # Check Redis bucket and halt locally if we are exceeding allowed requests
        require_service_quota(SPEECH_BATCH_RECOGNIZE_QUOTA)
        self._cleanup_batch_files(xpath, source_lang)
        self.bucket.blob(
            input_path, chunk_size=GCS_UPLOAD_CHUNK_SIZE
        ).upload_from_filename(flac_path, content_type='audio/flac')
        gcs_input_uri = self._get_gcs_uri(input_path)

        operation = self._batch_recognize(gcs_input_uri, output_prefix, config)
        return operation, int(duration)

    def convert_audio_to_file(self, attachment: Attachment, output_path: str) -> float:
        """
        Convert the attachment to a FLAC file at `output_path`, and return its
        duration in seconds, for a recording sent to Google whole
        """

        return convert_to_flac(
            attachment.absolute_path,
            output_path,
            timeout=settings.TRANSCRIPTION_SILENCE_DETECT_TIMEOUT,
        )

    @property
    def counter_name(self):
        return 'google_asr_seconds'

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
        Start or resume a single-submission transcription request

        `version_uuid` and `is_launch` identify the run, see
        `GoogleService.process_data()`

        A recording longer than `CHUNK_HARD_LIMIT_SECONDS` is transcribed in
        chunks, see `ChunkedTranscriptionRun`. Any other goes to Google whole.
        Either way a new job is only started in a Celery worker: a web request
        answers `in_progress` and leaves it to the poll it schedules

        Returns:
        - `in_progress` while Google is still processing
        - `complete` with a transcript when results are available
        - `failed` with a user-facing error for expected failures

        Quota Management Flow:
        1. INTERNAL CHECK: Before reaching out to Google, require_service_quota()
           checks our Redis token bucket. If we are sending too many requests,
           it raises ServiceRateLimitExceeded and Celery is told to wait.
        2. EXTERNAL CHECK: If Google's servers reject our request, we catch
           ResourceExhausted. We read Google's 'Retry-After' header and tell
           Celery to sleep for that exact amount of time.
        3. FALLBACK: If a standard network error occurs, we return 'in_progress'
           to let Celery's standard exponential backoff try again safely.

        NOTE: Each submission has its own Google batch jobs, never shared with
        another: one for the whole file, or one per chunk, sent one after
        another. Progress is then tracked per file, which is the correct
        behavior for both single and bulk transcriptions.
        """
        requested_language = params.get('locale') or params['language']
        try:
            config = self._get_speech_config(requested_language)
        except GoogleTranscriptionServiceNotConfigured as err:
            return {'status': 'failed', 'error': str(err)}
        except LanguageNotSupported as err:
            message = str(err) or (
                f'Transcription is not supported for language "{requested_language}"'
            )
            return {'status': 'failed', 'error': message}

        # Read once, for every use below
        bulk_action_item = self._get_bulk_action_item(bulk_action_uid)

        # An existing operation reference means this submission/language pair
        # already has a Google batch job running: check on it
        if operation_name := self._get_operation_reference(
            xpath, config.language_code, bulk_action_item
        ):
            return self._poll_operation(xpath, operation_name, config, bulk_action_item)

        # Chunk rows mean this run's recording was long and is already split:
        # report on its chunks. Checked after the operation reference, so that
        # polling a short file costs no extra query
        chunked_run = ChunkedTranscriptionRun(
            self.asset, self.submission_root_uuid, xpath, version_uuid
        )

        # Imported here, as in `_get_operation_reference()`: the models import
        # this module
        from ...models import BulkActionItemStatus

        # A bulk action cancelled meanwhile: nothing more is sent. Checked
        # after the whole file's job, so a transcript it finished before the
        # cancel is still saved, as it is already charged
        if (
            bulk_action_item
            and bulk_action_item.status == BulkActionItemStatus.CANCELLED
        ):
            chunked_run.cancel(lambda: self)
            return {'status': 'failed', 'error': CANCELLED_ERROR}

        if (status := chunked_run.get_status(self, config)) is not None:
            return status

        # Otherwise nothing is running for this run yet: start it. A file that
        # is not audio is refused here, before anything reads it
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

        # An unknown duration takes the whole-file path, as every file did
        # before chunking
        duration = get_audio_duration(attachment)
        is_long = duration is not None and duration > self.CHUNK_HARD_LIMIT_SECONDS

        # A whole file is charged when its Google job starts, so the limit is
        # checked right before that, as always. A chunked run is only charged
        # once every chunk is transcribed (`ChunkedTranscriptionRun._merge()`),
        # so its limit is checked when it is launched,
        # not again in the poll that prepares it: there, a limit crossed in
        # between would leave the run stuck instead of letting it finish
        if is_launch or not is_long:
            self._before_new_operation()

        if is_long:
            return chunked_run.start(self, attachment, is_launch=is_launch)

        if not celery_app.current_worker_task:
            # Converting and uploading a recording can outlast the web server's
            # request timeout, and a request killed midway leaves its run
            # in progress with no poll to end it: the poll the launch schedules
            # starts the job instead
            return {'status': 'in_progress'}
        return self._start_operation(xpath, attachment, config, bulk_action_item)

    def _start_operation(
        self,
        xpath: str,
        attachment: Attachment,
        config: SpeechConfig,
        bulk_action_item,
    ) -> dict:
        """
        Convert the whole file, launch its Google batch job and wait for it up
        to `ASR_MT_GOOGLE_REQUEST_TIMEOUT`, so a short clip can come back
        complete without waiting for the next poll
        """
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

            try:
                # Launch a new batch job
                operation, amount = self.begin_google_operation(
                    xpath,
                    source_lang=config.language_code,
                    target_lang=None,
                    content=(flac_path, duration),
                    config=config,
                )
            except InvalidArgument as err:
                logging.error(
                    f'Google API rejected transcription request for {xpath=}: {err}'
                )
                return {
                    'status': 'failed',
                    'error': f'Transcription failed with error {str(err)}',
                }
            except ServiceRateLimitExceeded as err:
                logging.info(
                    'Deferred Google transcription start because project quota '
                    f'is exhausted for {xpath=}, '
                    f'retry_after={err.retry_after}'
                )
                raise
            except ResourceExhausted as err:
                retry_after = get_google_retry_after_seconds(err)
                logging.warning(
                    'Google transcription quota was exhausted while starting '
                    f'{xpath=}, retry_after={retry_after}: {err}'
                )
                raise ServiceQuotaExceededError(retry_after=retry_after) from err
            except (GoogleAPIError, GoogleCloudError) as err:
                # Unable to reach Google to start the transcription job,
                # return 'in_progress' to allow celery to retry
                logging.error(
                    f'Google infrastructure error while starting transcription '
                    f'for {xpath=}: {err}'
                )
                return {'status': 'in_progress'}
            except Exception as err:
                self._clear_operation_reference(
                    xpath, config.language_code, bulk_action_item
                )
                return {
                    'status': 'failed',
                    'error': f'Transcription failed with error {str(err)}',
                }

        operation_name = operation.operation.name
        self.update_counters(amount)
        self._save_operation_reference(
            xpath, config.language_code, bulk_action_item, operation_name
        )

        try:
            result = operation.result(
                timeout=constance.config.ASR_MT_GOOGLE_REQUEST_TIMEOUT
            )

            # Google may complete the batch request within this synchronous wait,
            # but individual input files can still fail even when the operation
            # itself succeeds. Check the BatchRecognizeResponse for per-file
            # errors before attempting to read transcription output from GCS
            per_file_error = self._extract_per_file_error(result)
            if per_file_error:
                logging.error(
                    f'Google batch per-file error for {xpath=}, '
                    f'{self.submission_root_uuid=}, '
                    f'operation={operation_name}: {per_file_error}'
                )
                self._clear_operation_reference(
                    xpath, config.language_code, bulk_action_item
                )
                return {
                    'status': 'failed',
                    'error': f'Transcription failed with error {per_file_error}',
                }

            # If Google finished within the request timeout, read the
            # output immediately and return a completed response
            _, output_prefix = self._get_batch_paths(xpath, config.language_code)
            value = self._read_batch_result(output_prefix)
            self._clear_operation_reference(
                xpath, config.language_code, bulk_action_item
            )
            return {
                'status': 'complete',
                'value': value,
            }
        except TimeoutError:
            return {'status': 'in_progress'}
        except TranscriptionResultNotFound as err:
            logging.error(
                f'No transcription output written to GCS for {xpath=}, '
                f'{self.submission_root_uuid=}, operation={operation_name}: '
                f'{err}'
            )
            self._clear_operation_reference(
                xpath, config.language_code, bulk_action_item
            )
            return {
                'status': 'failed',
                'error': (
                    f'Transcription failed with error: {str(err)} '
                    'It is possible Google was unable to transcribe the audio.'
                ),
            }
        except ResourceExhausted as err:
            retry_after = get_google_retry_after_seconds(err)
            logging.warning(
                'Google transcription quota was exhausted while waiting for '
                f'{xpath=}, retry_after={retry_after}: {err}'
            )
            raise ServiceQuotaExceededError(retry_after=retry_after) from err
        except (GoogleAPIError, GoogleCloudError) as err:
            # Unable to reach Google to check the operation status, but the
            # job may have still succeeded. Return 'in_progress' to allow Celery
            # to retry and check again later
            logging.error(f'Google operation failed for {xpath=}: {err}')
            return {'status': 'in_progress'}
        except Exception as err:
            self._clear_operation_reference(
                xpath, config.language_code, bulk_action_item
            )
            return {
                'status': 'failed',
                'error': f'Transcription failed with error {str(err)}',
            }

    def _poll_operation(
        self,
        xpath: str,
        operation_name: str,
        config: SpeechConfig,
        bulk_action_item,
    ) -> dict:
        """
        Check on the whole file's batch job `operation_name`, and forget the job
        once it has ended
        """
        _, output_prefix = self._get_batch_paths(xpath, config.language_code)
        report = self._check_batch_operation(
            operation_name, config.location, output_prefix
        )
        if report.status == 'in_progress':
            return {'status': 'in_progress'}

        self._clear_operation_reference(xpath, config.language_code, bulk_action_item)
        if report.status == 'failed':
            return {'status': 'failed', 'error': report.error}
        return {'status': 'complete', 'value': report.transcript}

    def _check_batch_operation(
        self, operation_name: str, location: str, output_prefix: str
    ) -> JobReport:
        """
        Ask Google whether the batch job `operation_name`, run in `location`,
        is done, and read its transcript from `output_prefix` once it is

        Raises `ServiceQuotaExceededError` when Google is out of quota to answer
        """
        try:
            operation_payload = self._get_operation_payload(operation_name, location)
            if not operation_payload.get('done'):
                logging.info(
                    'Google batch transcription still running for '
                    f'{self.submission_root_uuid=}, {operation_name=}'
                )
                return JobReport('in_progress')

            if operation_payload.get('error'):
                error = operation_payload['error'].get('message') or str(
                    operation_payload['error']
                )
                return JobReport(
                    'failed', error=f'Transcription failed with error {error}'
                )

            # Even when the long-running operation completes successfully
            # (`done=True` with no top-level error), individual input files may
            # still fail. Those failures are reported under
            # `response.results[<uri>].error`, and Google does not generate an
            # output JSON for those files. Checking here lets us return actual
            # error instead of a misleading 'no transcription output' message
            per_file_error = self._extract_per_file_error(
                operation_payload.get('response')
            )
            if per_file_error:
                logging.error(
                    'Google batch per-file error while polling transcription '
                    f'for {self.submission_root_uuid=}, {operation_name=}: '
                    f'{per_file_error}'
                )
                return JobReport(
                    'failed', error=f'Transcription failed with error {per_file_error}'
                )

            transcript = self._read_batch_result(output_prefix)
        except TranscriptionResultNotFound as err:
            logging.error(
                'No transcription output written to GCS for '
                f'{self.submission_root_uuid=}, {operation_name=}, '
                f'payload={operation_payload}: {err}'
            )
            return JobReport(
                'failed',
                error=(
                    f'Transcription failed with error {str(err)}. '
                    'It is possible Google was unable to transcribe the audio.'
                ),
            )
        except (PermissionDenied, Unauthenticated) as err:
            logging.error(
                'Google authentication or permission error while polling '
                f'transcription for {operation_name=}: {err}'
            )
            return JobReport(
                'failed',
                error=(
                    'Transcription failed because Google credentials or '
                    f'permissions are invalid: {str(err)}'
                ),
                # Refused again until someone fixes them
                retryable=False,
            )
        except ResourceExhausted as err:
            retry_after = get_google_retry_after_seconds(err)
            logging.warning(
                'Google transcription quota was exhausted while polling '
                f'{operation_name=}, retry_after={retry_after}: {err}'
            )
            raise ServiceQuotaExceededError(retry_after=retry_after) from err
        except (GoogleAPIError, GoogleCloudError) as err:
            # Unable to reach Google to check the operation status.
            # The transcription may still be running, so return 'in_progress'
            # to allow Celery to retry instead of marking the task as failed
            logging.error(
                'Google infrastructure error while polling transcription '
                f'for {operation_name=}: {err}'
            )
            return JobReport('in_progress')
        except Exception as err:
            return JobReport(
                'failed', error=f'Transcription failed with error {str(err)}'
            )

        return JobReport('complete', transcript=transcript)

    def store_chunk_file(self, local_path: str, version_uuid: str, index: int) -> str:
        """
        Upload one chunk of a long recording to GCS, where `BatchRecognize`
        reads it, and return its `gs://` URI

        Streamed from disk rather than loaded into memory. Chunks live under
        `chunks/<version_uuid>/`, apart from the whole-file paths that
        `_cleanup_batch_files()` empties. They are deleted once the run ends
        (`delete_chunk_files()`), and whatever that misses by the same bucket
        lifecycle rule as every other input
        """
        destination_path = posixpath.join(
            constance.config.ASR_MT_GOOGLE_STORAGE_BUCKET_PREFIX,
            'speech-v2',
            'chunks',
            version_uuid,
            f'{index:03d}.flac',
        )
        try:
            self.bucket.blob(
                destination_path, chunk_size=GCS_UPLOAD_CHUNK_SIZE
            ).upload_from_filename(local_path, content_type='audio/flac')
        except RetryError as err:
            # The client already retried what may pass (timeouts, lost
            # connections, 429 and 5xx responses) until its deadline, then
            # raised this: storage may be back by the next poll
            raise ChunkStorageError(str(err)) from err
        except GoogleAPIError as err:
            # Anything else is a refusal (permissions, missing bucket, etc.)
            # that the next poll would meet again
            raise ChunkStorageRefusedError(str(err)) from err
        return self._get_gcs_uri(destination_path)

    def start_chunk(self, chunk, config: SpeechConfig) -> JobReport:
        """
        Submit the batch job of `chunk`, without waiting for it as the whole
        file's does: a chunk is long, so the poll checks on it later

        Never charged here: a chunked run is charged once it is transcribed
        """
        require_service_quota(SPEECH_BATCH_RECOGNIZE_QUOTA)
        try:
            operation = self._batch_recognize(
                chunk.file_path, self._get_chunk_output_prefix(chunk), config
            )
        except (InvalidArgument, PermissionDenied, Unauthenticated) as err:
            logging.error(
                f'Google refused the transcription job of chunk {chunk.index} '
                f'of version {chunk.version_uuid}: {err}'
            )
            # Refused again, until the request or the credentials are fixed
            return JobReport(
                'failed',
                error=f'Transcription failed with error {err}',
                retryable=False,
            )
        except ResourceExhausted as err:
            retry_after = get_google_retry_after_seconds(err)
            logging.warning(
                'Google transcription quota was exhausted while starting chunk '
                f'{chunk.index} of version {chunk.version_uuid}, '
                f'retry_after={retry_after}: {err}'
            )
            raise ServiceQuotaExceededError(retry_after=retry_after) from err
        except DeadlineExceeded as err:
            # Google may have started the job anyway, without telling its
            # name. Failed, so the next attempt writes to a folder of its own
            # instead of next to that job's results
            logging.error(
                f'Google timed out while starting chunk {chunk.index} of '
                f'version {chunk.version_uuid}: {err}'
            )
            return JobReport('failed', error=f'Transcription failed with error {err}')
        except (GoogleAPIError, GoogleCloudError) as err:
            # Google could not be reached: no job was started
            logging.error(
                f'Google infrastructure error while starting chunk {chunk.index} '
                f'of version {chunk.version_uuid}: {err}'
            )
            return JobReport('in_progress')
        except Exception as err:
            # Failed as the check of a job does, so the chunk is retried and
            # keeps the error
            logging.exception(
                f'Could not start the transcription job of chunk {chunk.index} '
                f'of version {chunk.version_uuid}'
            )
            return JobReport('failed', error=f'Transcription failed with error {err}')
        return JobReport('in_progress', service_id=operation.operation.name)

    def check_chunk(self, chunk) -> JobReport:
        """
        Ask Google about the batch job of `chunk`, in the location it runs in
        """
        return self._check_batch_operation(
            chunk.service_id,
            self._get_operation_location(chunk.service_id),
            self._get_chunk_output_prefix(chunk),
        )

    def cancel_chunk(self, service_id: str) -> None:
        self.cancel_google_operation(service_id)

    def charge_usage(self, seconds: int) -> None:
        self.update_counters(seconds)

    def delete_chunk_files(self, file_paths: list[str]) -> None:
        """
        Delete the folder each chunk file is in

        A chunk's folder holds its audio file and Google's results of every
        attempt at it (see `_get_chunk_output_prefix()`), so emptying the
        folder removes both.

        The folder is taken from the saved path, not from the settings, so it
        is still found if `ASR_MT_GOOGLE_STORAGE_BUCKET_PREFIX` changes while
        the run is going.
        """
        folders = {
            posixpath.dirname(file_path.removeprefix('gs://').partition('/')[2])
            for file_path in file_paths
        }
        for folder in sorted(folders):
            if not folder:
                # A file at the root of the bucket: its folder is the whole
                # bucket, never deleted
                continue
            # Within the folder only: a bare prefix would also match its
            # siblings sharing the same start
            for blob in self.bucket.list_blobs(prefix=f'{folder}/'):
                try:
                    blob.delete()
                except NotFound:
                    # Deleted meanwhile, e.g. by another caller ending the run
                    pass

    @staticmethod
    def _get_chunk_output_prefix(chunk) -> str:
        """
        Where the batch job of the current attempt at `chunk` writes its
        results: next to the chunk file, one folder per attempt, so a late
        attempt is never read as another's

        Taken from the file's path, not from
        `ASR_MT_GOOGLE_STORAGE_BUCKET_PREFIX`, so that changing that prefix
        mid-run still finds it. The bucket is always `GS_BUCKET_NAME`'s
        """
        _, _, file_name = chunk.file_path.removeprefix('gs://').partition('/')
        return f'{posixpath.splitext(file_name)[0]}/{chunk.retry_count}'

    def _get_google_language_config(self, requested_language: str):
        """
        Resolve the speech configuration for the user request
        """
        try:
            transcription_lang_service = TranscriptionService.objects.get(
                code=self.SERVICE_CODE
            )
        except TranscriptionService.DoesNotExist:
            raise GoogleTranscriptionServiceNotConfigured(
                'Google transcription service is not configured.'
            )
        return transcription_lang_service.get_configuration(requested_language)

    def _get_speech_config(self, requested_language: str) -> SpeechConfig:
        """
        Resolve how Google is asked to transcribe `requested_language`

        Raises `GoogleTranscriptionServiceNotConfigured` or
        `LanguageNotSupported`, which `process_data()` turns into a `failed`
        result
        """
        language_config = self._get_google_language_config(requested_language)
        language_code = language_config.language_code

        # Apply any configured language-code override before sending the
        # request to Google Speech-to-Text
        #
        # This allows temporary workarounds for Google side issues (for
        # example, mapping 'sw' to 'auto') without changing Kobo's language
        # definitions or requiring a code deployment
        asr_overrides = get_asr_language_code_overrides()
        if language_code in asr_overrides:
            override_value = asr_overrides[language_code]
            logging.info(
                'Applying ASR language override: %s -> %s',
                language_code,
                override_value,
            )
            language_code = override_value

        return SpeechConfig(
            language_code=language_code,
            model=language_config.model_code or DEFAULT_SPEECH_MODEL,
            location=(
                get_speech_location_for_model(language_config.model_code)
                or language_config.location_code
                or get_speech_location_for_region()
            ),
        )

    def _get_batch_paths(self, xpath: str, source_lang: str) -> tuple[str, str]:
        """
        Build deterministic GCS paths for the input file and batch output
        """
        base_dir = self._get_storage_dir('speech-v2', xpath, source_lang)
        return (
            posixpath.join(base_dir, 'input.flac'),
            posixpath.join(base_dir, 'output'),
        )

    def _cleanup_batch_files(self, xpath: str, source_lang: str) -> None:
        """
        Remove previous input/output files for the same submission/xpath/language

        Retranscriptions reuse the same deterministic prefix, so stale JSON
        files must be deleted first to avoid concatenating old transcripts.
        """
        input_path, output_prefix = self._get_batch_paths(xpath, source_lang)
        for prefix in (input_path, output_prefix):
            for blob in self.bucket.list_blobs(prefix=prefix):
                blob.delete()

    def _get_speech_client(self, location: str):
        """
        Create a Speech client bound to the configured regional endpoint
        """
        return speech.SpeechClient(
            credentials=self.credentials,
            client_options=client_options.ClientOptions(
                api_endpoint=f'{location}-speech.googleapis.com'
            ),
        )

    def _get_recognizer_name(self, location: str) -> str:
        """
        Return the implicit recognizer path used by Speech-to-Text v2.
        """
        return (
            f'projects/{constance.config.ASR_MT_GOOGLE_PROJECT_ID}/'
            f'locations/{location}/recognizers/_'
        )

    def _batch_recognize(
        self, input_uri: str, output_prefix: str, config: SpeechConfig
    ):
        """
        Submit a batch job transcribing the file at `input_uri`, whose results
        Google writes under `output_prefix`, and return its operation

        Callers check `SPEECH_BATCH_RECOGNIZE_QUOTA` first, before anything
        they do to prepare the job
        """
        request = speech.BatchRecognizeRequest(
            recognizer=self._get_recognizer_name(config.location),
            config=speech.RecognitionConfig(
                auto_decoding_config=speech.AutoDetectDecodingConfig(),
                language_codes=[config.language_code],
                model=config.model,
                features=speech.RecognitionFeatures(
                    # chirp_3, chirp_2, and chirp support automatic punctuation
                    # for all languages. 'long' does not support it for several
                    # languages, including the 6 legacy African languages
                    # (Kinyarwanda, Swati, Southern Sotho, Tswana, Tsonga, Venda),
                    # and will return a 400 error if enabled
                    enable_automatic_punctuation=(config.model != 'long'),
                ),
            ),
            files=[speech.BatchRecognizeFileMetadata(uri=input_uri)],
            recognition_output_config=speech.RecognitionOutputConfig(
                gcs_output_config=speech.GcsOutputConfig(
                    uri=f'{self._get_gcs_uri(output_prefix)}/'
                )
            ),
        )
        speech_client = self._get_speech_client(config.location)
        return speech_client.batch_recognize(request=request)

    def cancel_google_operation(self, operation_name: str) -> None:
        """
        Cancel a previously started Google long-running operation
        """
        speech_client = self._get_speech_client(
            self._get_operation_location(operation_name)
        )
        speech_client.transport.operations_client.cancel_operation(name=operation_name)

    @staticmethod
    def _get_operation_location(operation_name: str) -> str:
        """
        Return the location a long-running operation runs in, read from its
        name, which for STT v2 follows the pattern:
            projects/{project}/locations/{location}/operations/{id}
        """
        parts = operation_name.split('/')
        try:
            return parts[parts.index('locations') + 1]
        except (ValueError, IndexError):
            return get_speech_location_for_region()

    def _get_operation_payload(
        self,
        operation_name: str,
        speech_location: str,
    ) -> dict:
        """
        Poll the Google long-running operation backing the batch request
        """
        speech_client = self._get_speech_client(speech_location)
        operation = speech_client.transport.operations_client.get_operation(
            operation_name
        )
        return MessageToDict(
            operation._pb if hasattr(operation, '_pb') else operation,
            preserving_proto_field_name=True,
        )

    def _extract_per_file_error(self, response) -> str | None:
        """
        Return a user-facing error message if Google's BatchRecognizeResponse
        reports a per-file error, otherwise None

        In Speech-to-Text v2 batch mode, an operation can complete successfully
        (`done=True`, no top-level error) while individual input files fail with
        reasons stored in `response.results[<uri>].error`. Google does not write
        a JSON output file for those inputs, so callers that only inspect GCS
        will see a missing-result condition without knowing the cause.

        Accepts either a `BatchRecognizeResponse` proto (as returned directly
        by `operation.result()`) or a dict (from the polling path, where the
        payload is already converted via `MessageToDict`).
        """
        if not response:
            return None

        # Normalise proto message to dict.
        if hasattr(response, 'DESCRIPTOR') or hasattr(response, '_pb'):
            response = MessageToDict(
                response._pb if hasattr(response, '_pb') else response,
                preserving_proto_field_name=True,
            )

        if not isinstance(response, dict):
            return None

        results = response.get('results') or {}
        for file_result in results.values():
            if not isinstance(file_result, dict):
                continue
            error = file_result.get('error')
            if not error:
                continue
            if isinstance(error, dict):
                return error.get('message') or str(error)
            return str(error)
        return None

    def _read_batch_result(self, output_prefix: str) -> str:
        """
        Read the completed transcript from the JSON files a batch job wrote
        under `output_prefix` in GCS
        """
        transcript_parts = []
        found_json_result = False
        blobs = sorted(
            # Within the folder only, as `_batch_recognize()` names it: a bare
            # prefix would also match its siblings sharing the same start
            self.bucket.list_blobs(prefix=f'{output_prefix}/'),
            key=lambda blob: blob.name,
        )
        for blob in blobs:
            if not blob.name.endswith('.json'):
                continue

            found_json_result = True
            transcript = self.adapt_response(json.loads(blob.download_as_text()))
            if transcript:
                transcript_parts.append(transcript)

        if not found_json_result:
            raise TranscriptionResultNotFound(
                'No transcription JSON result files were found in Google Cloud Storage.'
            )

        return ' '.join(transcript_parts).strip()

    def _get_bulk_action_item(self, bulk_action_uid: str | None):
        """
        Retrieve the `SubsequenceBulkActionItem` associated with this submission

        Returns the matching database record using the parent bulk action UID
        and the submission root UUID. This allows bulk transcriptions to track
        their Google operations in the database rather than falling back to cache.
        """
        if not bulk_action_uid:
            return None

        try:
            SubsequenceBulkActionItem = apps.get_model(  # noqa: N806
                'subsequences',
                'SubsequenceBulkActionItem',
            )
        except LookupError:
            logging.info(
                'bulk_action_uid was provided but the SubsequenceBulkActionItem '
                'model could not be loaded, using cache fallback'
            )
            return None

        try:
            return SubsequenceBulkActionItem.objects.get(
                parent__uid=bulk_action_uid,
                submission_root_uuid=self.submission_root_uuid,
            )
        except SubsequenceBulkActionItem.DoesNotExist:
            logging.warning(
                'No SubsequenceBulkActionItem found for '
                f'{bulk_action_uid=}, {self.submission_root_uuid=}'
            )
            return None

    def _get_operation_reference(
        self,
        xpath: str,
        source_lang: str,
        bulk_action_item,
    ) -> str | None:
        """
        Fetch the persisted Google operation id from bulk storage or cache
        """
        from ...models import PENDING_OPERATION_MARKER

        if (
            bulk_action_item
            and bulk_action_item.service_id
            and bulk_action_item.service_id != PENDING_OPERATION_MARKER
        ):
            return bulk_action_item.service_id

        cache_key = self._get_cache_key(xpath, source_lang, target_lang=None)
        return cache.get(cache_key)

    def _save_operation_reference(
        self,
        xpath: str,
        source_lang: str,
        bulk_action_item,
        operation_name: str,
    ) -> None:
        """
        Persist the operation id so later polls can resume the same job
        """
        if bulk_action_item:
            bulk_action_item.service_id = operation_name
            bulk_action_item.save(update_fields=['service_id', 'date_modified'])
            return

        cache_key = self._get_cache_key(xpath, source_lang, target_lang=None)
        cache.set(cache_key, operation_name, timeout=GOOGLE_CACHE_TIMEOUT)

    def _clear_operation_reference(
        self,
        xpath: str,
        source_lang: str,
        bulk_action_item,
    ) -> None:
        """
        Remove the stored operation id after completion or terminal failure.
        """
        if bulk_action_item:
            bulk_action_item.service_id = ''
            bulk_action_item.save(update_fields=['service_id', 'date_modified'])
            return

        cache_key = self._get_cache_key(xpath, source_lang, target_lang=None)
        cache.delete(cache_key)

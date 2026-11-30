from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from tempfile import TemporaryDirectory
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F, QuerySet
from django.utils import timezone

from kobo.apps.openrosa.apps.logger.models.attachment import Attachment
from kobo.celery import celery_app
from kpi.exceptions import AudioDurationUnknownError, FFMpegException
from kpi.utils.audio_chunking import ChunkRange, convert_and_plan_chunks
from kpi.utils.audio_duration import get_audio_duration
from kpi.utils.ffmpeg import cut_audio
from kpi.utils.log import logging
from ..constants import (
    CANCELLED_ERROR,
    CHARGE_LOCK_TIMEOUT,
    SUBSEQUENCES_ASYNC_CACHE_KEY,
    TIMED_OUT_ERROR,
    TRANSCRIPTION_FAILED_ERROR,
    UNIQUE_TRANSCRIPTION_CHUNK_PER_VERSION,
    TranscriptionChunkStatus,
)
from ..exceptions import ChunkStorageError, ChunkStorageRefusedError


@dataclass(frozen=True)
class JobReport:
    """
    What a transcription engine reports on one of its jobs

    `status` is `in_progress`, `complete` with `transcript`, or `failed` with
    `error`, a message for the user. `service_id` is the engine's own name
    for a job it was sent, enough to check on it and to cancel it.
    `retryable` tells whether the job may succeed if started again: not when
    e.g. the engine's credentials are refused
    """

    status: str
    service_id: str | None = None
    transcript: str | None = None
    error: str | None = None
    retryable: bool = True


class ChunkedTranscriptionEngine(ABC):
    """
    A transcription service that can be sent a long recording in chunks

    The chunking code never talks to Google (or any other service) directly:
    it only calls the methods below, and each service fills them in its own
    way. Adding a new service, e.g. Gemini, then means writing one class,
    without touching the chunking code.

    The methods are abstract on purpose: a service that forgets one fails as
    soon as it is created, instead of quietly never charging the user or never
    deleting its files.
    """

    @property
    @abstractmethod
    def CHUNK_HARD_LIMIT_SECONDS(self) -> float:  # noqa: N802
        """
        Longest chunk, in seconds, the engine accepts in one request. Each
        engine sets it as a class attribute, which overrides this property
        """

    @abstractmethod
    def store_chunk_file(self, local_path: str, version_uuid: str, index: int) -> str:
        """
        Upload the chunk file at `local_path` to where the engine reads it,
        and return that location

        The location depends only on `version_uuid` and `index`, so preparing
        the same run again replaces its files instead of leaving copies.
        Raise `ChunkStorageError` when storage cannot be reached, and the
        chunks are prepared again on the next poll. Raise
        `ChunkStorageRefusedError` when storage refuses the file, and the run
        fails: preparing it again would be refused the same way
        """

    @abstractmethod
    def start_chunk(self, chunk, config: Any) -> JobReport:
        """
        Send the file of `chunk` to be transcribed, as `config`, the engine's
        own settings for the run, says

        Report `in_progress` with the job's `service_id` once sent, or
        `complete` when the engine transcribes it at once. `in_progress`
        without a `service_id` means it could not be sent, for a reason that
        may pass: it is sent again on the next poll, as the same attempt.
        Each attempt (`chunk.retry_count`) keeps its results apart from the
        others', so a late one is never read as another's. A quota error is
        raised, as for any other job, and the poll is retried later
        """

    @abstractmethod
    def check_chunk(self, chunk) -> JobReport:
        """
        Report on the job `chunk.service_id`, with its transcript once
        complete. A quota error is raised, as in `start_chunk()`
        """

    @abstractmethod
    def cancel_chunk(self, service_id: str) -> None:
        """
        Ask the engine to stop the job `service_id`, as far as it can

        Nothing depends on it, as the results of a job given up on are never
        read: it only saves the cost of the rest of the job
        """

    @abstractmethod
    def charge_usage(self, seconds: int) -> None:
        """
        Charge the owner of the recording for `seconds` of transcription

        Called once per run, once every chunk is transcribed: a run that ends
        any other way is never charged

        It runs in a database transaction, and a failure must raise: whatever
        it wrote is then undone, and the run is charged again on the next
        poll. So it should only write to the database, never to a service
        that a rollback cannot undo
        """

    @abstractmethod
    def delete_chunk_files(self, file_paths: list[str]) -> None:
        """
        Delete the chunk files of a run that has ended

        `file_paths` are the paths `store_chunk_file()` returned. Also delete
        anything the service saved next to them, such as its results.

        Called once per run, whether it succeeded, failed or was cancelled.
        It may raise: the caller logs the error and the run still ends.
        """


@dataclass(frozen=True)
class ChunkedTranscriptionRun:
    """
    One run of a chunked transcription, the run being the `in_progress`
    version identified by `version_uuid`

    How a run goes: the launch only replies `in_progress`. The first poll
    cuts the recording into chunks and uploads them, later polls send them to
    the service one by one, and the poll that finds them all transcribed joins
    them into one transcript, see `_merge()`.

    Rows are matched on that version, not only on the submission and
    question: they are kept after the merge, so a run launched after a delete
    must not take the previous run's rows for its own.
    """

    asset: 'kpi.models.Asset'
    submission_uuid: str
    question_xpath: str
    version_uuid: str | None

    def get_status(
        self, engine: ChunkedTranscriptionEngine, config: Any
    ) -> dict | None:
        """
        Return where this run stands, or `None` when it has no chunks yet

        Called by the poll, in a Celery worker, it also moves the run forward:
        the chunks are sent in order, each once the one before is
        transcribed, and a chunk that fails is sent again on its own, up to
        `TRANSCRIPTION_CHUNK_MAX_RETRIES` times. Once every chunk is
        transcribed, it returns them merged as one `complete` transcript, see
        `_merge()`. `config` is passed on to `engine.start_chunk()`
        """
        # A run without a version has no rows to look for: `start()` never
        # saves any for it
        if not self.version_uuid:
            return None
        if not celery_app.current_worker_task:
            # Only the poll moves the run forward or ends it. A repeated web
            # request doing so too would race it for the same chunks
            return {'status': 'in_progress'} if self._chunks().exists() else None

        chunks = list(self._chunks().defer('transcript'))
        if not chunks:
            return None

        # Ended, but polled again (e.g. by a second poll). A failure is
        # looked for first: it cancels the chunks after it, and is what ended
        # the run
        if any(chunk.status == TranscriptionChunkStatus.FAILED for chunk in chunks):
            return _failed(TRANSCRIPTION_FAILED_ERROR)
        if any(chunk.status == TranscriptionChunkStatus.CANCELLED for chunk in chunks):
            return _failed(CANCELLED_ERROR)

        for chunk in chunks:
            if chunk.status == TranscriptionChunkStatus.COMPLETE:
                continue
            if chunk.status == TranscriptionChunkStatus.IN_PROGRESS:
                status = self._check(engine, chunk)
            else:
                status = self._send(engine, chunk, config)
            # `None` only when this chunk was just transcribed: go on to the
            # next one in the same poll
            if status is not None:
                return status

        # Every chunk is transcribed: merging them ends the run
        return self._merge(engine)

    def start(
        self,
        engine: ChunkedTranscriptionEngine,
        attachment: Attachment,
        *,
        is_launch: bool,
    ) -> dict:
        """
        Prepare the chunks of this run, unless this call is not the place to

        Never charges usage and never calls the transcription service: usage
        is charged once every chunk is transcribed, see `_merge()`.
        """
        if not self.version_uuid:
            # Rows saved without it could never be found again
            logging.error(
                'Cannot start a chunked transcription without a version: '
                f'{self.submission_uuid=}, {self.question_xpath=}'
            )
            return {'status': 'failed', 'error': 'Transcription could not be started'}

        if is_launch or not celery_app.current_worker_task:
            # Converting a long recording takes minutes: the launch replies at
            # once and the poll it scheduled does the work, in a Celery worker.
            # A repeated web request finds the same poll already scheduled
            return {'status': 'in_progress'}

        try:
            chunks = self._prepare_chunks(engine, attachment)
        except (AudioDurationUnknownError, FFMpegException):
            logging.exception(
                f'Could not prepare transcription chunks for attachment '
                f'{attachment.pk}'
            )
            return {
                'status': 'failed',
                'error': 'Transcription failed: the audio file could not be processed',
            }
        except ChunkStorageError:
            logging.exception(
                f'Could not store transcription chunks for attachment '
                f'{attachment.pk}, they are prepared again on the next poll'
            )
            return {'status': 'in_progress'}
        except ChunkStorageRefusedError:
            # Logged in full, but kept out of the version: the storage error
            # names the bucket and the account it was refused to
            logging.exception(
                f'Storage refused the transcription chunks for attachment '
                f'{attachment.pk}'
            )
            return {
                'status': 'failed',
                'error': 'Transcription failed: the audio file could not be stored',
            }

        self._save_chunks(chunks)
        return {'status': 'in_progress'}

    def cancel(self, get_engine: Callable[[], ChunkedTranscriptionEngine]) -> None:
        """
        End this run without a transcript: chunks not transcribed yet are
        never sent, the jobs of those being transcribed are stopped, and the
        chunk files are deleted

        Called whenever a run ends other than by its merge: a chunk out of
        retries, a cancelled bulk action, or a poll giving up on the run.
        `get_engine` is only called when there is a job to stop or a file to
        delete, so cancelling a run that has neither (e.g. its chunks are not
        prepared yet) never connects to the engine. Never raises because of
        the engine: the run is cancelled either way, the jobs only cost more
        if left running, and the files are left to the bucket's own clean-up

        The rows are locked while they are marked: a poll sending one of them
        at that moment waits, then finds it cancelled and stops the job it
        has just started
        """
        # A run without a version has no rows to cancel: `start()` never saves
        # any for it
        if not self.version_uuid:
            return
        now = timezone.now()
        with transaction.atomic():
            running = list(
                self._chunks()
                .select_for_update()
                .filter(
                    status__in=[
                        TranscriptionChunkStatus.PENDING,
                        TranscriptionChunkStatus.IN_PROGRESS,
                    ]
                )
                .values_list('pk', 'service_id')
            )
            if running:
                self._chunks().filter(pk__in=[pk for pk, _ in running]).update(
                    status=TranscriptionChunkStatus.CANCELLED,
                    ended_at=now,
                    date_modified=now,
                )

        # Once the rows are committed, so no lock is held while the engine is
        # called. The files of every chunk are deleted, not only of those
        # still running: the run is over, whatever state its chunks are in
        service_ids = [service_id for _, service_id in running if service_id]
        file_paths = self._file_paths()
        if not service_ids and not file_paths:
            return
        try:
            engine = get_engine()
        except Exception:
            logging.exception(
                f'Could not reach the engine to end version {self.version_uuid}: '
                f'jobs {service_ids} are left running and its chunk files are '
                'left in storage'
            )
            return
        # The jobs first, so none is left reading a file deleted under it
        for service_id in service_ids:
            self._cancel_job(engine, service_id)
        self._delete_files(engine, file_paths)

    def _send(
        self,
        engine: ChunkedTranscriptionEngine,
        chunk,
        config: Any,
    ) -> dict | None:
        """
        Send `chunk` to the engine, and save that it was

        Returns `None` only if the engine transcribed it at once
        """
        report = engine.start_chunk(chunk, config)

        if report.status == TranscriptionChunkStatus.COMPLETE:
            return self._complete(chunk, report.transcript, started_at=timezone.now())
        if report.status == TranscriptionChunkStatus.FAILED:
            return self._retry_or_fail(
                engine, chunk, report.error, retryable=report.retryable
            )
        if not report.service_id:
            logging.info(
                f'Transcription chunk {chunk.index} of version '
                f'{self.version_uuid} could not be sent, it is sent again on '
                'the next poll'
            )
            return {'status': 'in_progress'}

        if not self._transition(
            chunk,
            status=TranscriptionChunkStatus.IN_PROGRESS,
            service_id=report.service_id,
            started_at=timezone.now(),
        ):
            # Another poll sent this chunk first: the job just started is one
            # too many
            self._cancel_job(engine, report.service_id)
        return {'status': 'in_progress'}

    def _check(self, engine: ChunkedTranscriptionEngine, chunk) -> dict | None:
        """
        Ask the engine about the job of `chunk`, sent earlier, and save what
        became of it

        Returns `None` only if the chunk is now transcribed. A job that is not
        done by `TRANSCRIPTION_CHUNK_TIMEOUT` is given up on. The engine is
        asked first, so a late poll never gives up on a job that has finished
        """
        report = engine.check_chunk(chunk)

        if report.status == TranscriptionChunkStatus.COMPLETE:
            return self._complete(chunk, report.transcript)
        if report.status == TranscriptionChunkStatus.FAILED:
            return self._retry_or_fail(
                engine, chunk, report.error, retryable=report.retryable
            )

        timeout = timedelta(seconds=settings.TRANSCRIPTION_CHUNK_TIMEOUT)
        if timezone.now() < chunk.started_at + timeout:
            return {'status': 'in_progress'}
        return self._retry_or_fail(engine, chunk, TIMED_OUT_ERROR, stop_job=True)

    def _complete(self, chunk, transcript: str, **changes) -> dict | None:
        """
        Save the transcript of `chunk`, and return `None` to go on to the next
        chunk, unless another poll moved this one on meanwhile
        """
        if self._transition(
            chunk,
            status=TranscriptionChunkStatus.COMPLETE,
            transcript=transcript,
            ended_at=timezone.now(),
            **changes,
        ):
            return None
        # Where it stands is unknown here: the next poll reads it again,
        # before anything is sent after it
        return {'status': 'in_progress'}

    def _retry_or_fail(
        self,
        engine: ChunkedTranscriptionEngine,
        chunk,
        error: str,
        *,
        retryable: bool = True,
        stop_job: bool = False,
    ) -> dict:
        """
        Put `chunk` back to be sent again on the next poll, as a new attempt,
        or fail the run once it is not worth it or `chunk` ran out of retries

        `stop_job` cancels the job of `chunk`, given up on while still running
        """
        retry = (
            retryable and chunk.retry_count < settings.TRANSCRIPTION_CHUNK_MAX_RETRIES
        )
        if retry:
            changes = {
                'status': TranscriptionChunkStatus.PENDING,
                'retry_count': F('retry_count') + 1,
                'service_id': None,
            }
        else:
            changes = {
                'status': TranscriptionChunkStatus.FAILED,
                'ended_at': timezone.now(),
            }
        if not self._transition(chunk, failure_error=error, **changes):
            # Another poll moved the chunk on meanwhile, and decides instead
            return {'status': 'in_progress'}

        if stop_job:
            self._cancel_job(engine, chunk.service_id)
        logging.warning(
            f'Transcription chunk {chunk.index} of version {self.version_uuid} '
            f'failed at attempt {chunk.retry_count + 1}, '
            f'{"sent again" if retry else "the run fails"}: {error}'
        )
        if retry:
            return {'status': 'in_progress'}

        # The chunks after it are never sent, and the files are deleted
        self.cancel(lambda: engine)
        return _failed(TRANSCRIPTION_FAILED_ERROR)

    def _merge(self, engine: ChunkedTranscriptionEngine) -> dict:
        """
        Return the transcripts of every chunk joined in order, as the
        `complete` result of this run, charging the recording once

        Only the caller that takes `charge_lock_key` charges and deletes the
        chunk files. If the charge fails, the lock is given back and the next
        poll charges instead
        """
        rows = list(
            self._chunks()
            .order_by('index')
            .values_list('status', 'transcript', 'end_offset')
        )
        # Read again: the chunks read by `get_status()` do not hold the
        # transcripts, nor the status of those it has just transcribed
        if not rows or any(
            status != TranscriptionChunkStatus.COMPLETE for status, _, _ in rows
        ):
            return {'status': 'in_progress'}

        # Joined the way a whole file's results are. A chunk without speech
        # has an empty transcript, and adds nothing
        value = ' '.join(
            transcript.strip()
            for _, transcript, _ in rows
            if transcript and transcript.strip()
        )

        lock_key = self.charge_lock_key
        claimed = False
        try:
            claimed = cache.add(lock_key, 1, timeout=CHARGE_LOCK_TIMEOUT)
            if claimed:
                _, _, converted_length = rows[-1]
                seconds = self._billable_seconds(converted_length=converted_length)
                # All or nothing: a charge failing part way (e.g. the usage
                # limit check, run once the usage is counted) leaves nothing
                # counted, so the next poll can charge again without charging
                # twice
                with transaction.atomic():
                    engine.charge_usage(seconds)
        except Exception:
            # Failing the run here would throw its transcript away: the next
            # poll charges it instead
            logging.exception(
                f'Could not charge the chunked transcription of version '
                f'{self.version_uuid}, it is charged on the next poll'
            )
            if claimed:
                self._release(lock_key)
            return {'status': 'in_progress'}

        if claimed:
            logging.info(
                f'Merged {len(rows)} transcription chunk(s) of version '
                f'{self.version_uuid}'
            )
            self._delete_files(engine, self._file_paths())
        return {'status': 'complete', 'value': value}

    @property
    def charge_lock_key(self) -> str:
        """
        The cache key that makes sure this run is charged only once

        More than one caller can find the same run fully transcribed (two
        polls, or the bulk watchdog starting the item again), and each would
        charge the user. So before charging, a caller adds this key to the
        cache. Adding a key that already exists fails, even when two callers
        try at the same moment (Redis `SET NX`), so only the first one
        charges. The others return the same transcript without charging.
        """
        return '::'.join(
            [SUBSEQUENCES_ASYNC_CACHE_KEY, 'chunked-run-charge', self.version_uuid]
        )

    def _billable_seconds(self, *, converted_length: float) -> int:
        """
        The length of the recording to charge, the same as for one sent whole:
        its duration as its file states it, in whole seconds

        Known for any chunked run, as it is how the launch found the recording
        too long. Should it no longer be (e.g. the submission was deleted
        meanwhile), the length of the converted audio is charged: the two
        differ by a fraction of a second
        """
        try:
            duration = get_audio_duration(self._get_attachment())
        except Exception:
            logging.warning(
                f'Could not read the duration of the recording of version '
                f'{self.version_uuid}, its converted length is charged',
                exc_info=True,
            )
            duration = None
        return int(converted_length if duration is None else duration)

    def _get_attachment(self) -> Attachment:
        return self.asset.deployment.get_attachment(
            self.submission_uuid, self.asset.owner, xpath=self.question_xpath
        )

    def _release(self, lock_key: str) -> None:
        """
        Release the claim to charge, without ever failing. Should the cache be
        unreachable, the claim expires and the run is never charged: the user
        is never charged twice
        """
        try:
            cache.delete(lock_key)
        except Exception:
            logging.exception(
                f'Could not release the charge of version {self.version_uuid}'
            )

    def _file_paths(self) -> list[str]:
        return list(
            self._chunks()
            .exclude(file_path='')
            .order_by('index')
            .values_list('file_path', flat=True)
        )

    def _delete_files(
        self, engine: ChunkedTranscriptionEngine, file_paths: list[str]
    ) -> None:
        """
        Delete the chunk files at `file_paths`, without ever failing: the run
        has ended either way, and what is left is removed by the bucket's own
        clean-up
        """
        if not file_paths:
            return
        try:
            engine.delete_chunk_files(file_paths)
        except Exception:
            logging.exception(
                f'Could not delete the chunk files of version {self.version_uuid}'
            )

    def _transition(self, chunk, **changes) -> bool:
        """
        Save `changes` to the row of `chunk`, only while it is still the same
        attempt in the same state as when it was read, and tell whether it was

        Another poll of the same run (e.g. a second one, scheduled by the bulk
        watchdog) may have moved it on meanwhile. Its view is then the right
        one, and this one must not overwrite it
        """
        return bool(
            self._chunks()
            .filter(
                pk=chunk.pk,
                status=chunk.status,
                retry_count=chunk.retry_count,
                service_id=chunk.service_id,
            )
            .update(date_modified=timezone.now(), **changes)
        )

    def _cancel_job(self, engine: ChunkedTranscriptionEngine, service_id: str) -> None:
        """
        Stop the job `service_id` if the engine can, without ever failing: its
        results are not read anyway
        """
        try:
            engine.cancel_chunk(service_id)
        except Exception:
            logging.exception(
                f'Could not cancel transcription job {service_id} of version '
                f'{self.version_uuid}'
            )

    def _chunks(self) -> QuerySet:
        # Imported here: the models module imports the actions, which import
        # the services that import this module
        from ..models import TranscriptionChunk

        return TranscriptionChunk.objects.filter(
            version_uuid=self.version_uuid,
            asset=self.asset,
            submission_uuid=self.submission_uuid,
            question_xpath=self.question_xpath,
        )

    def _prepare_chunks(
        self, engine: ChunkedTranscriptionEngine, attachment: Attachment
    ) -> list[tuple[ChunkRange, str]]:
        """
        Convert the recording, plan its cuts, then cut and upload each chunk

        Returns each chunk's range with where it was uploaded. The local files
        live in a temporary directory removed on the way out, whatever happens.
        Each chunk is deleted once uploaded, so that at most one sits next to
        the converted recording at any time.

        If it fails part-way, the chunks already uploaded are deleted: no row
        points to them, as the rows are saved only once every chunk is
        uploaded. Except when storage could not be reached: the next poll
        prepares the run again and replaces them, at the same places.
        """
        timeout = settings.TRANSCRIPTION_SILENCE_DETECT_TIMEOUT
        started = time.monotonic()
        with TemporaryDirectory() as work_dir:
            source_path = os.path.join(work_dir, 'source.flac')
            ranges = convert_and_plan_chunks(
                attachment, source_path, engine.CHUNK_HARD_LIMIT_SECONDS
            )
            planned = time.monotonic()

            chunks = []
            try:
                for chunk in ranges:
                    chunk_path = os.path.join(work_dir, f'chunk_{chunk.index:03d}.flac')
                    cut_audio(source_path, chunk.start, chunk.end, chunk_path, timeout)
                    chunks.append(
                        (
                            chunk,
                            engine.store_chunk_file(
                                chunk_path, self.version_uuid, chunk.index
                            ),
                        )
                    )
                    os.remove(chunk_path)
            except ChunkStorageError:
                raise
            except Exception:
                # Anything else ends the run
                self._delete_files(engine, [file_path for _, file_path in chunks])
                raise
        finished = time.monotonic()

        # Kept in the logs so the stages can be timed when the estimate is
        # improved
        logging.info(
            'Prepared %d transcription chunk(s) for attachment %s in %.1fs: '
            'converted and planned in %.1fs, cut and uploaded in %.1fs',
            len(chunks),
            attachment.pk,
            finished - started,
            planned - started,
            finished - planned,
        )
        return chunks

    def _save_chunks(self, chunks: list[tuple[ChunkRange, str]]) -> None:
        """
        Save one `pending` row per chunk, all in one statement

        The rows are saved last, once every file is uploaded: a run that fails
        part-way leaves no rows, and the next poll prepares it again. If
        another worker saved this run's rows first, they are kept as they are
        """
        from ..models import TranscriptionChunk

        rows = [
            TranscriptionChunk(
                asset=self.asset,
                submission_uuid=self.submission_uuid,
                question_xpath=self.question_xpath,
                version_uuid=self.version_uuid,
                index=chunk.index,
                start_offset=chunk.start,
                end_offset=chunk.end,
                file_path=file_path,
            )
            for chunk, file_path in chunks
        ]
        try:
            # Its own savepoint, so a lost race never breaks a surrounding
            # transaction
            with transaction.atomic():
                TranscriptionChunk.objects.bulk_create(rows)
        except IntegrityError as err:
            diagnostic = getattr(err.__cause__, 'diag', None)
            if (
                getattr(diagnostic, 'constraint_name', None)
                != UNIQUE_TRANSCRIPTION_CHUNK_PER_VERSION
            ):
                raise
            logging.info(
                f'Transcription chunks of version {self.version_uuid} were '
                'saved by another worker first'
            )


def _failed(error: str) -> dict:
    """
    Return the result of a run that failed, `error` being the message for the
    user
    """
    return {'status': 'failed', 'error': error}

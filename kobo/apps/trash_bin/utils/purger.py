import logging
import random
import time
from collections.abc import Generator
from contextlib import contextmanager

from constance import config
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from redis.exceptions import LockError

from ..constants import PURGER_SLOT_KEY
from ..models.account import AccountTrash
from ..models.attachment import AttachmentTrash
from ..models.base import TrashPriority
from ..models.project import ProjectTrash
from ..type_aliases import ClaimedTrashRecords, TrashModel

# The trash models in the order that the claim rotates through them
TRASH_MODELS = (AccountTrash, ProjectTrash, AttachmentTrash)


def claim_trash_records(
    first_model_index: int,
) -> tuple[TrashModel, ClaimedTrashRecords] | None:
    """
    Claim the next due trash records, locked until the end of the current
    transaction, and return them with their trash model, or None when nothing
    is due.

    A USER record of any trash model goes before every SYSTEM record. Within a
    priority, the models are tried in turn from `TRASH_MODELS[first_model_index]`,
    and the first one that has due records gives the claim. Records that another
    purger holds are skipped, not waited for.
    """

    for priority in (TrashPriority.USER, TrashPriority.SYSTEM):
        for offset in range(len(TRASH_MODELS)):
            model = TRASH_MODELS[(first_model_index + offset) % len(TRASH_MODELS)]
            if records := model.claim_due_records(priority):
                return model, records

    return None


def count_free_purger_slots() -> int:
    """
    Return the number of purger slots that no purger holds, out of
    `TRASH_BIN_PURGER_SLOTS`.
    """

    return sum(
        1
        for index in range(config.TRASH_BIN_PURGER_SLOTS)
        if not cache.has_key(PURGER_SLOT_KEY.format(index=index))
    )


@contextmanager
def purger_slot() -> Generator[int | None, None, None]:
    """
    Take the first free purger slot and release it on exit.

    Yield the index of the slot, or None when all `TRASH_BIN_PURGER_SLOTS` are
    taken. The slot is a Redis lock whose TTL is the hard time limit of a
    purger, so it frees itself when the purger is killed.
    """

    slot_count = config.TRASH_BIN_PURGER_SLOTS
    lock = None
    slot_index = None
    for index in range(slot_count):
        candidate = cache.lock(
            PURGER_SLOT_KEY.format(index=index),
            timeout=settings.TRASH_BIN_PURGER_TIME_LIMIT,
        )
        if candidate.acquire(blocking=False):
            lock = candidate
            slot_index = index
            break

    if slot_index is None:
        logging.info(f'[trash purger] no free slot out of {slot_count}, exiting')
    else:
        logging.info(f'[trash purger {slot_index}] took slot {slot_index}')

    try:
        yield slot_index
    finally:
        if lock is not None:
            # The lock is taken after the task starts and lasts as long as its
            # hard time limit, so it is still ours here, unless Redis lost the
            # key (restart, eviction). `release()` raises then, and must not
            # hide the purger's own result or error
            try:
                lock.release()
            except LockError as e:
                logging.warning(
                    f'[trash purger {slot_index}] slot was not released: {e}'
                )
            else:
                logging.info(f'[trash purger {slot_index}] released slot {slot_index}')


def run_purger(slot_index: int):
    """
    Claim trash records and delete one chunk of them per transaction, until
    the next chunk could not end within the time budget, nothing is left to
    claim, or `TRASH_BIN_PURGER_SLOTS` drops to `slot_index` or below.

    A chunk starts only if the time spent so far plus the longest chunk so far
    fits in `TRASH_BIN_PURGER_TIME_BUDGET`, so the first chunk always starts.

    A chunk that raises, the soft time limit included, is undone and counted as
    a failure of its records, or only of those that caused the error when their
    trash model can tell, then the purger goes on with the next claim.
    """

    started_at = time.monotonic()
    longest_chunk = 0.0
    chunk_count = 0
    # Each claim starts with the next trash model, from a random one, so that no
    # model waits for another and the purgers spread over all of them
    model_index = random.randrange(len(TRASH_MODELS))

    while _can_start_chunk(slot_index, started_at, longest_chunk):
        chunk_started_at = time.monotonic()
        with transaction.atomic():
            if not (claim := claim_trash_records(model_index)):
                logging.info(f'[trash purger {slot_index}] nothing to claim, exiting')
                break

            model_index = (model_index + 1) % len(TRASH_MODELS)
            trash_model, records = claim
            logging.info(
                f'[trash purger {slot_index}] claimed {len(records)} '
                f'{trash_model._meta.model_name} records'
            )
            # The savepoint undoes the writes of a failed chunk, while the claim
            # keeps the records locked until their failure is committed
            try:
                with transaction.atomic():
                    trash_model.purge_chunk(records)
            except Exception as e:
                logging.exception(
                    f'[trash purger {slot_index}] chunk failed on {len(records)} '
                    f'{trash_model._meta.model_name} records'
                )
                trash_model.record_failure(
                    trash_model.get_failed_records(records, e), _format_error(e)
                )

        chunk_duration = time.monotonic() - chunk_started_at
        longest_chunk = max(longest_chunk, chunk_duration)
        chunk_count += 1
        logging.info(
            f'[trash purger {slot_index}] chunk {chunk_count} took '
            f'{chunk_duration:.1f} s'
        )

    logging.info(
        f'[trash purger {slot_index}] ran {chunk_count} chunks in '
        f'{time.monotonic() - started_at:.1f} s'
    )


def _can_start_chunk(slot_index: int, started_at: float, longest_chunk: float) -> bool:
    """
    Return whether the purger that holds `slot_index` may start a new chunk.
    """

    # A lower slot count takes effect between two chunks
    slot_count = config.TRASH_BIN_PURGER_SLOTS
    if slot_index >= slot_count:
        logging.info(
            f'[trash purger {slot_index}] slot count lowered to {slot_count}, '
            'exiting'
        )
        return False

    elapsed = time.monotonic() - started_at
    budget = settings.TRASH_BIN_PURGER_TIME_BUDGET
    if elapsed + longest_chunk > budget:
        logging.info(
            f'[trash purger {slot_index}] time budget spent: {elapsed:.1f} s '
            f'spent + {longest_chunk:.1f} s longest chunk > {budget} s, exiting'
        )
        return False

    return True


def _format_error(error: Exception) -> str:
    """
    Return the class and the message of `error`, or only its class when it has
    no message.
    """

    message = str(error)
    # The time limit exceptions of Celery print as their `repr()`, which holds
    # no message
    if message and message != repr(error):
        return f'{type(error).__name__}: {message}'

    return type(error).__name__

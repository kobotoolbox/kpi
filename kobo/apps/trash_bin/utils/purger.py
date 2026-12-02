import logging
import time
from collections.abc import Generator
from contextlib import contextmanager

from constance import config
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from redis.exceptions import LockError

from ..constants import PURGER_SLOT_KEY
from ..type_aliases import ClaimedTrashRecords


def claim_trash_records() -> ClaimedTrashRecords:
    """
    Claim the next due trash records, locked until the end of the current
    transaction.

    Nothing can be claimed yet, so the list is always empty.
    """

    return []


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

    lock = None
    slot_index = None
    for index in range(config.TRASH_BIN_PURGER_SLOTS):
        candidate = cache.lock(
            PURGER_SLOT_KEY.format(index=index),
            timeout=settings.TRASH_BIN_PURGER_TIME_LIMIT,
        )
        if candidate.acquire(blocking=False):
            lock = candidate
            slot_index = index
            break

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
                logging.warning(f'Purger slot `{slot_index}` was not released: {e}')


def purge_chunk(records: ClaimedTrashRecords):
    """
    Delete one chunk of the objects of the claimed trash `records`.

    No chunk can be deleted yet.
    """

    raise NotImplementedError


def run_purger(slot_index: int):
    """
    Claim trash records and delete one chunk of them per transaction, until
    the next chunk could not end within the time budget, nothing is left to
    claim, or `TRASH_BIN_PURGER_SLOTS` drops to `slot_index` or below.

    A chunk starts only if the time spent so far plus the longest chunk so far
    fits in `TRASH_BIN_PURGER_TIME_BUDGET`, so the first chunk always starts.
    """

    started_at = time.monotonic()
    longest_chunk = 0.0

    while _can_start_chunk(slot_index, started_at, longest_chunk):
        chunk_started_at = time.monotonic()
        with transaction.atomic():
            records = claim_trash_records()
            if not records:
                return
            purge_chunk(records)
        longest_chunk = max(longest_chunk, time.monotonic() - chunk_started_at)


def _can_start_chunk(slot_index: int, started_at: float, longest_chunk: float) -> bool:
    """
    Return whether the purger that holds `slot_index` may start a new chunk.
    """

    # A lower slot count takes effect between two chunks
    if slot_index >= config.TRASH_BIN_PURGER_SLOTS:
        return False

    elapsed = time.monotonic() - started_at
    return elapsed + longest_chunk <= settings.TRASH_BIN_PURGER_TIME_BUDGET

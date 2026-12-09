from collections import defaultdict
from datetime import datetime, timedelta
from typing import Optional

from constance import config
from django.conf import settings
from django.db import models
from django.utils import timezone

from kpi.models.abstract_models import AbstractTimeStampedModel
from ..purgers.base import BasePurger, ChunkResult
from ..type_aliases import (
    ClaimedTrashRecords,
    ObjectIdentifiers,
    UpdatedQuerySetAndCount,
)


class TrashPriority(models.IntegerChoices):
    """
    Order in which the purgers claim trashed objects: what people trashed goes
    before what the system trashed for storage limits
    """

    USER = 1, 'USER'
    SYSTEM = 2, 'SYSTEM'


class TrashStatus(models.TextChoices):

    PENDING = 'pending', 'PENDING'
    STARTED = 'started', 'STARTED'
    FAILED = 'failed', 'FAILED'
    # Only the old deletion code, which nothing calls, writes these two. They are
    # removed with it, one release after the purgers ship
    IN_PROGRESS = 'in_progress', 'IN PROGRESS'
    RETRY = 'retry', 'RETRY'


class BaseTrash(AbstractTimeStampedModel):

    class Meta:
        abstract = True
        indexes = [
            # Serves the claim of the trash purgers, which reads the records that
            # are not failed, by priority, `empty_now`, then oldest first.
            # `%(class)s` gives each trash model its own index name
            models.Index(
                fields=['priority', 'empty_now', 'date_created'],
                condition=~models.Q(status=TrashStatus.FAILED),
                name='%(class)s_claim_idx',
            ),
        ]

    status = models.CharField(
        max_length=11, choices=TrashStatus, default=TrashStatus.PENDING, db_index=True
    )
    periodic_task = models.OneToOneField(
        'django_celery_beat.PeriodicTask', null=True, on_delete=models.RESTRICT
    )
    request_author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE
    )
    metadata = models.JSONField(default=dict)
    # Help to determine deletion logic in Celery tasks, i.e.: remove vs delete
    # users' accounts.
    # Projects are always deleted entirely, and related Celery tasks ignore this
    # field, but it could be implemented at a later time.
    retain_placeholder = models.BooleanField(default=True)
    # The database defaults let the code of the previous release insert rows
    # after a rollback. Small integers carry no `CHECK` constraint, which would
    # make PostgreSQL read the whole table when the column is added
    priority = models.SmallIntegerField(
        choices=TrashPriority, default=TrashPriority.USER, db_default=1
    )
    # Due right away, whatever the retention and `AUTO_EMPTY_TRASH_BIN` are
    empty_now = models.BooleanField(default=False, db_default=False)
    # Consecutive failed purges, the time when the next one may start, and the
    # error of the last one
    attempts = models.SmallIntegerField(default=0, db_default=0)
    next_attempt_at = models.DateTimeField(null=True)
    last_error = models.TextField(null=True)

    # Name of the Constance setting that holds the retention, in days, of this
    # type of object
    retention_setting: str

    # Number of records of this type that a purger claims, and deletes, in one
    # chunk
    purger_batch_size = 1

    # Class that deletes the objects of the records of this type. The purger
    # that declares this model as its `trash_model` sets it, once
    # `TrashBinAppConfig.ready()` imports the purgers
    purger_class: type[BasePurger]

    @property
    def scheduled_time(self) -> Optional[datetime]:
        """
        Return the time when the object becomes due for deletion, or `None`
        when `AUTO_EMPTY_TRASH_BIN` is off: then, only a superuser empties it.

        An object with `empty_now` is due as soon as it is trashed, even when
        `AUTO_EMPTY_TRASH_BIN` is off. The retention is read from Constance on
        every call, so that a new value applies to every object still in trash.
        """

        if self.empty_now:
            return self.date_created

        if not config.AUTO_EMPTY_TRASH_BIN:
            return None

        retention = getattr(config, self.retention_setting)
        return self.date_created + timedelta(days=retention)

    @classmethod
    def claim_due_records(cls, priority: TrashPriority) -> ClaimedTrashRecords:
        """
        Claim up to `purger_batch_size` due records of `priority`, locked until
        the end of the current transaction. Records that another purger holds
        are skipped, not waited for.

        Records with `empty_now` go first, then the records whose retention has
        passed, oldest first, when `AUTO_EMPTY_TRASH_BIN` is on.
        """

        size = cls.purger_batch_size
        now = timezone.now()
        claimable = (
            cls.objects.exclude(status=TrashStatus.FAILED)
            .filter(
                models.Q(next_attempt_at__isnull=True)
                | models.Q(next_attempt_at__lte=now),
                priority=priority,
            )
            .order_by('date_created')
            .select_for_update(skip_locked=True)
        )

        # Two queries, each in the order of the claim index, so that Postgres
        # stops at the first record that is not due yet. With `empty_now OR
        # date_created <= cutoff`, it would read every record that is not due
        # yet on each claim
        records = list(claimable.filter(empty_now=True)[:size])
        if len(records) < size and config.AUTO_EMPTY_TRASH_BIN:
            retention = getattr(config, cls.retention_setting)
            records += claimable.filter(
                empty_now=False, date_created__lte=now - timedelta(days=retention)
            )[: size - len(records)]

        return records

    @classmethod
    def get_failed_records(
        cls, records: ClaimedTrashRecords, error: Exception
    ) -> ClaimedTrashRecords:
        """
        Return the records of `records` that `error`, raised by their chunk,
        counts as failed: all of them, unless the trash model can tell which
        objects caused it.
        """

        return records

    @classmethod
    def purge_chunk(cls, records: ClaimedTrashRecords) -> ChunkResult:
        """
        Delete one chunk of the objects of the claimed `records`, and return
        what is left to delete.

        On their first claim, the records are only marked as started, and
        nothing is deleted: from then on, they can no longer be put back. Each
        later claim deletes one chunk. Once all the objects are deleted,
        `_on_purged()` runs.

        A chunk that deletes something resets the failures of the records. A
        failed child counts as a failure of the records.
        """

        if not records:
            return ChunkResult.DONE

        not_started_ids = [
            record.pk for record in records if record.status != TrashStatus.STARTED
        ]
        if not_started_ids:
            cls.objects.filter(pk__in=not_started_ids).update(
                status=TrashStatus.STARTED,
                attempts=0,
                next_attempt_at=None,
                date_modified=timezone.now(),
            )
            return ChunkResult.MORE_TO_DO

        result = cls.purger_class(cls._get_purged_objects(records)).process_chunk()
        if result == ChunkResult.DONE:
            cls._on_purged(records)
        elif result == ChunkResult.MORE_TO_DO:
            cls._reset_failures(records)
        elif result == ChunkResult.WAITING_FOR_CHILDREN:
            # Claimed again at once, the records would make the purger loop on
            # them until its budget is spent. They wait for one budget, during
            # which other purgers purge their children. No attempt is counted:
            # the records themselves did not fail
            waiting_delay = timedelta(seconds=settings.TRASH_BIN_PURGER_TIME_BUDGET)
            cls.objects.filter(pk__in=[record.pk for record in records]).update(
                next_attempt_at=timezone.now() + waiting_delay,
                date_modified=timezone.now(),
            )
        elif result == ChunkResult.CHILD_FAILED:
            cls.record_failure(
                records, 'A trash record that this one waits for has failed'
            )

        return result

    @classmethod
    def record_failure(cls, records: ClaimedTrashRecords, error: str):
        """
        Count a failed chunk on each of `records`, and keep `error` as their
        last error.

        The records can be claimed again once a delay has passed, which grows
        with their consecutive failures. After `TRASH_BIN_PURGER_MAX_ATTEMPTS`
        failures, they are marked as failed: only a superuser can have them
        purged again.

        `records` must be locked by the claim of the current transaction: their
        `attempts` are read from memory.
        """

        now = timezone.now()
        ids_by_attempts = defaultdict(list)
        for record in records:
            ids_by_attempts[record.attempts + 1].append(record.pk)

        for attempts, ids in ids_by_attempts.items():
            fields = {
                'attempts': attempts,
                'next_attempt_at': now + cls._get_retry_delay(attempts),
                'last_error': error,
                'date_modified': now,
            }
            if attempts >= settings.TRASH_BIN_PURGER_MAX_ATTEMPTS:
                fields['status'] = TrashStatus.FAILED
            cls.objects.filter(pk__in=ids).update(**fields)

    @classmethod
    def toggle_statuses(
        cls, object_identifiers: ObjectIdentifiers, active: bool = True, **kwargs
    ) -> Optional[UpdatedQuerySetAndCount]:

        raise NotImplementedError

    @classmethod
    def _get_purged_objects(cls, records: ClaimedTrashRecords) -> models.QuerySet:
        """
        Return the objects of `records` that `purger_class` deletes.
        """

        raise NotImplementedError

    @classmethod
    def _get_retry_delay(cls, attempts: int) -> timedelta:
        """
        Return the time to wait after the failure number `attempts` in a row:
        the first delay, doubled with each failure, up to the longest delay.
        """

        first_delay = timedelta(seconds=settings.TRASH_BIN_PURGER_FIRST_RETRY_DELAY)
        longest_delay = timedelta(seconds=settings.TRASH_BIN_PURGER_LONGEST_RETRY_DELAY)
        # The bound on the exponent keeps a high `TRASH_BIN_PURGER_MAX_ATTEMPTS`
        # from overflowing `timedelta`
        return min(first_delay * 2 ** min(attempts - 1, 20), longest_delay)

    @classmethod
    def _on_purged(cls, records: ClaimedTrashRecords):
        """
        Run once all the objects of `records` are deleted.

        `records` must not be saved from then on: their rows may be deleted,
        and Django would insert them again.
        """

        pass

    @classmethod
    def _reset_failures(cls, records: ClaimedTrashRecords):
        """
        Reset the consecutive failures of `records`, after a chunk that
        deleted something.

        `last_error` stays, as a trace of the last failure.
        """

        if failed_ids := [
            record.pk
            for record in records
            if record.attempts or record.next_attempt_at is not None
        ]:
            cls.objects.filter(pk__in=failed_ids).update(
                attempts=0, next_attempt_at=None, date_modified=timezone.now()
            )

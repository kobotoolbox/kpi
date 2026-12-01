from datetime import datetime, timedelta
from typing import Optional

from constance import config
from django.conf import settings
from django.db import models

from kpi.models.abstract_models import AbstractTimeStampedModel
from ..type_aliases import ObjectIdentifiers, UpdatedQuerySetAndCount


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

    status = models.CharField(
        max_length=11, choices=TrashStatus, default=TrashStatus.PENDING, db_index=True
    )
    periodic_task = models.OneToOneField(
        'django_celery_beat.PeriodicTask', null=True, on_delete=models.RESTRICT
    )
    request_author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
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
    def toggle_statuses(
        cls,
        object_identifiers: ObjectIdentifiers,
        active: bool = True,
        **kwargs
    ) -> Optional[UpdatedQuerySetAndCount]:
        raise NotImplementedError

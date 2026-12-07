from kobo.apps.openrosa.apps.logger.models import Attachment, Instance, Note
from kobo.apps.openrosa.apps.viewer.models import InstanceModification, ParsedInstance
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from .attachment import AttachmentPurger
from .base import BasePurger, ChunkResult


class SubmissionPurger(BasePurger):
    """
    Delete the submissions of `objects`, a queryset of `Instance`, from Postgres
    and Mongo, with their attachments and the rows that point to them.

    The counters are never updated, and no audit log is written: the caller
    writes them.
    """

    def process_chunk(self) -> ChunkResult:
        """
        Delete all the submissions of `objects` at once, and return `DONE`.

        Their attachments go first, with their files.
        """

        # Imported here because `logger.utils` imports the trash models, which
        # import the purgers
        from kobo.apps.openrosa.apps.logger.utils.instance import (
            submission_delete_signals_disconnected,
        )

        submission_ids = list(self.objects.order_by().values_list('pk', flat=True))
        if not submission_ids:
            return ChunkResult.DONE

        AttachmentPurger(
            Attachment.all_objects.filter(instance_id__in=submission_ids),
            keep_db_row=False,
        ).process_chunk()

        with submission_delete_signals_disconnected(), kc_transaction_atomic():
            ParsedInstance.bulk_delete({'_id': {'$in': submission_ids}})
            Note.objects.filter(instance_id__in=submission_ids).delete()
            InstanceModification.objects.filter(instance_id__in=submission_ids).delete()
            ParsedInstance.objects.filter(instance_id__in=submission_ids).delete()
            # Through Django, not a raw `DELETE`: Django nulls `InstanceHistory`
            # and deletes the tags. `only('pk')` keeps the heavy XML and JSON
            # fields out of the query
            Instance.objects.filter(pk__in=submission_ids).only('pk').delete()

        return ChunkResult.DONE

from kobo.apps.openrosa.apps.logger.models import Attachment, Instance, Note
from kobo.apps.openrosa.apps.viewer.models import InstanceModification, ParsedInstance
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from .attachment import AttachmentPurger
from .base import BasePurger, ChunkResult


class SubmissionPurger(BasePurger):
    """
    Delete submissions from Mongo and Postgres, with their attachments and the
    rows that point to them.

    Mongo deletes its documents by `_id` from `submission_ids`, and Postgres
    deletes the rows of `objects`: an id may exist in only one of the two.

    The counters are never updated, and no audit log is written: the caller
    writes them.
    """

    def __init__(self, submission_ids: list[int]):
        super().__init__(Instance.objects.filter(pk__in=submission_ids))
        # Kept for Mongo, which may have ids that Postgres does not have
        self.submission_ids = submission_ids

    def process_chunk(self) -> ChunkResult:
        """
        Delete all the submissions `submission_ids` at once, and return `DONE`.

        Their attachments go first, with their files. Submissions that no
        longer exist are skipped.
        """

        # Imported here because `logger.utils` imports the trash models, which
        # import the purgers
        from kobo.apps.openrosa.apps.logger.utils.instance import (
            submission_delete_signals_disconnected,
        )

        if not self.submission_ids:
            return ChunkResult.DONE

        AttachmentPurger(
            Attachment.all_objects.filter(instance_id__in=self.submission_ids),
            keep_db_row=False,
        ).process_chunk()

        with submission_delete_signals_disconnected(), kc_transaction_atomic():
            ParsedInstance.bulk_delete({'_id': {'$in': self.submission_ids}})
            Note.objects.filter(instance_id__in=self.submission_ids).delete()
            InstanceModification.objects.filter(
                instance_id__in=self.submission_ids
            ).delete()
            ParsedInstance.objects.filter(instance_id__in=self.submission_ids).delete()
            # Through Django, not a raw `DELETE`: Django nulls `InstanceHistory`
            # and deletes the tags. `only('pk')` keeps the heavy XML and JSON
            # fields out of the query
            self.objects.only('pk').delete()

        return ChunkResult.DONE

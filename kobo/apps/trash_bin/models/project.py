from __future__ import annotations

from django.db import models, transaction
from django.utils import timezone

from kobo.apps.openrosa.apps.logger.models import XForm
from kobo.apps.project_ownership.models import Invite, InviteStatusChoices, Transfer
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from kpi.fields import KpiUidField
from kpi.models.asset import Asset, AssetDeploymentStatus
from kpi.utils.django_orm_helper import UpdateJSONFieldAttributes
from ..purgers.project import ProjectPurger
from ..type_aliases import ClaimedTrashRecords, UpdatedQuerySetAndCount
from . import BaseTrash


class ProjectTrash(BaseTrash):

    uid = KpiUidField(uid_prefix='pt')
    asset = models.OneToOneField(
        'kpi.Asset', related_name='trash', on_delete=models.CASCADE
    )

    class Meta(BaseTrash.Meta):
        verbose_name = 'project'
        verbose_name_plural = 'projects'

    retention_setting = 'PROJECT_TRASH_RETENTION'
    purger_class = ProjectPurger

    def __str__(self) -> str:
        return f'{self.asset} - {self.scheduled_time}'

    @classmethod
    def toggle_statuses(
        cls,
        object_identifiers: list[str],
        active: bool = True,
        toggle_delete: bool = True,
    ) -> UpdatedQuerySetAndCount:
        """
        Toggle statuses of projects based on their `uid`.

        Args:
            object_identifiers (list[str]): List of project UIDs to toggle.
            active (bool): If True, the projects are activated/untrashed;
                           if False, they are deactivated/trashed.
            toggle_delete (bool): If True, the projects are marked for
                                  trashing/restoring; if False, the projects are
                                  marked for archived/unarchived.

        - If `active` is False and `toggle_delete` is False, the assets are archived.
        - If `active` is False and `toggle_delete` is True, the assets are marked
          for deletion/trashed.
        - If `active` is True and `toggle_delete` is False, the assets are unarchived.
        - If `active` is True and `toggle_delete` is True, the assets are untrashed.
        """

        kc_filter_params = {'kpi_asset_uid__in': object_identifiers}
        filter_params = {'uid__in': object_identifiers}

        kc_update_params = {'downloadable': active}
        update_params = {
            '_deployment_data': UpdateJSONFieldAttributes(
                '_deployment_data',
                updates={'active': active},
            ),
            '_deployment_status': (
                AssetDeploymentStatus.DEPLOYED
                if active
                else AssetDeploymentStatus.ARCHIVED
            ),
            'date_modified': timezone.now(),
        }

        if toggle_delete:
            kc_update_params['pending_delete'] = not active
            update_params['pending_delete'] = not active

        # No storage counter to update: user storage is the sum of their
        # projects, and `XForm.objects` leaves out the ones pending deletion.
        with transaction.atomic():
            # Deployment back end should be per asset. But, because we need
            # to do a bulk action, we assume that all `Asset` objects use the
            # same back end to avoid looping on each object to update their
            # back end.
            queryset = Asset.all_objects.filter(**filter_params)
            updated = queryset.update(**update_params)

            if toggle_delete and not active:
                Invite.objects.filter(
                    pk__in=Transfer.objects.filter(
                        asset_id__in=queryset.values_list('pk', flat=True),
                        invite__status=InviteStatusChoices.PENDING,
                    ).values_list('invite_id', flat=True)
                ).update(status=InviteStatusChoices.CANCELLED)

            # Only so a failed `assert` also rolls back the XForm update
            with kc_transaction_atomic():
                kc_updated = XForm.all_objects.filter(**kc_filter_params).update(
                    **kc_update_params
                )
                assert updated >= kc_updated
        return queryset, updated

    @classmethod
    def _get_purged_objects(cls, records: ClaimedTrashRecords) -> models.QuerySet:
        return Asset.all_objects.filter(pk__in=[record.asset_id for record in records])

    @classmethod
    def _get_purger(cls, records: ClaimedTrashRecords) -> ProjectPurger:
        """
        Return the purger of the project of `records`, which writes its audit
        logs in the name of the user who trashed the project.

        `records` holds one record: `purger_batch_size` is 1.
        """

        return cls.purger_class(
            cls._get_purged_objects(records), records[0].request_author
        )

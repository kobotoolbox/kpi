import posixpath
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core.files.base import ContentFile
from django.test import TestCase
from django.utils import timezone

from kobo.apps.audit_log.audit_actions import AuditAction
from kobo.apps.audit_log.models import AuditLog, AuditType
from kobo.apps.data_collectors.models import DataCollector, DataCollectorGroup
from kobo.apps.hook.models.hook import Hook
from kobo.apps.hook.models.hook_log import HookLog
from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.openrosa.apps.logger.models import (
    Attachment,
    Instance,
    MonthlyXFormSubmissionCounter,
    XForm,
)
from kobo.apps.openrosa.apps.main.models import MetaData, UserProfile
from kpi.deployment_backends.kc_access.storage import default_kobocat_storage
from kpi.models import Asset, AssetFile, AssetSnapshot, AssetVersion
from kpi.models.asset_export_settings import AssetExportSettings
from kpi.models.import_export_task import (
    ImportTask,
    SubmissionExportTask,
    SubmissionSynchronousExport,
)
from kpi.tests.mixins.create_asset_and_submission_mixin import AssetSubmissionTestMixin
from kpi.utils.mongo_helper import MongoHelper
from ..models.attachment import AttachmentTrash
from ..models.base import TrashStatus
from ..models.project import ProjectTrash
from ..purgers.base import ChunkResult
from ..utils import move_to_trash


class ProjectPurgerTestCase(TestCase, AssetSubmissionTestMixin):
    """
    Test how the trash purgers delete projects
    """

    fixtures = ['test_data']

    def setUp(self):
        self.owner = User.objects.get(username='someuser')
        # Trashes the projects, to tell the author of the audit logs from the
        # owner
        self.author = User.objects.get(username='anotheruser')
        self.asset, self.xform, self.instance, _, self.attachment = (
            self._create_test_asset_and_submission(user=self.owner)
        )

    def tearDown(self):
        # Postgres is rolled back between tests, MongoDB is not
        settings.MONGO_DB.instances.delete_many({})

    def test_project_is_deleted_one_step_per_chunk(self):
        attachment_paths = self.attachment.storage_paths
        xls_path = self.xform.xls.name
        assert default_kobocat_storage.exists(xls_path)
        trash = self._move_to_trash(self.asset)

        # Attachments first, then submissions
        assert ProjectTrash.purge_chunk([trash]) == ChunkResult.MORE_TO_DO
        assert not Attachment.all_objects.filter(xform_id=self.xform.pk).exists()
        assert not any(default_kobocat_storage.exists(p) for p in attachment_paths)
        assert Instance.objects.filter(pk=self.instance.pk).exists()

        assert ProjectTrash.purge_chunk([trash]) == ChunkResult.MORE_TO_DO
        assert not Instance.objects.filter(pk=self.instance.pk).exists()
        assert self._count_mongo_documents() == 0

        results = self._purge(trash)

        assert results[-1] == ChunkResult.DONE
        assert not Asset.all_objects.filter(pk=self.asset.pk).exists()
        assert not ProjectTrash.objects.filter(pk=trash.pk).exists()
        assert not XForm.all_objects.filter(pk=self.xform.pk).exists()
        assert not AssetVersion.objects.filter(asset_id=self.asset.pk).exists()
        assert not default_kobocat_storage.exists(xls_path)

    def test_related_rows_and_files_are_deleted(self):
        source = f'{settings.KOBOFORM_URL}/api/v2/assets/{self.asset.uid}/'
        self.asset.snapshot(regenerate=True)
        asset_file = AssetFile.objects.create(
            asset=self.asset,
            user=self.owner,
            file_type=AssetFile.FORM_MEDIA,
            description='Form media',
            content=ContentFile(b'name\nfoo\n', name='choices.csv'),
        )
        export = SubmissionExportTask.objects.create(
            user=self.owner, data={'source': source, 'type': 'csv'}
        )
        export.result.save('export.csv', ContentFile(b'q1\nfoo\n'))
        # Its row would go with its export settings, not its file
        synchronous_export = SubmissionSynchronousExport.objects.create(
            user=self.owner,
            asset_export_settings=AssetExportSettings.objects.create(
                asset=self.asset, name='Settings', export_settings={'type': 'csv'}
            ),
            format_type='csv',
            data={'source': source, 'type': 'csv'},
        )
        synchronous_export.result.save('synchronous.csv', ContentFile(b'q1\nfoo\n'))
        ImportTask.objects.create(user=self.owner, data={'destination': source})
        hook = Hook.objects.create(
            asset=self.asset, name='hook', endpoint='http://example.org', active=False
        )
        HookLog.objects.create(hook=hook, submission_id=self.instance.pk)
        # The copy of the form media that KoboCAT serves
        metadata = MetaData.objects.create(
            xform=self.xform,
            data_type='media',
            data_value='choices.csv',
            data_file=ContentFile(b'name\nfoo\n', name='choices.csv'),
        )
        asset_file_path = asset_file.content.name
        export_path = export.result.name
        synchronous_export_path = synchronous_export.result.name
        metadata_path = metadata.data_file.name
        assert metadata.data_file.storage.exists(metadata_path)
        # The copy of a form media that was replaced: no row points to it
        replaced_path = default_kobocat_storage.save(
            f'{self.owner.username}/form-media/{self.xform.uuid}/old.csv',
            ContentFile(b'name\nbar\n'),
        )
        trash = self._move_to_trash(self.asset)

        self._purge(trash)

        assert not AssetSnapshot.objects.filter(asset_id=self.asset.pk).exists()
        assert not AssetFile.objects.filter(pk=asset_file.pk).exists()
        assert not asset_file.content.storage.exists(asset_file_path)
        assert not SubmissionExportTask.objects.filter(pk=export.pk).exists()
        assert not export.result.storage.exists(export_path)
        assert not SubmissionSynchronousExport.objects.filter(
            pk=synchronous_export.pk
        ).exists()
        assert not synchronous_export.result.storage.exists(synchronous_export_path)
        assert not ImportTask.objects.filter(data__destination=source).exists()
        assert not HookLog.objects.filter(hook_id=hook.pk).exists()
        assert not MetaData.objects.filter(pk=metadata.pk).exists()
        assert not metadata.data_file.storage.exists(metadata_path)
        assert not default_kobocat_storage.exists(replaced_path)

    def test_form_file_copies_are_deleted(self):
        _, other_xform, *_ = self._create_test_asset_and_submission(user=self.owner)
        # The copy that a redeployment leaves next to the form file
        copy_path = default_kobocat_storage.save(
            f'{posixpath.dirname(self.xform.xls.name)}/{self.asset.uid}_AbC1234.xlsx',
            ContentFile(b'xlsx'),
        )
        trash = self._move_to_trash(self.asset)

        self._purge(trash)

        assert not default_kobocat_storage.exists(copy_path)
        # The form file of another project of the owner, in the same folder
        assert default_kobocat_storage.exists(other_xform.xls.name)

    def test_leftover_attachment_trash_records_are_deleted(self):
        # A record left when a purger died between the KoboCAT commit and the
        # KPI commit: its attachment is gone
        AttachmentTrash.objects.bulk_create(
            [
                AttachmentTrash(
                    attachment_id=self.attachment.pk + 1000,
                    request_author=self.owner,
                    metadata={'asset_uid': self.asset.uid},
                )
            ]
        )
        trash = self._move_to_trash(self.asset)

        self._purge(trash)

        assert not AttachmentTrash.objects.filter(
            metadata__asset_uid=self.asset.uid
        ).exists()

    def test_project_in_a_data_collector_group_is_taken_out_of_it(self):
        group = DataCollectorGroup.objects.create(name='Group', owner=self.owner)
        Asset.objects.filter(pk=self.asset.pk).update(data_collector_group=group)
        with patch('kobo.apps.data_collectors.signals.set_data_collector_enketo_links'):
            data_collector = DataCollector.objects.create(name='Collector', group=group)
        trash = self._move_to_trash(self.asset)

        with patch(
            'kobo.apps.trash_bin.purgers.project.remove_data_collector_enketo_links'
        ) as remove_links:
            assert self._purge(trash)[-1] == ChunkResult.DONE

        remove_links.assert_called_once_with(
            data_collector.token, [self.xform.id_string]
        )
        assert not Asset.all_objects.filter(pk=self.asset.pk).exists()
        assert DataCollectorGroup.objects.filter(pk=group.pk).exists()

    def test_submissions_are_logged_in_the_name_of_the_trash_author(self):
        trash = self._move_to_trash(self.asset)

        self._purge(trash)

        assert AuditLog.objects.filter(
            app_label='logger',
            model_name='instance',
            object_id=self.instance.pk,
            user=self.author,
            user_uid=self.author.extra_details.uid,
            action=AuditAction.DELETE,
            log_type=AuditType.SUBMISSION_MANAGEMENT,
            metadata={
                'asset_uid': self.asset.uid,
                'root_uuid': self.instance.root_uuid,
            },
        ).exists()
        assert AuditLog.objects.filter(
            app_label='kpi',
            model_name='asset',
            object_id=self.asset.pk,
            user=self.author,
            action=AuditAction.DELETE,
            log_type=AuditType.ASSET_MANAGEMENT,
            metadata={'asset_uid': self.asset.uid, 'asset_name': self.asset.name},
        ).exists()

    def test_submission_left_in_mongo_only_is_deleted_and_logged(self):
        mongo_only_id = self.instance.pk + 1000
        settings.MONGO_DB.instances.insert_one(
            {
                '_id': mongo_only_id,
                MongoHelper.USERFORM_ID: self.asset.deployment.mongo_userform_id,
                '_uuid': 'mongo-only',
                MongoHelper.SUBMISSION_ROOT_UUID: 'uuid:mongo-only-root',
            }
        )
        trash = self._move_to_trash(self.asset)

        self._purge(trash)

        assert self._count_mongo_documents() == 0
        assert AuditLog.objects.filter(
            object_id=mongo_only_id,
            log_type=AuditType.SUBMISSION_MANAGEMENT,
            metadata={'asset_uid': self.asset.uid, 'root_uuid': 'mongo-only-root'},
        ).exists()

    def test_submission_left_in_postgres_only_is_deleted(self):
        settings.MONGO_DB.instances.delete_one({'_id': self.instance.pk})
        trash = self._move_to_trash(self.asset)

        self._purge(trash)

        assert not Instance.objects.filter(pk=self.instance.pk).exists()
        assert not Asset.all_objects.filter(pk=self.asset.pk).exists()

    def test_counters_are_debited_once(self):
        _, kept_xform, *_ = self._create_test_asset_and_submission(user=self.owner)
        now = timezone.now()
        trash = self._move_to_trash(self.asset)
        storage = self._get_user_storage(self.owner)
        assert storage == kept_xform.attachment_storage_bytes
        assert self._get_profile().num_of_submissions == 2

        self._purge(trash)

        # Trashing stopped counting the storage of the project: purging it
        # subtracts nothing more
        assert self._get_user_storage(self.owner) == storage
        # Deleting the XForm subtracts its submissions once
        assert self._get_profile().num_of_submissions == 1
        # The monthly counter of the project goes to the catch-all counter of
        # the deleted projects
        monthly_counters = MonthlyXFormSubmissionCounter.objects.filter(
            user=self.owner, year=now.year, month=now.month
        )
        assert monthly_counters.get(xform=None).counter == 1
        assert monthly_counters.get(xform=kept_xform).counter == 1

    def test_missing_xform_is_skipped(self):
        self._point_deployment_to(self.xform.pk + 1000)
        trash = self._move_to_trash(self.asset)

        with patch('kobo.apps.trash_bin.purgers.project.logging') as logging_mock:
            self._purge(trash)

        assert logging_mock.warning.called
        assert not Asset.all_objects.filter(pk=self.asset.pk).exists()

    def test_xform_of_a_failed_transfer_is_purged(self):
        attachment_paths = self.attachment.storage_paths
        # The transfer committed the new owner of the XForm in KoboCAT, then
        # failed before it committed the new owner of the project in KPI
        XForm.all_objects.filter(pk=self.xform.pk).update(user=self.author)
        trash = self._move_to_trash(self.asset)

        assert self._purge(trash)[-1] == ChunkResult.DONE

        assert not Asset.all_objects.filter(pk=self.asset.pk).exists()
        assert not XForm.all_objects.filter(pk=self.xform.pk).exists()
        assert not Instance.objects.filter(pk=self.instance.pk).exists()
        assert not any(default_kobocat_storage.exists(p) for p in attachment_paths)
        assert self._count_mongo_documents() == 0

    def test_xform_of_another_project_is_never_touched(self):
        other_asset, other_xform, other_instance, *_ = (
            self._create_test_asset_and_submission(user=self.owner)
        )
        self._point_deployment_to(other_xform.pk)
        trash = self._move_to_trash(self.asset)

        self._purge(trash)

        assert not Asset.all_objects.filter(pk=self.asset.pk).exists()
        assert Asset.objects.filter(pk=other_asset.pk).exists()
        assert XForm.objects.filter(pk=other_xform.pk).exists()
        assert Instance.objects.filter(pk=other_instance.pk).exists()

    def test_children_of_a_collection_are_purged_before_it(self):
        collection = Asset.objects.create(
            owner=self.owner, asset_type='collection', name='Collection'
        )
        child_with_record, child_xform, *_ = self._create_test_asset_and_submission(
            user=self.owner
        )
        for child in (self.asset, child_with_record):
            child.parent = collection
            child.save()
        child_trash = self._move_to_trash(
            child_with_record, status=None, empty_now=False
        )
        trash = self._move_to_trash(collection)

        results = self._purge(trash)

        # The child without a record of its own is purged by the collection
        # purger, the other one is left to its own purger, made due now
        assert results[-1] == ChunkResult.WAITING_FOR_CHILDREN
        assert not Asset.all_objects.filter(pk=self.asset.pk).exists()
        assert not XForm.all_objects.filter(pk=self.xform.pk).exists()
        child_trash.refresh_from_db()
        assert child_trash.empty_now
        trash.refresh_from_db()
        assert trash.attempts == 0
        assert trash.next_attempt_at > timezone.now() + timedelta(minutes=4)

        ProjectTrash.objects.filter(pk=child_trash.pk).update(
            status=TrashStatus.STARTED
        )
        child_trash.refresh_from_db()
        assert self._purge(child_trash)[-1] == ChunkResult.DONE
        assert not XForm.all_objects.filter(pk=child_xform.pk).exists()

        assert self._purge(trash) == [ChunkResult.DONE]
        assert not Asset.all_objects.filter(pk=collection.pk).exists()

    def test_collection_with_a_failed_child_returns_child_failed(self):
        collection = Asset.objects.create(
            owner=self.owner, asset_type='collection', name='Collection'
        )
        self.asset.parent = collection
        self.asset.save()
        self._move_to_trash(self.asset, status=TrashStatus.FAILED, empty_now=False)
        trash = self._move_to_trash(collection)

        assert self._purge(trash) == [ChunkResult.CHILD_FAILED]
        assert Asset.all_objects.filter(pk=collection.pk).exists()
        # Counted as a failure of the collection: the child waits for a
        # superuser
        trash.refresh_from_db()
        assert trash.attempts == 1
        assert trash.last_error
        assert trash.next_attempt_at > timezone.now() + timedelta(minutes=4)

    def _count_mongo_documents(self) -> int:
        return settings.MONGO_DB.instances.count_documents(
            {MongoHelper.USERFORM_ID: self.asset.deployment.mongo_userform_id}
        )

    def _get_profile(self) -> UserProfile:
        return UserProfile.objects.get(user=self.owner)

    def _move_to_trash(
        self,
        asset: Asset,
        status: TrashStatus | None = TrashStatus.STARTED,
        empty_now: bool = True,
    ) -> ProjectTrash:
        """
        Trash `asset` as `self.author`, then set its record to `status`, so
        that its next chunk deletes something.
        """

        move_to_trash(
            request_author=self.author,
            objects_list=[
                {'pk': asset.pk, 'asset_uid': asset.uid, 'asset_name': asset.name}
            ],
            grace_period=1,
            trash_type='asset',
            empty_now=empty_now,
        )
        if status:
            ProjectTrash.objects.filter(asset=asset).update(status=status)
        return ProjectTrash.objects.get(asset=asset)

    def _point_deployment_to(self, xform_id: int):
        """
        Make the deployment of `self.asset` point to the XForm `xform_id`.
        """

        deployment_data = self.asset._deployment_data
        deployment_data['backend_response']['formid'] = xform_id
        Asset.objects.filter(pk=self.asset.pk).update(_deployment_data=deployment_data)

    def _purge(self, trash: ProjectTrash) -> list[ChunkResult]:
        """
        Purge `trash` one chunk at a time until it returns anything other than
        `MORE_TO_DO`, and return the results of the chunks.
        """

        results = []
        for _ in range(50):
            results.append(ProjectTrash.purge_chunk([trash]))
            if results[-1] != ChunkResult.MORE_TO_DO:
                return results

        raise AssertionError(f'Still more to do after {len(results)} chunks')

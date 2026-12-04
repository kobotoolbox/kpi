from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from kobo.apps.audit_log.models import AuditLog
from kobo.apps.audit_log.tasks import (
    batch_delete_audit_logs_by_id,
    enqueue_logs_for_deletion,
)
from kobo.apps.kobo_auth.shortcuts import User
from kpi.tests.base_test_case import BaseTestCase


def _make_audit_log(user, **kwargs):
    return AuditLog.objects.create(
        user=user,
        user_uid='',
        app_label='',
        model_name='',
        log_type='any',
        action='action',
        **kwargs,
    )


@override_settings(AUDIT_LOG_LIFESPAN=1)
class AuditLogTasksTestCase(BaseTestCase):

    fixtures = ['test_data']

    def setUp(self):
        self.user = User.objects.get(username='someuser')
        self.three_days_ago = timezone.now() - timedelta(days=3)

    def test_delete_logs(self):
        _make_audit_log(self.user, date_created=self.three_days_ago)
        _make_audit_log(self.user, date_created=self.three_days_ago)
        enqueue_logs_for_deletion()
        assert AuditLog.objects.count() == 0

    def test_spawn_deletion_task_identifies_expired_logs(self):
        """
        Test the spawning task correctly identifies which logs to delete.

        Separated for easier debugging of the spawning vs deleting steps
        """
        old_log = _make_audit_log(
            self.user,
            date_created=timezone.now() - timedelta(days=1, hours=1),
        )
        older_log = _make_audit_log(
            self.user,
            date_created=timezone.now() - timedelta(days=2),
        )
        new_log = _make_audit_log(self.user)

        with patch(
            'kobo.apps.audit_log.tasks.batch_delete_audit_logs_by_id.delay'
        ) as patched_spawned_task:
            enqueue_logs_for_deletion()

        # get the list of ids passed for any call to the actual deletion task
        id_lists = [kwargs['ids'] for _, _, kwargs in patched_spawned_task.mock_calls]
        # flatten the list
        all_deleted_ids = [log_id for id_list in id_lists for log_id in id_list]
        self.assertIn(old_log.id, all_deleted_ids)
        self.assertIn(older_log.id, all_deleted_ids)
        self.assertNotIn(new_log.id, all_deleted_ids)

    @override_settings(LOG_DELETION_BATCH_SIZE=2)
    def test_spawn_task_batches_ids(self):
        old_log_1 = _make_audit_log(self.user, date_created=self.three_days_ago)
        old_log_2 = _make_audit_log(self.user, date_created=self.three_days_ago)
        old_log_3 = _make_audit_log(self.user, date_created=self.three_days_ago)

        with patch(
            'kobo.apps.audit_log.tasks.batch_delete_audit_logs_by_id.delay'
        ) as patched_spawned_task:
            enqueue_logs_for_deletion()

        # Should be 2 batches
        self.assertEqual(patched_spawned_task.call_count, 2)
        # make sure all batches were <= LOG_DELETION_BATCH_SIZE
        all_deleted_ids = []
        for task_call in patched_spawned_task.mock_calls:
            _, _, kwargs = task_call
            id_list = kwargs['ids']
            self.assertLessEqual(len(id_list), 2)
            all_deleted_ids.extend(id_list)

        # make sure we queued everything for deletion
        self.assertIn(old_log_1.id, all_deleted_ids)
        self.assertIn(old_log_2.id, all_deleted_ids)
        self.assertIn(old_log_3.id, all_deleted_ids)

    def test_batch_delete_audit_logs_by_id(self):
        log_1 = _make_audit_log(self.user)
        log_2 = _make_audit_log(self.user)
        log_3 = _make_audit_log(self.user)
        self.assertEqual(AuditLog.objects.count(), 3)

        batch_delete_audit_logs_by_id(ids=[log_1.id, log_2.id])
        # only log_3 should remain
        self.assertEqual(AuditLog.objects.count(), 1)
        self.assertEqual(AuditLog.objects.first().id, log_3.id)

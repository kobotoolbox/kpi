from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from kpi.models import Asset
from ..models import (
    Invite,
    InviteStatusChoices,
    Transfer,
    TransferStatusChoices,
)
from ..models.invite import InviteType
from ..utils import _recover_moved_file, create_invite, update_invite


class RecoverMovedFileTestCase(TestCase):
    """
    A move relocates the file then saves the row. A crash in between leaves the
    source gone but the file present at the target.
    """

    def test_repoints_record_when_file_is_already_at_target(self):
        field_file = MagicMock()
        field_file.storage.exists.return_value = True

        recovered = _recover_moved_file(
            field_file, 'anotheruser/attachments', 'someuser/attachments/photo.jpg'
        )

        assert recovered is True
        assert field_file.name == 'anotheruser/attachments/photo.jpg'
        field_file.storage.exists.assert_called_once_with(
            'anotheruser/attachments/photo.jpg'
        )

    def test_reports_missing_when_file_is_at_neither_path(self):
        field_file = MagicMock()
        field_file.storage.exists.return_value = False

        recovered = _recover_moved_file(
            field_file, 'anotheruser/attachments', 'someuser/attachments/photo.jpg'
        )

        assert recovered is False
        # Nothing to point at, so the field is left untouched.
        assert field_file.name != 'anotheruser/attachments/photo.jpg'


class CreateAndUpdateInviteTestCase(TestCase):

    fixtures = ['test_data']

    def setUp(self):
        User = get_user_model()
        self.someuser = User.objects.get(username='someuser')
        self.anotheruser = User.objects.get(username='anotheruser')
        self.asset = Asset.objects.get(pk=1)

    def test_create_invite_sets_transfer_invite_type_in_db(self):
        with patch.object(Transfer, 'transfer_project'):
            invite = create_invite(
                sender=self.someuser,
                recipient=self.anotheruser,
                assets=[self.asset],
                invite_class_name='OrgMembershipAutoInvite',
            )

        invite_types = list(
            Transfer.objects.filter(invite=invite).values_list(
                'invite_type', flat=True
            )
        )
        assert invite_types == [InviteType.ORG_MEMBERSHIP]

    def test_update_invite_defers_asset_content(self):
        invite = Invite.objects.create(
            sender=self.someuser, recipient=self.anotheruser
        )
        Transfer.objects.create(invite=invite, asset=self.asset)
        deferred_fields = []

        def capture_deferred(transfer_self):
            deferred_fields.append(transfer_self.asset.get_deferred_fields())

        with (
            patch.object(
                Transfer,
                'transfer_project',
                autospec=True,
                side_effect=capture_deferred,
            ),
            patch.object(Invite, 'send_acceptance_email'),
        ):
            update_invite(invite, status=InviteStatusChoices.ACCEPTED)

        assert len(deferred_fields) == 1
        assert 'content' in deferred_fields[0]

    def test_update_invite_declined_cancels_all_transfer_statuses(self):
        invite = Invite.objects.create(
            sender=self.someuser, recipient=self.anotheruser
        )
        transfer = Transfer.objects.create(invite=invite, asset=self.asset)

        with patch.object(Invite, 'send_refusal_email'):
            update_invite(invite, status=InviteStatusChoices.DECLINED)

        statuses = set(transfer.statuses.values_list('status', flat=True))
        assert statuses == {TransferStatusChoices.CANCELLED}

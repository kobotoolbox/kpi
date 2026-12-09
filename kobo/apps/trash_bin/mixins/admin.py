from django.contrib import admin, messages
from django.utils import timezone

from ..models.base import TrashStatus


class TrashMixin:

    @admin.action(description='Empty trash for selected objects')
    def empty_trash(self, request, queryset, **kwargs):
        now = timezone.now()
        emptied_count = queryset.update(empty_now=True, date_modified=now)
        # Failed records are never claimed again: start them over
        restarted_count = queryset.filter(status=TrashStatus.FAILED).update(
            status=TrashStatus.STARTED,
            attempts=0,
            next_attempt_at=None,
            last_error=None,
            date_modified=now,
        )

        message = f'{emptied_count} objects will be emptied from trash shortly'
        if restarted_count:
            message += f', including {restarted_count} that had failed'
        self.message_user(
            request,
            f'{message}. Reload this page to follow their progress',
            messages.SUCCESS,
        )

    @admin.display(description='Scheduled time')
    def get_start_time(self, obj):
        return obj.scheduled_time or '-'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

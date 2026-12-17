from django.contrib import admin, messages
from django.db.models import Case, F, Value, When
from django.utils import timezone

from ..models.base import TrashStatus


class TrashMixin:

    @admin.action(description='Empty trash for selected objects')
    def empty_trash(self, request, queryset, **kwargs):
        restarted_count = queryset.filter(status=TrashStatus.FAILED).count()
        # One statement: a second one would select the records again through
        # the filters of the admin list, which the first may have changed.
        # Failed records are never claimed again: start them over
        restart_if_failed = {
            field_name: Case(
                When(status=TrashStatus.FAILED, then=Value(value)),
                default=F(field_name),
                output_field=queryset.model._meta.get_field(field_name),
            )
            for field_name, value in (
                ('status', TrashStatus.STARTED),
                ('attempts', 0),
                ('next_attempt_at', None),
                ('last_error', None),
            )
        }
        emptied_count = queryset.update(
            empty_now=True, date_modified=timezone.now(), **restart_if_failed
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

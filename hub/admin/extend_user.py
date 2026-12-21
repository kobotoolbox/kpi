from __future__ import annotations

import copy

from constance import config
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin import SimpleListFilter
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import (
    AdminUserCreationForm,
)
from django.contrib.auth.forms import UserChangeForm as DjangoUserChangeForm
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.forms import CharField
from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone
from django.utils.safestring import mark_safe

from kobo.apps.accounts.mfa.utils import user_has_active_mfa
from kobo.apps.accounts.utils import user_is_managed_by_sso
from kobo.apps.accounts.validators import (
    USERNAME_INVALID_MESSAGE,
    USERNAME_MAX_LENGTH,
    username_validators,
)
from kobo.apps.mass_emails.user_queries import get_inactive_users
from kobo.apps.openrosa.apps.logger.models import MonthlyXFormSubmissionCounter
from kobo.apps.organizations.models import OrganizationUser
from kobo.apps.trash_bin.exceptions import TrashIntegrityError
from kobo.apps.trash_bin.models.account import AccountTrash
from kobo.apps.trash_bin.utils import move_to_trash
from kpi.deployment_backends.kc_access.utils import kc_transaction_atomic
from kpi.models.asset import AssetDeploymentStatus
from .filters import UserAdvancedSearchFilter
from .mixins import AdvancedSearchMixin


def validate_superuser_auth(obj, can_save_as_superuser: bool) -> bool:
    if (
        can_save_as_superuser
        and config.SUPERUSER_AUTH_ENFORCEMENT
        and obj.has_usable_password()
        and not user_has_active_mfa(obj)
    ):
        return False
    return True


class UserChangeForm(DjangoUserChangeForm):

    username = CharField(
        label='username',
        max_length=USERNAME_MAX_LENGTH,
        help_text=USERNAME_INVALID_MESSAGE,
        validators=username_validators,
    )

    def clean(self):
        cleaned_data = super().clean()
        is_active = cleaned_data['is_active']
        is_superuser = cleaned_data.get('is_superuser', False)
        if is_active and AccountTrash.objects.filter(user_id=self.instance.pk).exists():
            url = reverse('admin:trash_bin_accounttrash_changelist')
            raise ValidationError(
                mark_safe(
                    f'User is in <a href="{url}">trash</a> and cannot be reactivated'
                    f' from here.'
                )
            )
        if is_superuser and not validate_superuser_auth(
            self.instance, can_save_as_superuser=is_superuser
        ):
            raise ValidationError('Superusers with a usable password must enable MFA.')

        return cleaned_data


class UserCreationForm(AdminUserCreationForm):

    username = CharField(
        label='username',
        max_length=USERNAME_MAX_LENGTH,
        help_text=USERNAME_INVALID_MESSAGE,
        validators=username_validators,
    )

    def clean(self):
        self.cleaned_data['usable_password'] = 'true'
        super().clean()


class OrgInline(admin.StackedInline):
    model = OrganizationUser
    verbose_name_plural = 'Organization'
    view_on_site = False
    list_display = [
        'user',
        'organization',
        'is_admin',
    ]
    can_delete = False
    # Override H2 style to make inline section like other fieldsets
    classes = ('no-upper',)
    raw_id_fields = ('user', 'organization')

    @admin.display(description='Active Subscription')
    def active_subscription_status(self, obj):
        if settings.STRIPE_ENABLED:
            return (
                obj.active_subscription_status
                if obj.active_subscription_status
                else 'None'
            )

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = ['organization', 'is_admin']
        if settings.STRIPE_ENABLED:
            readonly_fields.append('active_subscription_status')
        return readonly_fields

    def has_add_permission(self, request, obj=OrganizationUser):
        return False


class InactiveUsersAsOfFilter(SimpleListFilter):
    title = 'Inactive since'
    parameter_name = 'inactive_preset'

    def lookups(self, request, model_admin):
        return (
            ('90', 'Inactive > 90 days'),
            ('180', 'Inactive > 180 days'),
            ('365', 'Inactive > 365 days'),
            ('730', 'Inactive > 730 days'),
        )

    def queryset(self, request, queryset):
        if not request.user.is_superuser:
            return queryset

        val = self.value()
        if not val:
            return queryset

        try:
            days = int(val)
        except (TypeError, ValueError):
            return queryset

        inactive_qs = get_inactive_users(days)
        return queryset.filter(pk__in=inactive_qs)


class ExtendedUserAdmin(AdvancedSearchMixin, UserAdmin):
    """
    Deleting users used to a two-step process since KPI and KoBoCAT
    shared the same database, but it's not the case anymore.
    See https://github.com/kobotoolbox/kobocat/issues/92#issuecomment-158219885

    It still implies to delete records in both databases. If users are
    deleted in KPI database but not in KoboCAT database, they will receive a
    500 error if they try to recreate an account with a previously deleted
    username.

    First, all KPI objects related to the user should be removed.
    Then, KoBoCAT objects related to the user (in KoBoCAT database) except
    `XForm` and `Instance`. We do not want to delete data without owner's
    permission
    """

    form = UserChangeForm
    add_form = UserCreationForm
    inlines = [OrgInline]
    change_form_template = 'admin/loginas/change_form.html'
    list_display = (
        'username',
        'email',
        'is_active',
        'date_joined',
        'get_date_removal_requested',
        'get_date_removed',
        'get_status',
    )
    list_filter = (
        UserAdvancedSearchFilter,
        InactiveUsersAsOfFilter,
        'is_active',
        'is_superuser',
        'date_joined',
    )
    search_default_field_lookups = [
        'username__icontains',
        'email__icontains',
        'first_name__icontains',
        'last_name__icontains',
    ]
    readonly_fields = UserAdmin.readonly_fields + (
        'deployed_forms_count',
        'monthly_submission_count',
    )
    # same add_fieldsets as UserAdmin but without the 'usable_password' field, which
    # we don't want. Admins should not be able to enable/disable password access on
    # a per-user basis
    add_fieldsets = (
        (
            None,
            {
                'classes': ('wide',),
                'fields': ('username', 'password1', 'password2'),
            },
        ),
    )
    fieldsets = UserAdmin.fieldsets + (
        (
            'Deployed forms and Submissions Counts',
            {'fields': ('deployed_forms_count', 'monthly_submission_count')},
        ),
    )
    actions = ['remove', 'delete', 'mark_active', 'mark_inactive']

    class Media:
        css = {'all': ('admin/css/inline_as_fieldset.css',)}

    def get_actions(self, request: HttpRequest) -> dict:
        """
        Hide the action that would be a no-op when the changelist is filtered
        by active status, e.g. only offer "Mark selected users active" when
        listing inactive users
        """
        actions = super().get_actions(request)
        is_active_filter = request.GET.get('is_active__exact')
        if is_active_filter == '1':
            actions.pop('mark_active', None)
        elif is_active_filter == '0':
            actions.pop('mark_inactive', None)
        return actions

    def get_fieldsets(self, request: HttpRequest, obj=...):
        fieldsets = copy.deepcopy(super().get_fieldsets(request, obj))
        if obj and obj.pk is not None:
            if user_is_managed_by_sso(obj):
                for fieldset_name, fieldset_options in fieldsets:
                    fields = list(fieldset_options.get('fields', []))
                    # Filter out password-related fields
                    fields = [
                        f for f in fields if f not in ('password', 'usable_password')
                    ]
                    fieldset_options['fields'] = tuple(fields)
        return fieldsets

    @admin.action(description='Move selected users to trash (keep their usernames)')
    def remove(self, request, queryset, **kwargs):
        """
        Move users to trash. Their data is deleted once the Constance setting
        `ACCOUNT_TRASH_RETENTION` has passed, and their usernames are kept.
        """
        if not request.user.is_superuser:
            return

        users = list(queryset.values('pk', 'username'))
        self._remove_or_delete(
            request, users=users, grace_period=config.ACCOUNT_TRASH_RETENTION
        )

    @admin.action(description='Delete selected users now (free their usernames)')
    def delete(self, request, queryset, **kwargs):
        """
        Move users to trash and delete them right away, usernames included.
        """
        if not request.user.is_superuser:
            return

        users = list(queryset.values('pk', 'username'))
        self._remove_or_delete(
            request,
            users=users,
            grace_period=0,
            retain_placeholder=False,
            empty_now=True,
        )

    @admin.action(description='Mark selected users active')
    def mark_active(self, request, queryset, **kwargs):
        """
        Mark selected users as active

        Users who are in trash or have already been removed are skipped: they
        must be restored from the trash bin instead.
        """
        not_restorable = Q(trash__isnull=False) | Q(
            extra_details__date_removed__isnull=False
        )
        skipped_count = queryset.filter(not_restorable).count()
        updated_count = self._set_is_active(
            queryset.exclude(not_restorable), is_active=True
        )
        self.message_user(
            request,
            f'{updated_count} user(s) marked active.',
            level=messages.SUCCESS,
        )
        if skipped_count:
            url = reverse('admin:trash_bin_accounttrash_changelist')
            self.message_user(
                request,
                mark_safe(
                    f'{skipped_count} user(s) skipped because they are in'
                    f' <a href="{url}">trash</a> or have been removed.'
                ),
                level=messages.WARNING,
            )

    @admin.action(description='Mark selected users inactive')
    def mark_inactive(self, request, queryset, **kwargs):
        """
        Mark selected users as inactive
        """
        updated_count = queryset.update(is_active=False)
        self.message_user(
            request,
            f'{updated_count} user(s) marked inactive.',
            level=messages.SUCCESS,
        )

    def deployed_forms_count(self, obj):
        """
        Gets the count of deployed forms to be displayed on the
        Django admin user changelist page
        """
        assets_count = obj.assets.filter(
            _deployment_status=AssetDeploymentStatus.DEPLOYED
        ).aggregate(count=Count('pk'))
        return assets_count['count']

    @admin.display(description='Removal request date')
    def get_date_removal_requested(self, obj):
        if not (date_removal_requested := obj.extra_details.date_removal_requested):
            return '-'

        return date_removal_requested

    @admin.display(description='Removed date')
    def get_date_removed(self, obj):
        if not (date_removed := obj.extra_details.date_removed):
            return '-'

        return date_removed

    def get_readonly_fields(self, request, obj=None):
        """
        Return a tuple of field names that should be read-only in the admin panel.

        If modifying an existing user record, the username field is enforced as
        read-only to prevent downstream data integrity issues.
        """
        readonly_fields = super().get_readonly_fields(request, obj)
        if obj and 'username' not in readonly_fields:
            readonly_fields = readonly_fields + ('username',)

        # Allow username editing during user creation
        return readonly_fields

    @admin.display(description='Status')
    def get_status(self, obj):

        if not obj.last_login and not obj.extra_details.date_removal_requested:
            return 'Never logged in'

        if obj.is_active:
            return 'Active'

        if obj.extra_details.date_removed:
            return 'Removed'

        if obj.extra_details.date_removal_requested:
            return 'Removal pending'

        return 'Inactive'

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset.exclude(pk=settings.ANONYMOUS_USER_ID).select_related(
            'extra_details'
        )

    def get_search_results(self, request, queryset, search_term):

        user_change_list_url = reverse('admin:kobo_auth_user_changelist')

        if request.path != user_change_list_url:
            queryset = self._filter_queryset(request, queryset)

            # If search comes from autocomplete field, use parent class method
            return super(UserAdmin, self).get_search_results(
                request, queryset, search_term
            )
        # Otherwise, use mixin method.
        return super().get_search_results(request, queryset, search_term)

    def has_delete_permission(self, request, obj=None):
        # Override django admin built-in delete
        return False

    def monthly_submission_count(self, obj):
        """
        Gets the number of this month's submissions a user has to be
        displayed in the Django admin user changelist page
        """
        today = timezone.now().date()
        instances = MonthlyXFormSubmissionCounter.objects.filter(
            user_id=obj.id,
            year=today.year,
            month=today.month,
        ).aggregate(counter=Sum('counter'))
        return instances.get('counter')

    def _filter_queryset(self, request, queryset):
        auto_complete = request.path == '/admin/autocomplete/'
        app_label = request.GET.get('app_label')
        model_name = request.GET.get('model_name')

        if (
            auto_complete
            and app_label == 'organizations'
            and model_name == 'organizationuser'
        ):
            return self._filter_queryset_for_organization_user(queryset)

        return queryset

    def _filter_queryset_for_organization_user(self, queryset):
        """
        Displays only users whose organization has a single member.
        """
        return (
            queryset.annotate(
                user_count=Count('organizations_organization__organization_users')
            )
            .filter(user_count__lte=1)
            .order_by('username')
        )

    def _set_is_active(self, queryset, is_active: bool) -> int:
        """
        Set `is_active` on users whose status differs, in both KPI and OpenRosa
        databases, and return the number of updated users

        `QuerySet.update()` bypasses the `save_kobocat_user` signal, so the
        OpenRosa copy, which `formList` relies on, must be updated explicitly.
        """
        user_ids = list(
            queryset.exclude(is_active=is_active).values_list('pk', flat=True)
        )
        if not user_ids:
            return 0

        User = queryset.model  # noqa
        with transaction.atomic(), kc_transaction_atomic():
            User.objects.using(settings.OPENROSA_DB_ALIAS).filter(
                pk__in=user_ids
            ).update(is_active=is_active)
            return User.objects.filter(pk__in=user_ids).update(is_active=is_active)

    def _remove_or_delete(
        self,
        request,
        grace_period: int,
        users: list[dict],
        retain_placeholder: bool = True,
        empty_now: bool = False,
    ):
        try:
            move_to_trash(
                request.user,
                users,
                grace_period,
                'user',
                retain_placeholder,
                empty_now=empty_now,
            )
        except TrashIntegrityError:
            self.message_user(
                request,
                'One or several users are already in trash',
                messages.ERROR,
            )
            return

        self.message_user(
            request,
            self._get_message(len(users) == 1, grace_period, retain_placeholder),
            messages.SUCCESS,
        )

    def _get_message(
        self, singular: bool, grace_period: int, retain_placeholder: bool
    ) -> str:
        """
        Return the message that tells when the data of the trashed users is
        deleted

        "Delete selected users now" (`retain_placeholder=False`) deletes the
        users right away, even when `AUTO_EMPTY_TRASH_BIN` is off.
        """

        url = reverse('admin:trash_bin_accounttrash_changelist')
        trash_link = f'<a href="{url}">trash</a>'
        moved_to_trash = (
            'User has been moved to trash.'
            if singular
            else 'Users have been moved to trash.'
        )

        if retain_placeholder and not config.AUTO_EMPTY_TRASH_BIN:
            message = (
                f'{moved_to_trash} Their data stays in {trash_link} until a '
                f'superuser empties it.'
            )
        elif grace_period:
            days = 'day' if grace_period == 1 else 'days'
            message = (
                f'{moved_to_trash} Their data will be deleted in {grace_period} '
                f'{days}. View {trash_link}.'
            )
        else:
            being_deleted = (
                'User is being deleted.' if singular else 'Users are being deleted.'
            )
            message = f'{being_deleted} View {trash_link}.'

        return mark_safe(message)

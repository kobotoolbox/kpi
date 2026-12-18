from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils.safestring import mark_safe
from django_redis import get_redis_connection

from kobo.apps.data_collectors.constants import DC_ENKETO_URL_TEMPLATE
from kobo.apps.data_collectors.models import DataCollector, DataCollectorGroup
from kobo.apps.data_collectors.utils import (
    get_redis_key_for_token_and_xform,
    get_xform_id_strings_by_asset_uid,
)
from kpi.constants import ASSET_TYPE_SURVEY, PERM_MANAGE_ASSET
from kpi.models import Asset
from kpi.utils.object_permission import get_objects_for_user


class DataCollectorGroupAddForm(forms.ModelForm):
    assets = forms.ModelMultipleChoiceField(
        label='Assets',
        queryset=Asset.objects.none(),  # Will be overridden dynamically
        required=False,
        widget=FilteredSelectMultiple('assets', is_stacked=False),
        help_text=(
            'Select one or more assets to associate with this data collector group. '
            'Only assets that are not already linked to another group are available.'
        ),
    )

    class Meta:
        model = DataCollectorGroup
        fields = ['owner', 'name', 'assets']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['assets'].initial = self.instance.assets.all()
            self.fields['owner'].initial = self.instance.owner
        else:
            # don't allow asset selection until we have an owner
            self.fields['assets'].widget = forms.MultipleHiddenInput()

    def clean(self):
        cleaned_data = super().clean()
        assets = cleaned_data['assets']
        owner = cleaned_data['owner']
        bad_assets = []
        for asset in assets:
            if not asset.has_perm(owner, PERM_MANAGE_ASSET):
                bad_assets.append(asset)
        if len(bad_assets) > 0:
            bad_assets_as_string = ', '.join(
                [bad_asset.name for bad_asset in bad_assets]
            )
            raise ValidationError(
                f'User {owner.username} does not have manage project'
                f' permissions for {bad_assets_as_string}'
            )
        return cleaned_data


@admin.register(DataCollectorGroup)
class DataCollectorGroupAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner')
    form = DataCollectorGroupAddForm
    search_fields = (
        'owner__username',
        'name',
    )
    autocomplete_fields = ['owner']
    ordering = ['-date_created']

    def save_model(self, request, obj, form, change):
        assets = form.cleaned_data['assets']
        super().save_model(request, obj, form, change)
        new_asset_uids = list(assets.values_list('uid', flat=True))

        # we have to do this manually instead of using obj.assets.set()
        # so we can call save() with adjust_content=False
        for old_asset in obj.assets.all():
            if old_asset.uid not in new_asset_uids:
                old_asset.data_collector_group = None
                old_asset.save(
                    update_fields=['data_collector_group'], adjust_content=False
                )

        # link new assets
        for new_asset in assets:
            if new_asset.data_collector_group_id != obj.pk:
                new_asset.data_collector_group = obj
                new_asset.save(
                    update_fields=['data_collector_group'], adjust_content=False
                )

    def get_form(self, request, obj=..., change=..., **kwargs):
        form = super().get_form(request, obj, change, **kwargs)
        owner = obj.owner if obj else request.user
        if not obj:
            form.base_fields['owner'].initial = owner
        # only show assets for which the DC group owner has MANAGE_ASSET perms
        available_assets = get_objects_for_user(
            owner, perms=[PERM_MANAGE_ASSET], klass=Asset.objects.defer('content')
        )
        available_assets = available_assets.filter(
            Q(data_collector_group__isnull=True) | Q(data_collector_group=obj),
            asset_type=ASSET_TYPE_SURVEY,
        )
        form.base_fields['assets'].queryset = available_assets
        return form


@admin.register(DataCollector)
class DataCollectorAdmin(admin.ModelAdmin):
    list_display = ('name', 'group', 'token')
    readonly_fields = ['uid', 'token', 'collect_url', 'enketo_urls']
    actions = ['rotate_token']
    search_fields = ('group__name', 'name')
    autocomplete_fields = ['group']
    fieldsets = (
        (
            None,
            {
                'fields': ('name', 'group', 'token', 'uid'),
            },
        ),
        (
            'Collector URLs',
            {
                'fields': (
                    'collect_url',
                    'enketo_urls',
                ),
            },
        ),
    )
    ordering = ['-date_created']

    @admin.action(description='Rotate token')
    def rotate_token(self, request, queryset):
        for data_collector in queryset:
            data_collector.rotate_token()
            self.message_user(
                request,
                f'Token for {data_collector.name} has been rotated',
                level=messages.SUCCESS,
            )

    @admin.display(description='KoboCollect')
    def collect_url(self, obj):

        if not (obj and obj.token):
            return '-'

        return DC_ENKETO_URL_TEMPLATE.format(obj.token)

    @admin.display(description='Enketo')
    def enketo_urls(self, obj):
        redis_client = get_redis_connection('enketo_redis_main')

        if not (obj and obj.token and obj.group):
            return '-'

        assets = list(obj.group.assets.only('uid', 'name'))
        xform_id_strings = get_xform_id_strings_by_asset_uid(
            [asset.uid for asset in assets]
        )

        items = ''
        for asset in assets:
            if not (xform_id_string := xform_id_strings.get(asset.uid)):
                continue
            enketo_id = redis_client.get(
                get_redis_key_for_token_and_xform(obj.token, xform_id_string)
            )
            if enketo_id is None:
                continue
            enketo_url = f'{settings.ENKETO_URL}/x/{enketo_id.decode()}'
            items = (
                items
                + f'• <a href="{enketo_url}" target="_blank">{asset.name} (#{asset.uid})</a><br>'  # noqa: E501
            )

        return mark_safe(items)

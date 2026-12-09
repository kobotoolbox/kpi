from rest_framework import serializers

from kobo.apps.asset_settings.schema_extensions.v2.fields import AssetSettingsField
from kpi.utils.schema_extensions.serializers import inline_serializer_class

UserAssetSettingsCreateRequest = inline_serializer_class(
    name='UserAssetSettingsCreateRequest',
    fields={'display_type': serializers.CharField(), 'settings': AssetSettingsField()},
)

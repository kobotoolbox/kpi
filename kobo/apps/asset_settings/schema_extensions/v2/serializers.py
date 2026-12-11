
from kobo.apps.asset_settings.schema_extensions.v2.fields import AssetSettingsField
from kpi.utils.schema_extensions.serializers import inline_serializer_class

UserAssetSettingsUpdateRequest = inline_serializer_class(
    name='UserAssetSettingsCreateRequest',
    fields={'settings': AssetSettingsField()},
)

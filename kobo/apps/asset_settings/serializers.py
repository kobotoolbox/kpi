from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from kobo.apps.asset_settings.models import UserAssetSettings


@extend_schema_field(OpenApiTypes.OBJECT)
class AssetSettingsField(serializers.JSONField):
    pass


class UserAssetSettingsSerializer(serializers.ModelSerializer):
    display_settings = AssetSettingsField()
    asset_uid = serializers.CharField(source='asset.uid', read_only=True)

    class Meta:
        model = UserAssetSettings
        exclude = ['user', 'asset']
        read_only_fields = ['date_created', 'date_modified']

    def get_asset_uid(self, instance):
        return instance.asset.uid


class UserAssetSettingsUpdateSerializer(UserAssetSettingsSerializer):

    class Meta:
        model = UserAssetSettings
        read_only_fields = ['display_type', 'date_created', 'date_modified']
        exclude = ['user', 'asset']

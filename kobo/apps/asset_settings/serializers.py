from rest_framework import serializers

from kobo.apps.asset_settings.models import UserAssetSettings
from kobo.apps.asset_settings.schema_extensions.v2.fields import AssetSettingsField


class UserAssetSettingsSerializer(serializers.ModelSerializer):
    settings = AssetSettingsField()
    asset_uid = serializers.CharField(source='asset.uid', read_only=True)

    class Meta:
        model = UserAssetSettings
        exclude = ['user', 'asset']
        read_only_fields = ['date_created', 'date_modified', 'display_type']


class UserAssetSettingsUpdateSerializer(UserAssetSettingsSerializer):

    class Meta:
        model = UserAssetSettings
        read_only_fields = ['display_type', 'date_created', 'date_modified']
        exclude = ['user', 'asset']

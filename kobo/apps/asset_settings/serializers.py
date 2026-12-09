from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework.exceptions import ValidationError as DRFValidationError

from kobo.apps.asset_settings.models import UserAssetSettings
from kobo.apps.asset_settings.schema_extensions.v2.fields import AssetSettingsField


class UserAssetSettingsSerializer(serializers.ModelSerializer):
    settings = AssetSettingsField()
    asset_uid = serializers.CharField(source='asset.uid', read_only=True)

    class Meta:
        model = UserAssetSettings
        exclude = ['user', 'asset']
        read_only_fields = ['date_created', 'date_modified']

    def create(self, validated_data):
        # some fields are added in after we call is_valid(). Make sure
        # the model is still ok
        soft_instance = UserAssetSettings(**validated_data)
        try:
            soft_instance.full_clean()
        except DjangoValidationError as e:
            raise DRFValidationError(serializers.as_serializer_error(e))
        return super().create(validated_data)


class UserAssetSettingsUpdateSerializer(UserAssetSettingsSerializer):

    class Meta:
        model = UserAssetSettings
        read_only_fields = ['display_type', 'date_created', 'date_modified']
        exclude = ['user', 'asset']

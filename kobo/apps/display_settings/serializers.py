from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from kobo.apps.display_settings.models import UserDisplaySettings


@extend_schema_field(OpenApiTypes.OBJECT)
class DisplaySettingsField(serializers.JSONField):
    pass


class UserDisplaySettingsSerializer(serializers.ModelSerializer):
    display_settings = DisplaySettingsField()

    class Meta:
        model = UserDisplaySettings
        exclude = ['user']
        read_only_fields = ['date_created', 'date_modified']


class UserDisplaySettingsUpdateSerializer(UserDisplaySettingsSerializer):

    class Meta:
        model = UserDisplaySettings
        read_only_fields = ['display_type', 'date_created', 'date_modified']
        exclude = ['user']

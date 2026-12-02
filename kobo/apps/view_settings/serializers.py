from rest_framework import serializers

from kobo.apps.view_settings.models import UserViewSettings


class UserViewSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserViewSettings
        fields = ['view_settings']

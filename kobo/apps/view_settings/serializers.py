from rest_framework import serializers

from kobo.apps.view_settings.models import UserViewSettings
from kobo.apps.kobo_auth.shortcuts import User

class UserViewSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserViewSettings
        fields = '__all__'
    user = serializers.HyperlinkedRelatedField(
        queryset=User.objects.all(),
        lookup_field='username',
        view_name='user-kpi-detail'
    )

class UserViewSettingsUpdateSerializer(UserViewSettingsSerializer):
    class Meta:
        model = UserViewSettings
        read_only_fields = ['user', 'view_type']

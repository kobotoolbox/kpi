from rest_framework import mixins, permissions, viewsets

from kobo.apps.view_settings.models import UserViewSettings
from kobo.apps.view_settings.serializers import UserViewSettingsSerializer


class UserViewSettingsView(
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
):
    serializer_class = UserViewSettingsSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = 'view_type'

    def get_queryset(self):
        return UserViewSettings.objects.filter(user=self.request.user)

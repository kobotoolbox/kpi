from rest_framework import mixins, permissions, viewsets, status
from rest_framework.response import Response

from kobo.apps.view_settings.models import UserViewSettings
from kobo.apps.view_settings.serializers import UserViewSettingsUpdateSerializer, UserViewSettingsSerializer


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


    def get_serializer_class(self):
        if self.action in ['update', 'partial_update']:
            return UserViewSettingsUpdateSerializer
        else:
            return UserViewSettingsSerializer

    def get_queryset(self):
        return UserViewSettings.objects.filter(user=self.request.user)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data={'user': request.user, **request.data})
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


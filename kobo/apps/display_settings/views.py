from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, permissions, viewsets

from kobo.apps.display_settings.models import UserDisplaySettings
from kobo.apps.display_settings.serializers import (
    UserDisplaySettingsSerializer,
    UserDisplaySettingsUpdateSerializer,
)
from kpi.utils.object_permission import get_database_user
from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import (
    open_api_200_ok_response,
    open_api_201_created_response,
    open_api_204_empty_response,
)
from kpi.versioning import APIV2Versioning


@extend_schema(tags=['User / team / organization / usage'])
@extend_schema_view(
    create=extend_schema(
        description=read_md('display_settings', 'create.md'),
        request=UserDisplaySettingsSerializer,
        responses=open_api_201_created_response(
            UserDisplaySettingsSerializer, raise_access_forbidden=False
        ),
    ),
    retrieve=extend_schema(
        description=read_md('display_settings', 'retrieve.md'),
        responses=open_api_200_ok_response(
            UserDisplaySettingsSerializer,
            validate_payload=False,
            raise_access_forbidden=False,
        ),
    ),
    partial_update=extend_schema(
        description=read_md('display_settings', 'update.md'),
        request=UserDisplaySettingsUpdateSerializer,
        responses=open_api_200_ok_response(
            UserDisplaySettingsSerializer, raise_access_forbidden=False
        ),
    ),
    destroy=extend_schema(
        description=read_md('display_settings', 'destroy.md'),
        responses=open_api_204_empty_response(
            validate_payload=False, raise_access_forbidden=False
        ),
    ),
)
class UserDisplaySettingsView(
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
):
    """
    Viewset for managing the current (authenticated) user's display settings

    Available actions:
    - create          → POST /me/display_settings/
    - retrieve        → GET /me/display_settings/{display_type}/
    - partial_update  → POST /me/display_settings/{display_type}/
    - delete          → DELETE /me/display_settings/{display_type}/


    Documentation:
    - docs/api/v2/me/display_settings/retrieve.md
    - docs/api/v2/me/display_settings/delete.md
    - docs/api/v2/me/display_settings/create.md
    - docs/api/v2/me/display_settings/update.md

    """

    serializer_class = UserDisplaySettingsSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = 'display_type'
    versioning_class = APIV2Versioning

    def get_serializer_class(self):
        if self.action == 'partial_update':
            return UserDisplaySettingsUpdateSerializer
        else:
            return UserDisplaySettingsSerializer

    def get_queryset(self):
        return UserDisplaySettings.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        user = get_database_user(self.request.user)
        serializer.save(user=user)

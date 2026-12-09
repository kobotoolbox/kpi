from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, permissions, viewsets
from rest_framework_extensions.mixins import NestedViewSetMixin

from kobo.apps.asset_settings.models import UserAssetSettings
from kobo.apps.asset_settings.schema_extensions.v2.serializers import (
    UserAssetSettingsCreateRequest,
)
from kobo.apps.asset_settings.serializers import (
    UserAssetSettingsSerializer,
    UserAssetSettingsUpdateSerializer,
)
from kpi.permissions import AssetViewerSettingsPermission
from kpi.utils.object_permission import get_database_user
from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import (
    open_api_200_ok_response,
    open_api_201_created_response,
    open_api_204_empty_response,
)
from kpi.utils.viewset_mixins import AssetNestedObjectViewsetMixin
from kpi.versioning import APIV2Versioning


@extend_schema(tags=['User / team / organization / usage'])
@extend_schema_view(
    create=extend_schema(
        description=read_md('asset_settings', 'create.md'),
        request=UserAssetSettingsCreateRequest,
        responses=open_api_201_created_response(
            UserAssetSettingsSerializer, raise_access_forbidden=False
        ),
    ),
    retrieve=extend_schema(
        description=read_md('asset_settings', 'retrieve.md'),
        responses=open_api_200_ok_response(
            UserAssetSettingsSerializer,
            validate_payload=False,
            raise_access_forbidden=False,
        ),
    ),
    partial_update=extend_schema(
        description=read_md('asset_settings', 'update.md'),
        request=UserAssetSettingsUpdateSerializer,
        responses=open_api_200_ok_response(
            UserAssetSettingsSerializer, raise_access_forbidden=False
        ),
    ),
    destroy=extend_schema(
        description=read_md('asset_settings', 'destroy.md'),
        responses=open_api_204_empty_response(
            validate_payload=False, raise_access_forbidden=False
        ),
    ),
)
class UserAssetSettingsView(
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    AssetNestedObjectViewsetMixin,
    NestedViewSetMixin,
):
    """
    Viewset for managing the current (authenticated) user's asset settings

    Available actions:
    - create          → POST /me/asset-settings/
    - retrieve        → GET /me/asset-settings/{uid_asset}/{display_type}/
    - partial_update  → POST /me/asset-settings/{uid_asset}/{display_type}/
    - delete          → DELETE /me/asset-settings/{uid_asset}/{display_type}/


    Documentation:
    - docs/api/v2/me/asset_settings/retrieve.md
    - docs/api/v2/me/asset_settings/delete.md
    - docs/api/v2/me/asset_settings/create.md
    - docs/api/v2/me/asset_settings/update.md

    """

    serializer_class = UserAssetSettingsSerializer
    permission_classes = [permissions.IsAuthenticated, AssetViewerSettingsPermission]
    lookup_field = 'display_type'
    versioning_class = APIV2Versioning

    def get_queryset(self):
        return UserAssetSettings.objects.filter(
            user=self.request.user, asset=self.asset
        )

    def get_serializer_class(self):
        if self.action == 'partial_update':
            return UserAssetSettingsUpdateSerializer
        else:
            return UserAssetSettingsSerializer

    def perform_create(self, serializer):
        user = get_database_user(self.request.user)
        serializer.save(user=user, asset=self.asset)

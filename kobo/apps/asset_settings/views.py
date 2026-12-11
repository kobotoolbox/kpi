from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.fields import get_error_detail
from rest_framework_extensions.mixins import NestedViewSetMixin

from kobo.apps.asset_settings.models import UserAssetSettings
from kobo.apps.asset_settings.schema_extensions.v2.serializers import (
    UserAssetSettingsUpdateRequest,
)
from kobo.apps.asset_settings.serializers import (
    UserAssetSettingsSerializer,
)
from kpi.permissions import AssetViewerSettingsPermission
from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import (
    open_api_200_ok_response,
    open_api_201_created_response,
)
from kpi.utils.viewset_mixins import AssetNestedObjectViewsetMixin
from kpi.versioning import APIV2Versioning


@extend_schema(tags=['User / team / organization / usage'])
@extend_schema_view(
    retrieve=extend_schema(
        description=read_md('asset_settings', 'retrieve.md'),
        responses={
            **open_api_200_ok_response(
                UserAssetSettingsSerializer,
                validate_payload=False,
                raise_access_forbidden=False,
            ),
            **open_api_201_created_response(
                UserAssetSettingsSerializer,
                validate_payload=True,
                raise_access_forbidden=False,
            ),
        },
    ),
    update=extend_schema(
        description=read_md('asset_settings', 'update.md'),
        request=UserAssetSettingsUpdateRequest,
        responses={
            **open_api_200_ok_response(
                UserAssetSettingsSerializer,
                validate_payload=True,
                raise_access_forbidden=False,
            ),
            **open_api_201_created_response(
                UserAssetSettingsSerializer,
                validate_payload=True,
                raise_access_forbidden=False,
            ),
        },
    ),
)
class UserAssetSettingsView(
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
    AssetNestedObjectViewsetMixin,
    NestedViewSetMixin,
):
    """
    Viewset for managing the current (authenticated) user's asset settings

    Available actions:
    - retrieve          → GET /me/asset-settings/{uid_asset}/{display_type}/
    - update or create  → PUT /me/asset-settings/{uid_asset}/{display_type}/


    Documentation:
    - docs/api/v2/me/asset_settings/retrieve.md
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

    def get_object(self):
        display_type = self.kwargs['display_type']
        try:
            UserAssetSettings.display_type.field.clean(display_type, None)
        except DjangoValidationError as e:
            raise DRFValidationError(detail={'display_type': get_error_detail(e)})
        try:
            obj, created = UserAssetSettings.objects.get_or_create(
                user=self.request.user,
                asset=self.asset,
                display_type=self.kwargs['display_type'],
                defaults={'settings': {}},
            )
        except IntegrityError:
            return super().get_object()
        self._created = created
        return obj

    def retrieve(self, request, *args, **kwargs):
        initial_response = super().retrieve(request, *args, **kwargs)
        if getattr(self, '_created', False):
            initial_response.status_code = status.HTTP_201_CREATED
        return initial_response

    def update(self, request, *args, **kwargs):
        initial_response = super().update(request, *args, **kwargs)
        if getattr(self, '_created', False):
            initial_response.status_code = status.HTTP_201_CREATED
        return initial_response

    def perform_update(self, serializer):
        return serializer.save(
            user=self.request.user,
            asset=self.asset,
            display_type=self.kwargs['display_type'],
        )

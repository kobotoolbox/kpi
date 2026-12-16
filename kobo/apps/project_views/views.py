from typing import Union

from django.conf import settings
from django.db import transaction
from django.db.models.query import QuerySet
from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.organizations.models import OrganizationUser
from kpi.constants import ASSET_TYPE_SURVEY
from kpi.filters import AssetOrderingFilter, SearchFilter
from kpi.mixins.asset import AssetViewSetListMixin
from kpi.mixins.object_permission import ObjectPermissionViewSetMixin
from kpi.models import Asset, ProjectViewExportTask
from kpi.paginators import NoCountPagination
from kpi.permissions import IsAuthenticated
from kpi.serializers.v2.asset import (
    AssetListCountSerializer,
    AssetMetadataExtraListSerializer,
    AssetMetadataListSerializer,
    AssetMinimalListSerializer,
)
from kpi.serializers.v2.user import UserListSerializer
from kpi.tasks import export_task_in_background
from kpi.utils.object_permission import get_database_user
from kpi.utils.project_views import get_region_for_view, user_has_view_perms
from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import open_api_200_ok_response
from .models.project_view import ProjectView
from .schema_extensions.v2.serializers import (
    ProjectViewAssetResponse,
    ProjectViewExportCreateResponse,
    ProjectViewExportResponse,
    ProjectViewListResponse,
    ProjectViewUserResponse,
)
from .serializers import ProjectViewSerializer


@extend_schema(tags=['User / team / organization / usage'])
@extend_schema_view(
    assets=extend_schema(
        description=read_md('project_views', 'assets.md'),
        responses=open_api_200_ok_response(
            ProjectViewAssetResponse(many=True),
            raise_access_forbidden=False,
        ),
        parameters=[
            OpenApiParameter(
                name='start',
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description='Paginate results with start parameter',
            ),
            OpenApiParameter(
                name='limit',
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description='Paginate results with limit parameter',
            ),
            OpenApiParameter(
                name='extra_fields',
                type=str,
                enum=['on'],
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    'Superusers only: `on` adds `status`, `summary`, `version_id`, '
                    '`version__content_hash`, `deployed_version_id` and '
                    '`version_count` to each project'
                ),
            ),
        ],
    ),
    list=extend_schema(
        description=read_md('project_views', 'list.md'),
        responses=open_api_200_ok_response(
            ProjectViewListResponse,
            require_auth=False,
            validate_payload=False,
            raise_not_found=False,
        ),
    ),
    retrieve=extend_schema(
        description=read_md('project_views', 'retrieve.md'),
        responses=open_api_200_ok_response(
            ProjectViewListResponse,
            require_auth=False,
            validate_payload=False,
        ),
    ),
    users=extend_schema(
        description=read_md('project_views', 'user.md'),
        responses=open_api_200_ok_response(
            ProjectViewUserResponse(many=True),
            require_auth=False,
            validate_payload=False,
        ),
        parameters=[
            OpenApiParameter(
                name='start',
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description='Paginate results with start parameter',
            ),
            OpenApiParameter(
                name='limit',
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description='Paginate results with limit parameter',
            ),
        ],
    ),
    asset_counts=extend_schema(
        description=read_md('project_views', 'asset_counts.md'),
        responses=open_api_200_ok_response(
            AssetListCountSerializer,
            require_auth=False,
            validate_payload=False,
            raise_access_forbidden=False,
        ),
    ),
    asset_minimal_list=extend_schema(
        description=read_md('project_views', 'asset_minimal_list.md'),
        responses=open_api_200_ok_response(
            AssetMinimalListSerializer(many=True),
            require_auth=False,
            validate_payload=False,
            raise_access_forbidden=False,
        ),
        parameters=[
            OpenApiParameter(
                name='q',
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description='Filter the results with search query',
            ),
            OpenApiParameter(
                name='limit',
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description='Number of results to return per page.',
            ),
            OpenApiParameter(
                name='start',
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description='The initial index from which to return the results.',
            ),
        ],
    ),
)
class ProjectViewViewSet(
    AssetViewSetListMixin, ObjectPermissionViewSetMixin, viewsets.ReadOnlyModelViewSet
):
    """
     Viewset for managing the shared project of current user

    Available actions:
     - assets        → GET   /api/v2/project-views/{uid_project_view}/assets/
     - asset-counts   → GET   /api/v2/project-views/{uid_project_view}/assets/counts/
     - asset-minimal-list  → GET   /api/v2/project-views/{uid_project_view}/assets/minimal-list/  # noqa: E501
     - export_list   → GET   /api/v2/project-views/{uid_project_view}/{obj_type}/export/
     - export_post   → POST  /api/v2/project-views/{uid_project_view}/{obj_type}/export/
     - list          → GET   /api/v2/project-views/
     - retrieve      → GET   /api/v2/project-views/{uid_project_view}/
     - users         → GET   /api/v2/project-views/{uid_project_view}/users

     Documentation:
     - docs/api/v2/project-views/assets.md
     - docs/api/v2/project-views/asset_counts.md
     - docs/api/v2/project-views/asset_minimal_list.md
     - docs/api/v2/project-views/export_list.md
     - docs/api/v2/project-views/export_post.md
     - docs/api/v2/project-views/list.md
     - docs/api/v2/project-views/retrieve.md
     - docs/api/v2/project-views/users.md
    """
    serializer_class = ProjectViewSerializer
    permission_classes = (IsAuthenticated,)
    lookup_field = 'uid'
    lookup_url_kwarg = 'uid_project_view'
    filter_backends = [SearchFilter]
    search_default_field_lookups = [
        'name__icontains',
    ]
    # Project views are configured by an admin and scoped to their members, so
    # exposing the owner's email as a filterable field is acceptable here even
    # though it is denied globally.
    allowed_lookup_fields_override = {
        'kobo_auth.user': frozenset({
            'email',
            'extra_details',
            'username',
        })
    }
    min_search_characters = 2
    ordering_fields = AssetOrderingFilter.DEFAULT_ORDERING_FIELDS
    queryset = ProjectView.objects.all()

    def get_queryset(self, *args, **kwargs):
        user = get_database_user(self.request.user)
        return self.queryset.filter(users=user)

    @action(
        detail=True,
        methods=['GET'],
        filter_backends=[SearchFilter, AssetOrderingFilter],
        pagination_class=NoCountPagination,
    )
    def assets(self, request, uid_project_view):
        if not user_has_view_perms(request.user, uid_project_view):
            raise Http404
        assets = Asset.objects.filter(asset_type=ASSET_TYPE_SURVEY).defer(
            'content',
            'report_styles',
            'report_custom',
            'map_styles',
            'map_custom',
            'advanced_features',
            'known_cols',
            'data_sharing',
            'paired_data',
        )
        queryset = self.filter_queryset(
            self._get_regional_queryset(assets, uid_project_view, obj_type='asset')
        ).select_related(
            'owner', 'owner__extra_details'
        )
        page = self.paginate_queryset(queryset)
        self._cache_asset_ids(page)
        serializer_class = (
            AssetMetadataExtraListSerializer
            if self._with_extra_fields()
            else AssetMetadataListSerializer
        )
        serializer = serializer_class(
            self._attach_xforms_to_assets(page),
            many=True,
            read_only=True,
            context=self.get_serializer_context(),
        )
        return self.get_paginated_response(serializer.data)

    @action(detail=True, methods=['GET'], url_path='assets/counts')
    def asset_counts(self, request, uid_project_view):
        if not user_has_view_perms(request.user, uid_project_view):
            raise Http404
        assets = Asset.objects.filter(asset_type=ASSET_TYPE_SURVEY).only(
            '_deployment_status'
        )
        queryset = self.filter_queryset(
            self._get_regional_queryset(assets, uid_project_view, obj_type='asset')
        )
        serializer = AssetListCountSerializer(
            queryset, context=self.get_serializer_context()
        )
        return Response(serializer.data)

    @action(
        detail=True,
        methods=['GET'],
        url_path='assets/minimal-list',
        pagination_class=NoCountPagination,
    )
    def asset_minimal_list(self, request, uid_project_view, *args, **kwargs):
        if not user_has_view_perms(request.user, uid_project_view):
            raise Http404
        assets = Asset.objects.only('uid', 'name', '_deployment_status')
        queryset = self.filter_queryset(
            self._get_regional_queryset(assets, uid_project_view, obj_type='asset')
        )
        page = self.paginate_queryset(queryset)
        serializer = AssetMinimalListSerializer(
            page, many=True, context=self.get_serializer_context()
        )
        return self.get_paginated_response(serializer.data)

    @extend_schema(
        description=read_md('project_views', 'export_list.md'),
        responses=open_api_200_ok_response(ProjectViewExportResponse),
        methods=['GET'],
    )
    @extend_schema(
        description=read_md('project_views', 'export_post.md'),
        request=None,
        responses=open_api_200_ok_response(
            ProjectViewExportCreateResponse,
        ),
        methods=['POST'],
    )
    @action(
        detail=True,
        methods=['GET', 'POST'],
        url_path='(?P<obj_type>(assets|users))/export',
    )
    def export(self, request, uid_project_view, obj_type):
        user = request.user
        uid = uid_project_view

        if not user_has_view_perms(user, uid):
            raise Http404

        if request.method == 'GET':
            export = ProjectViewExportTask.objects.filter(
                user=user, data__view=uid, data__type=obj_type
            ).last()
            res = {}

            if export:
                res = {'status': export.status}
                if export.result:
                    res['result'] = request.build_absolute_uri(export.result.url)

            return Response(res)

        export_task = ProjectViewExportTask.objects.create(
            user=user,
            data={
                'view': uid,
                'type': obj_type,
            },
        )

        # Have Celery run the export in the background
        transaction.on_commit(
            lambda: export_task_in_background.delay(
                export_task_uid=export_task.uid,
                username=user.username,
                export_task_name='kpi.ProjectViewExportTask',
            )
        )

        return Response({'status': export_task.status})

    @action(detail=True, methods=['GET'])
    def users(self, request, uid_project_view):
        uid = uid_project_view
        if not user_has_view_perms(request.user, uid):
            raise Http404
        users = User.objects.all()
        queryset = self.filter_queryset(
            self._get_regional_queryset(users, uid, obj_type='user')
            .exclude(pk=settings.ANONYMOUS_USER_ID)
            .select_related('extra_details')
            .order_by('id')
        )

        return self._get_regional_response(
            queryset, serializer_class=UserListSerializer
        )

    def get_serializer_context(self):
        context_ = super().get_serializer_context()
        context_['request'] = self.request
        if not self._asset_ids:
            return context_

        context_['asset_ids_cache'] = self._asset_ids
        context_['organizations_per_asset'] = self.get_organizations_per_asset_ids(
            self._asset_ids
        )
        context_['mmo_organization_ids'] = self.get_mmo_organization_ids(
            context_['organizations_per_asset']
        )

        if self._with_extra_fields():
            context_['object_permissions_per_asset'] = self.cache_all_assets_perms(
                self._asset_ids
            )
            (
                context_['permission_asset_ids'],
                context_['shared_asset_ids'],
            ) = self.get_shared_asset_ids(self._asset_ids)
            context_['versions_per_asset'] = self.get_versions_per_asset_ids(
                self._asset_ids
            )

        return context_

    def _get_regional_response(self, queryset, serializer_class):
        self.__filtered_queryset = queryset

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self._get_regional_serializer(
                page, serializer_class=serializer_class
            )
            return self.get_paginated_response(serializer.data)

        serializer = self._get_regional_serializer(
            queryset, serializer_class=serializer_class
        )
        return Response(serializer.data)

    def _get_regional_serializer(
        self,
        queryset: QuerySet,
        serializer_class: Union[
            AssetMetadataListSerializer, UserListSerializer
        ],
    ):
        context_ = self.get_serializer_context()

        return serializer_class(
            queryset,
            many=True,
            read_only=True,
            context=context_,
        )

    @staticmethod
    def _get_regional_queryset(
        queryset: QuerySet, uid: str, obj_type: str = 'asset'
    ) -> QuerySet:
        region = get_region_for_view(uid)

        pv = ProjectView.objects.prefetch_related('organizations').get(uid=uid)

        # Deactivated accounts, including the placeholders left behind by account
        # removal, must not show up in project views, nor must their projects.
        if obj_type == 'user':
            queryset = queryset.filter(is_active=True)
        else:
            queryset = queryset.filter(owner__is_active=True)

        if '*' not in region:
            if obj_type == 'user':
                queryset = queryset.filter(extra_details__data__country__in=region)
            else:
                queryset = queryset.filter(settings__country_codes__in_array=region)

        if pv.organizations.all():
            # Filter on members with a subquery: it keeps one row per user or
            # asset, so the query needs no `DISTINCT`.
            member_ids = OrganizationUser.objects.filter(
                organization__in=pv.organizations.all()
            ).values('user_id')
            if obj_type == 'user':
                queryset = queryset.filter(pk__in=member_ids)
            else:
                queryset = queryset.filter(owner_id__in=member_ids)

        return queryset

    def _with_extra_fields(self) -> bool:
        """
        Whether the asset list adds the fields of `AssetMetadataExtraListSerializer`,
        which only superusers can request
        """

        return (
            self.action == 'assets'
            and self.request.query_params.get('extra_fields') == 'on'
            and self.request.user.is_superuser
        )

from django.db import ProgrammingError
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.filters import OrderingFilter
from rest_framework.response import Response

from kobo.apps.audit_log.permissions import SuperUserPermission
from kobo.apps.user_reports.models import UserReports
from kobo.apps.user_reports.paginators import UserReportsPagination
from kobo.apps.user_reports.seralizers import UserReportsSerializer
from kpi.filters import SearchFilter
from kpi.paginators import use_constance_config_limit
from kpi.permissions import IsAuthenticated
from kpi.schema_extensions.v2.user_reports.serializers import UserReportsListResponse
from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import open_api_200_ok_response


@extend_schema(
    tags=['Server logs (superusers)'],
)
@extend_schema_view(
    list=extend_schema(
        description=read_md('kpi', 'user_reports/list.md'),
        responses=open_api_200_ok_response(
            UserReportsListResponse,
            require_auth=False,
        ),
    ),
)
class UserReportsViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """
    Available actions:
    - list          → GET     /api/v2/user-reports/

    Documentation:
    - docs/api/v2/users_reports/list.md
    """

    queryset = UserReports.objects.all()
    serializer_class = UserReportsSerializer
    pagination_class = use_constance_config_limit(UserReportsPagination)
    permission_classes = (IsAuthenticated, SuperUserPermission)
    filter_backends = [DjangoFilterBackend, OrderingFilter, SearchFilter]

    search_default_field_lookups = ['username__icontains']

    ordering_fields = [
        'username',
        'email',
        'date_joined',
        'last_login',
        'service_usage__total_storage_bytes',
        'service_usage__total_submission_count__current_period',
        'service_usage__total_submission_count__cumulative',
        'service_usage__total_nlp_usage__asr_seconds_all_time',
        'service_usage__total_nlp_usage__mt_characters_all_time',
        'asset_count',
        'active_project_count',
    ]
    # `id` breaks the ties between the rows of a user who has several
    # organizations, and `idx_user_reports_mv_username_id` serves this order
    ordering = ['username', 'id']
    search_fields = ['username', 'email', 'first_name', 'last_name']

    def list(self, request, *args, **kwargs):
        try:
            return super().list(request, *args, **kwargs)
        except ProgrammingError as e:
            if 'relation "user_reports_userreportsmv" does not exist' in str(e):  # noqa
                return Response(
                    {
                        'details': 'The data source for user reports is missing. '
                        'Please run `./manage.py manage_user_reports_mv --create` to '
                        'create the materialized view: user_reports_userreportsmv.',
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            raise e

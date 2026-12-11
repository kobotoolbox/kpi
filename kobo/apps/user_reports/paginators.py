from constance import config
from django.conf import settings
from django.utils.translation import gettext as t
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import CursorPagination

from kpi.paginators import NoCountPagination

CURSOR_QUERY_PARAM = 'cursor'

# Parameters that set the order or the position of a page, which the cursor
# does on its own: any of them switches to offset pagination
OFFSET_QUERY_PARAMS = ('ordering', 'start', 'offset', 'page', 'page_size')


class UserReportsCursorPagination(CursorPagination):
    """
    Cursor pagination in `username, id` order.

    The `idx_user_reports_mv_username_id` index serves this order, so every
    page jumps straight to its position, however deep it is.
    """

    cursor_query_param = CURSOR_QUERY_PARAM
    ordering = ('username', 'id')
    page_size = settings.DEFAULT_API_PAGE_SIZE
    page_size_query_param = 'limit'

    def get_ordering(self, request, queryset, view):
        # Always the fixed order, even though the view has an `OrderingFilter`:
        # `UserReportsPagination` uses offset pagination for an `ordering`, and
        # refuses one sent with a cursor.
        return self.ordering


class UserReportsPagination(NoCountPagination):
    """
    Cursor pagination, or offset pagination when the request has one of
    `OFFSET_QUERY_PARAMS` and no `cursor` parameter.

    A deep offset reads every row that it skips, which gets slow on the whole
    view. A cursor does not, which makes it the way to export every row.
    `limit` sets the page size in both modes, and both use the `username, id`
    order unless `ordering` sets another one.

    In both modes, `USER_REPORTS_PAGE_SIZE_LIMIT` caps the page size, the
    default one included.
    """

    _cursor_paginator = None

    def __init__(self):
        # Read for each request, so that a change of the constance setting
        # applies without a restart
        self.max_limit = config.USER_REPORTS_PAGE_SIZE_LIMIT

    def get_paginated_response(self, data):
        if self._cursor_paginator:
            return self._cursor_paginator.get_paginated_response(data)
        return super().get_paginated_response(data)

    def get_schema_operation_parameters(self, view):
        return super().get_schema_operation_parameters(view) + [
            {
                'name': CURSOR_QUERY_PARAM,
                'required': False,
                'in': 'query',
                'description': (
                    'Position of the page in cursor pagination, the default '
                    'mode, in `username` order: follow `next` instead of '
                    'setting it. Cannot be used with `ordering`, `start`, '
                    '`offset`, `page` or `page_size`.'
                ),
                'schema': {'type': 'string'},
            },
        ]

    def paginate_queryset(self, queryset, request, view=None):
        offset_params = [p for p in OFFSET_QUERY_PARAMS if p in request.query_params]
        if CURSOR_QUERY_PARAM in request.query_params:
            if offset_params:
                raise ValidationError(
                    {
                        param: [t('Cannot be used with `cursor`.')]
                        for param in offset_params
                    }
                )
        elif offset_params:
            return super().paginate_queryset(queryset, request, view)

        self._cursor_paginator = UserReportsCursorPagination()
        self._cursor_paginator.max_page_size = self.max_limit
        self._cursor_paginator.page_size = min(
            settings.DEFAULT_API_PAGE_SIZE, self.max_limit
        )
        return self._cursor_paginator.paginate_queryset(queryset, request, view)

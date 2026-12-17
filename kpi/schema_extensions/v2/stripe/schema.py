from drf_spectacular.plumbing import (
    build_array_type,
    build_basic_type,
    build_object_type,
)
from drf_spectacular.types import OpenApiTypes

PRODUCT_TYPE_ENUM = [
    ('good', 'Good'),
    ('service', 'Service'),
]

PRICE_TYPE_ENUM = [
    ('one_time', 'One-time'),
    ('recurring', 'Recurring'),
]


USAGE_TYPE_ENUM = [
    ('metered', 'Metered'),
    ('licensed', 'Licensed'),
]


INTERVAL_ENUM = [
    ('day', 'Day'),
    ('week', 'Week'),
    ('month', 'Month'),
    ('year', 'Year'),
]


# For now, only including the fields the frontend reads.
SUBSCRIPTION_SCHEDULE_PHASE_SCHEMA = build_object_type(
    properties={
        'start_date': build_basic_type(OpenApiTypes.INT),
        'end_date': build_basic_type(OpenApiTypes.INT),
        'items': build_array_type(
            schema=build_object_type(
                properties={'price': build_basic_type(OpenApiTypes.STR)},
                required=['price'],
            )
        ),
    },
    required=['start_date', 'end_date', 'items'],
)

SUBSCRIPTION_SCHEDULE_PHASES_SCHEMA = {
    **build_array_type(schema=SUBSCRIPTION_SCHEDULE_PHASE_SCHEMA),
    'type': ['array', 'null'],
}

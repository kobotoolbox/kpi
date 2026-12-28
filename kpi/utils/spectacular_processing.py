from allauth.account.adapter import get_adapter
from drf_spectacular.generators import EndpointEnumerator, SchemaGenerator

from kobo.apps.accounts.constants import ALLAUTH_RATE_LIMIT_ERROR_CODE

OPEN_ROSA_ENDPOINTS = [
    # OpenRosa endpoints for adding submissions as an authenticated user
    '/formList',
    '/submission',
    '/xformsManifest/{pk}',
    '/xformsMedia/{pk}/{metadata}',
    # OpenRosa endpoints for adding submissions as an anonymous user
    '/{username}/formList',
    '/{username}/submission',
    '/{username}/xformsManifest/{pk}',
    '/{username}/xformsMedia/{pk}/{metadata}',
    # OpenRosa endpoints for adding submissions as data collector
    '/collector/{token}/formList',
    '/collector/{token}/xformsManifest/{pk}',
    '/collector/{token}/xformsMedia/{pk}/{metadata}',
    '/collector/{token}/submission',
    # OpenRosa endpoints for editing submissions
    '/api/v2/asset_snapshots/{uid_asset_snapshot}/formList',
    '/api/v2/asset_snapshots/{uid_asset_snapshot}/manifest',
    '/api/v2/asset_snapshots/{uid_asset_snapshot}/submission',
]


class OpenRosaAPIEndpointEnumerator(EndpointEnumerator):
    """
    Filters endpoint paths and returns only those that belong to the OpenRosa API.
    """

    def _get_api_endpoints(self, patterns, prefix):
        endpoints = super()._get_api_endpoints(patterns, prefix)

        filtered = []

        for path, path_regex, method, callback in endpoints:
            if path not in OPEN_ROSA_ENDPOINTS:
                continue

            filtered.append((path, path_regex, method, callback))

        return filtered


class OpenRosaAPISchemaGenerator(SchemaGenerator):
    endpoint_inspector_cls = OpenRosaAPIEndpointEnumerator


class V2APIEndpointEnumerator(EndpointEnumerator):
    """
    Filters endpoint paths and returns only those that belong to the `v2` API.
    """

    def _get_api_endpoints(self, patterns, prefix):
        endpoints = super()._get_api_endpoints(patterns, prefix)

        filtered = []
        seen = []

        for path, path_regex, method, callback in endpoints:

            if path in OPEN_ROSA_ENDPOINTS:
                continue

            normalized_path = path.rstrip('/')
            if (normalized_path, method) in seen:
                continue

            seen.append((normalized_path, method))
            filtered.append((path, path_regex, method, callback))

        return filtered


class V2APISchemaGenerator(SchemaGenerator):
    endpoint_inspector_cls = V2APIEndpointEnumerator


def merge_allauth_headless_schema(result, generator, request, public):
    """
    Spectacular postprocessing hook to automatically add the `django-allauth` headless
    OpenAPI specifications into the generated schema.
    """
    try:
        from allauth.headless.spec.internal.schema import get_schema
    except ImportError:
        return result

    # Paths come mounted where `kobo/urls.py` includes allauth's headless routes,
    # with the client written in, as `HEADLESS_CLIENTS` has only one
    allauth_schema = get_schema()
    if not allauth_schema:
        return result

    allauth_paths = allauth_schema.get('paths', {})
    allauth_components = allauth_schema.get('components', {})
    rate_limited_response_example = {
        'value': {
            'status': 429,
            'errors': [
                {
                    'message': get_adapter().error_messages[
                        ALLAUTH_RATE_LIMIT_ERROR_CODE
                    ],
                    'code': ALLAUTH_RATE_LIMIT_ERROR_CODE,
                    'param': '__all__',
                }
            ],
        }
    }

    error_json_content = {
        **allauth_components['responses']['Error']['content']['application/json'],
        'example': rate_limited_response_example,
    }
    rate_limit_response = {
        **allauth_components['responses']['TooManyRequests'],
        'content': {'application/json': error_json_content},
    }

    for path, path_spec in allauth_paths.items():
        # Orval names the frontend's hooks after these IDs, e.g.
        # `api_v2_allauth_browser_v1_auth_login_post`
        operation_id_prefix = path.strip('/').replace('/', '_').replace('-', '_')
        for method, operation in path_spec.items():
            if operation['summary'] in ['Login', 'Two-factor authentication']:
                operation.setdefault('responses', {}).update(
                    {
                        '429': rate_limit_response,
                    }
                )

            operation['operationId'] = f'{operation_id_prefix}_{method}'
            operation['tags'] = ['Authentication (Allauth Headless)']
    result.setdefault('paths', {}).update(allauth_paths)

    # Merge all OpenAPI components (schemas, parameters, responses, etc)
    if 'components' not in result:
        result['components'] = {}

    for comp_type, comp_dict in allauth_components.items():
        if comp_type not in result['components']:
            result['components'][comp_type] = {}
        result['components'][comp_type].update(comp_dict)

    return result

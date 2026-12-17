from typing import Optional, Union

from django.conf import settings
from django.shortcuts import Http404
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as t
from django.views.decorators.cache import never_cache
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework_extensions.mixins import NestedViewSetMixin

from kpi.exceptions import (
    AttachmentNotFoundException,
    FFMpegException,
    InvalidXPathException,
    NotSupportedFormatException,
    SubmissionNotFoundException,
    XPathNotFoundException,
)
from kpi.permissions import SubmissionPermission
from kpi.renderers import MediaFileRenderer, MP3ConversionRenderer
from kpi.utils.schema_extensions.markdown import read_md
from kpi.utils.schema_extensions.response import open_api_200_ok_response
from kpi.utils.viewset_mixins import AssetNestedObjectViewsetMixin

thumbnail_suffixes_pattern = 'original|' + '|'.join(
    [suffix for suffix in settings.THUMB_CONF]
)


@extend_schema(
    tags=['Survey data'],
    parameters=[
        OpenApiParameter(
            name='uid_asset',
            type=str,
            location=OpenApiParameter.PATH,
            required=True,
            description='UID of the parent asset',
        ),
        OpenApiParameter(
            name='uid_data',
            type=str,
            location=OpenApiParameter.PATH,
            required=True,
            description='UID of the parent data',
        ),
    ],
)
@extend_schema_view(
    list=extend_schema(
        description=read_md('kpi', 'asset_attachments/list.md'),
        parameters=[
            OpenApiParameter(
                name='xpath',
                required=True,
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='format',
                required=False,
                type=OpenApiTypes.STR,
                enum=['mp3'],
                location=OpenApiParameter.QUERY,
            ),
        ],
        responses=open_api_200_ok_response(
            description='Will return a content type with the type of the attachment as well as the attachment itself.',  # noqa: E501
            error_media_type='application/json',
            require_auth=False,
            raise_access_forbidden=False,
        ),
    ),
    retrieve=extend_schema(
        description=read_md('kpi', 'asset_attachments/retrieve.md'),
        parameters=[
            OpenApiParameter(
                name='format',
                required=False,
                type=OpenApiTypes.STR,
                enum=['mp3'],
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='id',
                type=int,
                location=OpenApiParameter.PATH,
                required=True,
                description='ID of the attachment',
            ),
        ],
        responses=open_api_200_ok_response(
            description='Will return a content type with the type of the attachment as well as the attachment itself.',  # noqa: E501
            error_media_type='application/json',
            require_auth=False,
            raise_access_forbidden=False,
        ),
        operation_id='attachment_retrieve',
    ),
    thumb=extend_schema(
        description=read_md('kpi', 'asset_attachments/suffix.md'),
        responses=open_api_200_ok_response(
            description='Will return a content type with the type of the attachment as well as the attachment itself in the demanded format.',  # noqa: E501
            require_auth=False,
            raise_access_forbidden=False,
            validate_payload=False,
        ),
        parameters=[
            OpenApiParameter(
                name='id',
                type=int,
                location=OpenApiParameter.PATH,
                required=True,
                description='ID of the attachment',
            ),
        ],
        operation_id='attachment_thumbnail',
    ),
)
# Attachments are private: the browser must not store them.
@method_decorator(never_cache, name='dispatch')
class AttachmentViewSet(
    NestedViewSetMixin,
    AssetNestedObjectViewsetMixin,
    viewsets.ViewSet
):
    # TODO: Need to change response util so we can accept a media_type for the errors
    #   examples and so that we pass kwargs to the generic response (so we can pass
    #   for example, a description). (PR for asset (5783) needs to be merged first, then
    #   have an option to only get the demanded media_type on the errors only if we have
    #   one, otherwise we keep the default that comes with the serializer.
    #   CURRENTLY: description will not show since we haven't given kwargs
    #       and the errors won't have the correct media_type.
    """
    ViewSet for managing the current user's asset attachment

    Available actions:
    - list            → GET /api/v2/assets/{uid_asset}/data/{uid_data}/attachments/
    - retrieve        → GET /api/v2/assets/{uid_asset}/data/{uid_data}/attachments/{id}/
    - thumb (suffix)  → GET /api/v2/assets/{uid_asset}/data/{uid_data}/attachments/{id}/{suffix}/  # noqa: E501

    Documentation:
    - docs/api/v2/asset_attachments/list.md
    - docs/api/v2/asset_attachments/retrieve.md
    - docs/api/v2/asset_attachments/suffix.md
    """
    renderer_classes = (
        MediaFileRenderer,
    )
    permission_classes = (SubmissionPermission,)

    def retrieve(self, request, pk, *args, **kwargs):
        # Since endpoint is needed for KobocatDeploymentBackend to overwrite
        # Mongo attachments URL with their primary keys or uid (instead of their XPath)
        submission_id_or_uuid = kwargs['uid_data']
        return self._get_response(
            request,
            submission_id_or_uuid,
            attachment_id_or_uid=pk,
            suffix=kwargs.get('suffix'),
        )

    @action(
        detail=True,
        methods=['GET'],
        url_path=f'(?P<suffix>({thumbnail_suffixes_pattern}))',
    )
    def thumb(self, request, pk, suffix, *args, **kwargs):
        if suffix != 'original':
            kwargs['suffix'] = suffix
        return self.retrieve(request, pk, *args, **kwargs)

    def list(self, request, *args, **kwargs):
        submission_id_or_uuid = kwargs['uid_data']
        try:
            xpath = request.query_params['xpath']
        except KeyError:
            raise serializers.ValidationError({
                'detail': t('`xpath` query parameter is required')
            }, 'xpath_missing')

        return self._get_response(request, submission_id_or_uuid, xpath=xpath)

    def get_renderers(self):
        if self.action == 'retrieve' or self.action == 'list':
            return [
                MediaFileRenderer(),
                MP3ConversionRenderer(),
            ]
        return super().get_renderers()

    def _get_response(
        self,
        request,
        submission_id_or_uuid: Union[str, int],
        attachment_id_or_uid: Optional[Union[str, int]] = None,
        xpath: Optional[str] = None,
        suffix: Optional[str] = None,
    ) -> Response:

        try:
            attachment = self.asset.deployment.get_attachment(
                submission_id_or_uuid, request.user, attachment_id_or_uid, xpath
            )
        except (SubmissionNotFoundException, AttachmentNotFoundException):
            raise Http404
        except InvalidXPathException:
            raise serializers.ValidationError({
                'detail': t('Invalid XPath syntax')
            }, 'invalid_xpath')
        except XPathNotFoundException:
            raise serializers.ValidationError({
                'detail': t('The path could not be found in the submission')
            }, 'xpath_not_found')

        try:
            protected_path = attachment.protected_path(
                format_=request.accepted_renderer.format,
                suffix=suffix,
            )
        except FFMpegException:
            raise serializers.ValidationError({
                'detail': t('The error occurred during conversion')
            }, 'ffmpeg_error')
        except NotSupportedFormatException:
            raise serializers.ValidationError({
                'detail': t('Conversion is not supported for {}').format(
                    attachment.mimetype
                )
            }, 'not_supported_format')

        # If unit tests are running, pytest webserver does not support
        # `X-Accel-Redirect` header (or ignores it?). We need to pass
        # the content to the Response object
        if settings.TESTING:
            # setting the content type to `None` here allows the renderer to
            # specify the content type for the response.
            content_type = (
                attachment.mimetype
                if request.accepted_renderer.format != MP3ConversionRenderer.format
                else None
            )
            return Response(
                attachment.media_file,
                content_type=content_type,
            )

        # Otherwise, let NGINX determine the correct content type and serve
        # the file
        headers = {
            'Content-Disposition': (
                f'{attachment.content_disposition}; '
                f'filename={attachment.media_file_basename}'
            ),
            'X-Accel-Redirect': protected_path
        }
        response = Response(content_type='', headers=headers)
        return response

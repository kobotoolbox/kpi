from __future__ import annotations

import abc
import copy
import datetime
import json
import os
import uuid
from contextlib import contextmanager
from datetime import date
from typing import Iterator, Optional, Union

from bson import json_util
from django.conf import settings
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation
from django.db.models.query import QuerySet
from django.utils import timezone
from django.utils.translation import gettext_lazy as t
from redis import Redis
from redis.client import Pipeline
from rest_framework import serializers
from rest_framework.pagination import _positive_int as positive_int
from shortuuid import ShortUUID

from kobo.apps.openrosa.apps.logger.models.attachment import Attachment
from kobo.apps.openrosa.apps.logger.xform_instance_parser import (
    add_uuid_prefix,
    remove_uuid_prefix,
)
from kobo.apps.openrosa.libs.utils.common_tags import (
    DATE_MODIFIED,
    META_INSTANCE_ID,
    META_ROOT_UUID,
    SUBMISSION_TIME,
)
from kobo.apps.openrosa.libs.utils.logger_tools import http_open_rosa_error_handler
from kobo.apps.subsequences.models import SubmissionSupplement
from kpi.constants import (
    PERM_CHANGE_SUBMISSIONS,
    PERM_PARTIAL_SUBMISSIONS,
    PERM_VIEW_SUBMISSIONS,
    SUBMISSION_FORMAT_TYPE_JSON,
    SUBMISSION_FORMAT_TYPE_XML,
)
from kpi.deployment_backends.kc_access.storage import default_kobocat_storage
from kpi.exceptions import BulkUpdateSubmissionsClientException
from kpi.models.asset_file import AssetFile
from kpi.models.paired_data import PairedData
from kpi.utils.django_orm_helper import (
    UpdateJSONFieldAttributes,
)
from kpi.utils.files import normalize_nfc
from kpi.utils.log import logging
from kpi.utils.submission import get_attachment_filenames_and_xpaths
from kpi.utils.urls import versioned_reverse
from kpi.utils.xml import (
    edit_submission_xml,
    fromstring_preserve_root_xmlns,
    get_or_create_element,
    xml_tostring,
)


class BaseDeploymentBackend(abc.ABC):
    """
    Defines the interface for a deployment backend.
    """

    PROTECTED_XML_FIELDS = [
        '__version__',
        'formhub',
        'meta',
    ]

    # XPaths are relative to the root node
    SUBMISSION_CURRENT_UUID_XPATH = 'meta/instanceID'
    SUBMISSION_DEPRECATED_UUID_XPATH = 'meta/deprecatedID'
    SUBMISSION_ROOT_UUID_XPATH = 'meta/rootUuid'
    FORM_UUID_XPATH = 'formhub/uuid'

    def __init__(self, asset):
        self.asset = asset
        # Python-only attribute used by `kpi.views.v2.data.DataViewSet.list()`
        self.current_submission_count = 0
        self.__stored_data_key = None

    @property
    def active(self):
        return self.get_data('active', False)

    @property
    @abc.abstractmethod
    def attachment_storage_bytes(self):
        pass

    @property
    def backend(self):
        return self.get_data('backend')

    @property
    def backend_response(self):
        return self.get_data('backend_response', {})

    def bulk_update_submissions(
        self, data: dict, user: settings.AUTH_USER_MODEL, **kwargs
    ) -> dict:
        """
        Allows for bulk updating (bulk editing) of submissions. A
        `deprecatedID` for each submission is given the previous value of
        `instanceID` and `instanceID` receives an updated uuid. For each key
        and value within `request_data`, either a new element is created on the
        submission's XML tree, or the existing value is replaced by the updated
        value.

        Args:
            data (dict): must contain a list of `submission_ids` and at
                least one other key:value field for updating the submissions
            user (User)

        Returns:
            dict: formatted dict to be passed to a Response object
        """
        submission_ids = self.validate_access_with_partial_perms(
            user=user,
            perm=PERM_CHANGE_SUBMISSIONS,
            submission_ids=data['submission_ids'],
            query=data['query'],
        )

        # If `submission_ids` is not empty, user has partial permissions.
        # Otherwise, they have full access.
        if submission_ids:
            # Reset query, because all the submission ids have been already
            # retrieve
            data['query'] = {}

            # Set `has_partial_perms` flag on `request.user` to grant them
            # permissions while calling `logger_tool.py::_has_edit_xform_permission()`
            if request := kwargs.get('request'):
                request.user.has_partial_perms = True
        else:
            submission_ids = data['submission_ids']

        submissions = self.get_submissions(
            user=user,
            format_type=SUBMISSION_FORMAT_TYPE_XML,
            submission_ids=submission_ids,
            query=data['query'],
        )

        if not self.current_submission_count:
            raise BulkUpdateSubmissionsClientException(
                detail=t('No submissions match the given `submission_ids`')
            )

        # Remove potentially destructive keys from the payload
        update_data = copy.deepcopy(data['data'])
        update_data = {
            k: v
            for k, v in update_data.items()
            if not (
                k in self.PROTECTED_XML_FIELDS
                or '/' in k
                and k.split('/')[0] in self.PROTECTED_XML_FIELDS
            )
        }

        backend_results = []
        for submission in submissions:
            xml_parsed = fromstring_preserve_root_xmlns(submission)

            _uuid, uuid_formatted = self.generate_new_instance_id()

            # Updating xml fields for submission. In order to update an existing
            # submission, the current `instanceID` must be moved to the value
            # for `deprecatedID`.
            instance_id = get_or_create_element(
                xml_parsed, self.SUBMISSION_CURRENT_UUID_XPATH
            )
            # If the submission has been edited before, it will already contain
            # a deprecatedID element - otherwise create a new element
            deprecated_id = get_or_create_element(
                xml_parsed, self.SUBMISSION_DEPRECATED_UUID_XPATH
            )

            # If the submission has been edited before, it will already contain
            # a rootUuid element - otherwise create a new element
            root_uuid = get_or_create_element(
                xml_parsed, self.SUBMISSION_ROOT_UUID_XPATH
            )

            if not root_uuid.text:
                root_uuid.text = instance_id.text

            deprecated_id.text = instance_id.text
            instance_id.text = uuid_formatted

            # If the form has been updated with new fields and earlier
            # submissions have been selected as part of the bulk update,
            # a new element has to be created before a value can be set.
            # However, with this new power, arbitrary fields can be added
            # to the XML tree through the API.
            try:
                for path, value in update_data.items():
                    edit_submission_xml(xml_parsed, path, value)
            except ValueError as e:
                backend_results.append({'uuid': _uuid, 'error': str(e), 'result': None})
                continue

            request = kwargs.get('request')
            with http_open_rosa_error_handler(
                lambda: self.store_submission(
                    user,
                    xml_tostring(xml_parsed),
                    _uuid,
                    request=request,
                ),
                request,
            ) as handler:
                backend_results.append(
                    {
                        'uuid': _uuid,
                        'error': handler.error,
                        'result': handler.func_return,
                    }
                )
        return self.prepare_bulk_update_response(backend_results)

    @abc.abstractmethod
    def calculated_submission_count(self, user: settings.AUTH_USER_MODEL, **kwargs):
        pass

    def connect(self, active=False):
        if self.asset.data_collector_group_id is not None:
            self.create_enketo_survey_links_for_data_collectors()

    def copy_submission_extras(self, origin_uuid: str, dest_uuid: str):
        """
        Copy the submission extras from an origin submission uuid
        to a destination uuid. Should be used along with duplicate_submission,
        after it succeeds at duplicating a submission
        """

        original_extras = self.asset.submission_extras.filter(
            submission_uuid=remove_uuid_prefix(origin_uuid)
        ).first()
        if original_extras is not None:
            duplicated_extras = copy.deepcopy(original_extras.content)
            SubmissionSupplement.objects.create(
                asset=self.asset,
                submission_uuid=remove_uuid_prefix(dest_uuid),
                content=duplicated_extras,
            )

    def create_enketo_survey_links_for_data_collectors(self):
        data_collector_tokens = list(
            self.asset.data_collector_group.data_collectors.values_list(
                'token', flat=True
            )
        )
        for token in data_collector_tokens:
            self.create_enketo_survey_links_for_single_data_collector(token)

    def delete(self):
        self.asset._deployment_data.clear()  # noqa

    @abc.abstractmethod
    def delete_attachments(
        self, user: settings.AUTH_USER_MODEL, attachment_uids: list
    ) -> list:
        pass

    @abc.abstractmethod
    def delete_submission(
        self, submission_id: int, user: settings.AUTH_USER_MODEL
    ) -> dict:
        pass

    @abc.abstractmethod
    def delete_submissions(
        self, data: dict, user: settings.AUTH_USER_MODEL, **kwargs
    ) -> dict:
        pass

    @abc.abstractmethod
    def duplicate_submission(
        self,
        submission_id: int,
        request: 'rest_framework.request.Request',
    ) -> dict:
        pass

    @property
    @abc.abstractmethod
    def enketo_id(self):
        pass

    @property
    @abc.abstractmethod
    def form_uuid(self):
        pass

    @staticmethod
    def generate_new_instance_id() -> (str, str):
        """
        Returns:
            - Generated uuid
            - Formatted uuid for OpenRosa xml
        """
        _uuid = str(uuid.uuid4())
        return _uuid, f'uuid:{_uuid}'

    @abc.abstractmethod
    def get_attachment(
        self,
        submission_id_or_uuid: Union[int, str],
        user: 'settings.AUTH_USER_MODEL',
        attachment_id: Optional[int] = None,
        xpath: Optional[str] = None,
    ) -> tuple:
        pass

    def get_attachment_objects_from_dict(self, submission: dict) -> list:
        pass

    @abc.abstractmethod
    def get_daily_counts(self, user: settings.AUTH_USER_MODEL, timeframe: tuple[date, date]) -> dict:
        pass

    def get_data(
        self, dotted_path: str = None, default=None
    ) -> Union[None, int, str, dict]:
        """
        Access `self.asset._deployment_data` and return corresponding value of
        `dotted_path` if it exists. Otherwise, it returns `default`.
        If `dotted_path` is not provided, it returns the whole
        dictionary.
        """
        if not dotted_path:
            # We do not want to return the mutable object whose could be altered
            # later. `self.asset._deployment_data` should never be accessed
            # directly
            deployment_data_copy = copy.deepcopy(self.asset._deployment_data)  # noqa
            deployment_data_copy.pop('_stored_data_key', None)
            return deployment_data_copy

        value = None
        nested_path = dotted_path.split('.')
        nested_dict = self.asset._deployment_data  # noqa
        for key in nested_path:
            try:
                value = nested_dict[key]
            except KeyError:
                return default

            nested_dict = value

        return value

    @abc.abstractmethod
    def get_data_download_links(self):
        pass

    @abc.abstractmethod
    def get_enketo_survey_links(self):
        pass

    def get_submission(
        self,
        submission_id: int,
        user: settings.AUTH_USER_MODEL,
        format_type: str = SUBMISSION_FORMAT_TYPE_JSON,
        **mongo_query_params: dict
    ) -> Union[dict, str, None]:
        """
        Retrieve the corresponding submission whose id equals `submission_id`
        and which `user` is allowed to access.

        The format `format_type` can be either:
        - 'json' (See `kpi.constants.SUBMISSION_FORMAT_TYPE_JSON`)
        - 'xml' (See `kpi.constants.SUBMISSION_FORMAT_TYPE_XML`)

        MongoDB filters can be passed through `mongo_query_params` to narrow
        down the result.

        If `user` has no access to that submission or no matches are found,
        `None` is returned.
        If `format_type` is 'json', a dictionary is returned.
        Otherwise, if `format_type` is 'xml', a string is returned.
        """

        submissions = list(
            self.get_submissions(
                user,
                format_type,
                [int(submission_id)],
                **mongo_query_params
            )
        )
        try:
            return submissions[0]
        except IndexError:
            pass
        return None

    @abc.abstractmethod
    def get_submissions(
        self,
        user: settings.AUTH_USER_MODEL,
        format_type: str = SUBMISSION_FORMAT_TYPE_JSON,
        submission_ids: list = [],
        for_output: bool = False,
        **mongo_query_params
    ) -> Union[Iterator[dict], Iterator[str]]:
        """
        Retrieve submissions that `user` is allowed to access.

        The format `format_type` can be either:
        - 'json' (See `kpi.constants.SUBMISSION_FORMAT_TYPE_JSON`)
        - 'xml' (See `kpi.constants.SUBMISSION_FORMAT_TYPE_XML`)

        Results can be filtered by submission ids. Moreover MongoDB filters can
        be passed through `mongo_query_params` to narrow down the results.

        If `user` has no access to these submissions or no matches are found, an
        empty iterator is returned.

        If `format_type` is 'json', an iterator of dictionaries is returned.
        Otherwise, if `format_type` is 'xml', an iterator of strings is returned.
        """
        pass

    @abc.abstractmethod
    def get_validation_status(self, submission_id: int, user: settings.AUTH_USER_MODEL) -> dict:
        """
        Return a formatted dict to be passed to a Response object
        """
        pass

    @property
    @abc.abstractmethod
    def is_encrypted(self) -> bool:
        pass

    @property
    def last_submission_time(self):
        return self._last_submission_time()

    @property
    def mongo_userform_id(self):
        return None

    @abc.abstractmethod
    def nlp_tracking_data(self, start_date: Optional[datetime.date] = None):
        pass

    @abc.abstractmethod
    def prepare_bulk_update_response(self, backend_results: list[dict]) -> dict:
        pass

    @abc.abstractmethod
    def redeploy(self, active: bool = None):
        pass

    @abc.abstractmethod
    def remove_enketo_links_for_single_data_collector(self, token):
        pass

    @abc.abstractmethod
    def rename_enketo_id_key(
        self,
        previous_owner_username: str,
        project_identifier: str = None,
        redis_client: Redis | Pipeline | None = None,
    ):
        pass

    def save_to_db(self, updates: dict, update_date_modified=True):
        """
        Persist values from deployment data into the DB.
        `updates` is a dictionary of properties to update.
        E.g: `{"active": True, "status": "not-synced"}`
        """
        # Avoid circular imports
        # use `self.asset.__class__` instead of `from kpi.models import Asset`
        now = timezone.now()

        self.store_data(updates)
        self.asset.set_deployment_status()

        # never save `_stored_data_key` attribute
        updates.pop('_stored_data_key', None)
        fields_to_update = {
            '_deployment_data': UpdateJSONFieldAttributes('_deployment_data', updates),
            '_deployment_status': self.asset.deployment_status,
        }
        if update_date_modified:
            fields_to_update['date_modified'] = now

        self.asset.__class__.objects.filter(id=self.asset.pk).update(**fields_to_update)
        if update_date_modified:
            self.asset.date_modified = now

    @abc.abstractmethod
    def set_active(self, active: bool):
        pass

    @abc.abstractmethod
    def set_asset_uid(self, **kwargs) -> bool:
        pass

    @abc.abstractmethod
    def create_enketo_survey_links_for_single_data_collector(self, token):
        pass

    @abc.abstractmethod
    def set_enketo_open_rosa_server(
        self,
        require_auth: bool,
        enketo_id: str = None,
        redis_client: Redis | Pipeline | None = None,
    ):
        pass

    @abc.abstractmethod
    def set_validation_status(
        self,
        submission_id: int,
        user: settings.AUTH_USER_MODEL,
        data: dict,
        method: str,
    ) -> dict:
        pass

    @abc.abstractmethod
    def set_validation_statuses(self, user: settings.AUTH_USER_MODEL, data: dict) -> dict:
        pass

    @property
    def status(self):
        return self.get_data('status')

    def store_data(self, values: dict):
        """ Saves in memory only; writes nothing to the database """
        values = copy.deepcopy(values)
        self.__stored_data_key = ShortUUID().random(24)
        values['_stored_data_key'] = self.__stored_data_key
        self.asset._deployment_data.update(values)  # noqa

    @property
    def stored_data_key(self):
        return self.__stored_data_key

    @abc.abstractmethod
    def store_submission(
        self, user, xml_submission, submission_uuid, attachments=None, **kwargs
    ):
        pass

    @property
    @abc.abstractmethod
    def submission_count(self):
        pass

    @property
    @abc.abstractmethod
    def submission_count_since_date(
        self, start_date: Optional[datetime.date] = None
    ):
        pass

    @property
    @abc.abstractmethod
    def submission_model(self):
        pass

    @abc.abstractmethod
    @contextmanager
    def suspend_submissions(self):
        pass

    @abc.abstractmethod
    def sync_media_files(self, file_type: str = AssetFile.FORM_MEDIA):
        pass

    @abc.abstractmethod
    def transfer_counters_ownership(self, new_owner: 'kobo_auth.User'):
        pass

    @abc.abstractmethod
    def transfer_enketo_links(
        self, previous_owner_username: str, project_identifier: str
    ):
        pass

    @abc.abstractmethod
    def transfer_submissions_ownership(
        self, previous_owner_username: str
    ) -> bool:
        pass

    def validate_submission_list_params(
        self,
        user: settings.AUTH_USER_MODEL,
        format_type: str = SUBMISSION_FORMAT_TYPE_JSON,
        validate_count: bool = False,
        partial_perm=PERM_VIEW_SUBMISSIONS,
        **mongo_query_params
    ) -> dict:
        """
        Validates parameters (`mongo_query_params`) to be passed to MongoDB.
        parameters can be:
            - start
            - limit
            - sort
            - fields
            - query
            - submission_ids
        If `validate_count` is True,`start`, `limit`, `fields` and `sort` are
        ignored.
        If `user` has partial permissions, conditions are
        applied to the query to narrow down results to what they are allowed
        to see. Partial permissions are validated with 'view_submissions' by
        default. To check with another permission, pass a different permission
        to `partial_perm`.
        """

        if 'count' in mongo_query_params:
            raise serializers.ValidationError(
                {
                    'count': t(
                        'This param is not implemented. Use `count` property '
                        'of the response instead.'
                    )
                }
            )

        if validate_count is False and format_type == SUBMISSION_FORMAT_TYPE_XML:
            if 'sort' in mongo_query_params:
                # FIXME. Use Mongo to sort data and ask PostgreSQL to follow the order
                # See. https://stackoverflow.com/a/867578
                raise serializers.ValidationError({
                    'sort': t('This param is not supported in `XML` format')
                })

            if 'fields' in mongo_query_params:
                raise serializers.ValidationError({
                    'fields': t('This is not supported in `XML` format')
                })

        start = mongo_query_params.get('start', 0)
        limit = mongo_query_params.get('limit')
        sort = mongo_query_params.get('sort', {})
        fields = mongo_query_params.get('fields', [])
        query = mongo_query_params.get('query', {})
        submission_ids = mongo_query_params.get('submission_ids', [])
        skip_count = mongo_query_params.get('skip_count', False)

        # I've copied these `ValidationError` messages verbatim from DRF where
        # possible.TODO: Should this validation be in (or called directly by)
        # the view code? Does DRF have a validator for GET params?

        if isinstance(query, str):
            try:
                query = json.loads(query, object_hook=json_util.object_hook)
            except ValueError:
                raise serializers.ValidationError(
                    {'query': t('Value must be valid JSON.')}
                )

        if not isinstance(submission_ids, list):
            raise serializers.ValidationError(
                {'submission_ids': t('Value must be a list.')}
            )

        # This error should not be returned as `ValidationError` to user.
        # We want to return a 500.
        try:
            permission_filters = self.asset.get_filters_for_partial_perm(
                user.pk, perm=partial_perm
            )
        except ValueError:
            raise ValueError('Invalid `user_id` param')

        if validate_count:
            return {
                'query': query,
                'submission_ids': submission_ids,
                'permission_filters': permission_filters
            }

        if isinstance(sort, str):
            try:
                sort = json.loads(sort, object_hook=json_util.object_hook)
            except ValueError:
                raise serializers.ValidationError(
                    {'sort': t('Value must be valid JSON.')}
                )

        try:
            start = positive_int(start)
        except ValueError:
            raise serializers.ValidationError(
                {'start': t('A positive integer is required.')}
            )
        try:
            if limit is not None:
                limit = positive_int(limit, strict=True)
        except ValueError:
            raise serializers.ValidationError(
                {'limit': t('A positive integer is required.')}
            )

        if isinstance(fields, str):
            try:
                fields = json.loads(fields, object_hook=json_util.object_hook)
            except ValueError:
                raise serializers.ValidationError(
                    {'fields': t('Value must be valid JSON.')}
                )

        params = {
            'query': query,
            'start': start,
            'fields': fields,
            'sort': sort,
            'submission_ids': submission_ids,
            'permission_filters': permission_filters,
            'skip_count': skip_count,
        }

        if limit:
            params['limit'] = limit

        return params

    def validate_access_with_partial_perms(
        self,
        user: settings.AUTH_USER_MODEL,
        perm: str,
        submission_ids: list = [],
        query: dict = {},
    ) -> Optional[list]:
        """
        Validate whether `user` is allowed to perform write actions on
        submissions with the permission `perm`.
        It raises a `PermissionDenied` error if they cannot.

        Return a list of valid submission ids to pass to back end

        No validations are made whether `user` is granted with other permissions
        than 'partial_submission' permission.
        """
        if PERM_PARTIAL_SUBMISSIONS not in self.asset.get_perms(user):
            return

        allowed_submission_ids = []

        if not submission_ids:
            # If no submission ids are provided, the back end must rebuild the
            # query to retrieve the related submissions. Unfortunately, the
            # current back end (KoBoCAT) does not support row level permissions.
            # Thus, we need to fetch all the submissions the user is allowed to
            # see in order to compare the requested subset of submissions to
            # all
            all_submissions = self.get_submissions(
                user=user,
                partial_perm=perm,
                fields=['_id'],
                skip_count=True,
            )
            allowed_submission_ids = [r['_id'] for r in all_submissions]

            # User should see at least one submission to be allowed to do
            # something
            if not allowed_submission_ids:
                raise PermissionDenied

            # If `query` is not provided, the action is performed on all
            # submissions. There is no need to go further.
            if not query:
                return allowed_submission_ids

        submissions = self.get_submissions(
            user=user,
            partial_perm=perm,
            fields=['_id'],
            submission_ids=submission_ids,
            query=query,
            skip_count=True,
        )

        requested_submission_ids = [
            r['_id'] for r in submissions
        ]

        if not requested_submission_ids:
            raise PermissionDenied

        submission_ids = [int(id_) for id_ in set(submission_ids)]
        if (
            (allowed_submission_ids
             and set(requested_submission_ids).issubset(allowed_submission_ids))
            or sorted(requested_submission_ids) == sorted(submission_ids)
        ):
            # Regardless of whether the request contained a query or a
            # list of IDs, always return IDs here because the results of a
            # query may contain submissions that the requesting user is not
            # allowed to access. For example,
            #   - In submissions 4, 5, and 6, the response to the "state"
            #       question was "California"
            #   - Bob is allowed to access only submissions made by Jerry
            #   - Jerry uploaded submissions 5, 6, and 7
            #   - Bob submits a query for all submissions where
            #       `{"state": "California"}`
            #   - Bob must only see submissions 5 and 6

            return requested_submission_ids

        raise PermissionDenied

    @property
    def version(self):
        raise NotImplementedError('Use `asset.deployment.version_id`')

    @property
    def version_id(self):
        return self.get_data('version')

    def _get_metadata_queryset(self, file_type: str) -> Union[QuerySet, list]:
        """
        Returns a list of objects, or a QuerySet to pass to Celery to
        synchronize with the backend.
        Can be used inside the implementation of `sync_media_files()`
        """
        if file_type == AssetFile.FORM_MEDIA:
            # Order by `date_deleted` to process deleted files first in case
            # two entries contain the same file but one is flagged as deleted
            return self.asset.asset_files.filter(
                file_type=AssetFile.FORM_MEDIA
            ).order_by('date_deleted')
        else:
            queryset = PairedData.objects(self.asset).values()
            return queryset

    def _get_question_xpath(self, attachment: dict, filenames_and_xpaths: dict) -> str:
        """
        Return the XPath of the question an attachment answers.

        `media_file_basename` holds the name the client sent, which is what the
        submission carries at the question, and it never picks up the suffix
        Django appends to avoid a collision on the storage. Reading the stored
        path instead is what sends a suffixed file through `_without_suffix()`,
        a guess that a name legitimately ending in `_xxxxxxx` defeats.
        """

        if media_file_basename := attachment.get('media_file_basename'):
            basename = normalize_nfc(media_file_basename)

            # The column holds the unsanitized name the client sent, which
            # `get_attachment_filenames_and_xpaths()` keys as is
            if (question_xpath := filenames_and_xpaths.get(basename)) is not None:
                return question_xpath

            # Unless the row was backfilled by `populate_media_file_basename`,
            # which copied the stored path's last segment, so already sanitized
            # and carrying the collision suffix where there was one. Rows
            # predating DEV-897 hold the raw name too, only truncated past 255
            try:
                valid_name = default_kobocat_storage.get_valid_name(basename)
            except SuspiciousFileOperation:
                logging.error(f'Could not get valid name from {basename}')
                return ''

            return filenames_and_xpaths.get(
                valid_name,
                filenames_and_xpaths.get(self._without_suffix(valid_name), ''),
            )

        # Fallback on old attachments whose don't have `media_file_basename` populated
        basename = normalize_nfc(os.path.basename(attachment['filename']))

        return filenames_and_xpaths.get(
            basename,
            filenames_and_xpaths.get(self._without_suffix(basename), ''),
        )

    def _inject_properties(
        self,
        submission: dict,
        all_attachment_xpaths: list[str],
        inject_date_modified: bool = True,
    ) -> dict:
        submission = self._rewrite_json_attachment_urls(
            submission, all_attachment_xpaths
        )
        submission = self._inject_root_uuid(submission)
        submission['_validation_status'] = (
            submission.get('_validation_status', None) or {}
        )
        submission_time = submission.get('_submission_time', None)
        if submission_time:
            try:
                # submission_time should always be stored as UTC, check the tz anyway
                as_date = datetime.datetime.fromisoformat(submission_time)
            except ValueError:
                pass
            else:
                if as_date.tzinfo is None:
                    as_date = as_date.replace(tzinfo=datetime.timezone.utc)
                submission[SUBMISSION_TIME] = as_date.astimezone(
                    datetime.timezone.utc
                ).isoformat()
        # Must come after `_submission_time` is normalized above, it is the
        # fallback value for `_date_modified`
        if inject_date_modified:
            submission = self._inject_date_modified(submission)
        submission.pop('_tags', None)
        submission.pop('_notes', None)
        return submission

    def _inject_date_modified(self, submission: dict) -> dict:

        if submission.get(DATE_MODIFIED):
            return submission

        # Documents written before `_date_modified` was introduced do not
        # carry the key; fall back to the creation time so consumers always
        # see a value
        if submission_time := submission.get(SUBMISSION_TIME):
            submission[DATE_MODIFIED] = submission_time

        return submission

    def _inject_root_uuid(self, submission: dict) -> dict:

        if submission.get(META_ROOT_UUID):
            return submission

        submission[META_ROOT_UUID] = submission.get(
            META_INSTANCE_ID, add_uuid_prefix(submission['_uuid'])
        )

        return submission

    def _rewrite_json_attachment_urls(
        self,
        submission: dict,
        all_attachment_xpaths: list[str],
    ) -> dict:
        if '_attachments' not in submission:
            return submission

        filenames_and_xpaths = get_attachment_filenames_and_xpaths(
            submission, all_attachment_xpaths
        )

        if is_uid_missing := any(
            'uid' not in attachment for attachment in submission['_attachments']
        ):
            attachment_ids = [
                attachment['id'] for attachment in submission['_attachments']
            ]
            attachments = Attachment.objects.filter(pk__in=attachment_ids).values(
                'pk', 'uid'
            )
            attachment_map = {a['pk']: a.get('uid', a['pk']) for a in attachments}
            # log a warning to make it appear in logs & sentry to monitor purposes
            logging.warning('Uids are missing for some attachments in the submission')

        for attachment in submission['_attachments']:
            # We should use 'attachment-list' with `?xpath=` but we do not
            # know what the XPath is here so we will use the uid to build the url.
            if is_uid_missing:
                # Add uid to attachment data
                attachment['uid'] = attachment_map.get(attachment['id'])

            kpi_url = versioned_reverse(
                'attachment-detail',
                args=(
                    self.asset.uid,
                    submission['_id'],
                    attachment['uid'],
                ),
            )
            key = f'download_url'
            attachment[key] = kpi_url
            if attachment['mimetype'].startswith('image/'):
                for suffix in settings.THUMB_CONF.keys():
                    kpi_url = versioned_reverse(
                        'attachment-thumb',
                        args=(
                            self.asset.uid,
                            submission['_id'],
                            attachment['uid'],
                            suffix,
                        ),
                    )
                    key = f'download_{suffix}_url'
                    attachment[key] = kpi_url
            else:
                for suffix in settings.THUMB_CONF.keys():
                    try:
                        key = f'download_{suffix}_url'
                        del attachment[key]
                    except KeyError:
                        continue

            filename = attachment['filename']

            # fall back until LRM 0027/0028 are not completed
            root_uuid = remove_uuid_prefix(
                submission.get(META_ROOT_UUID) or submission['_uuid']
            )
            attachment['filename'] = os.path.join(
                self.asset.owner.username,
                'attachments',
                # KoboCAT accepts submissions even when they lack `formhub/uuid`
                self.form_uuid or submission['formhub/uuid'],
                root_uuid,
                os.path.basename(filename)
            )

            # Retrieve XPath and add it to attachment dictionary
            attachment['question_xpath'] = self._get_question_xpath(
                attachment, filenames_and_xpaths
            )

            # Remove unwanted keys
            if 'instance' in attachment:
                del attachment['instance']
            if 'xform' in attachment:
                del attachment['xform']
            if 'id' in attachment:
                del attachment['id']

        return submission

    @staticmethod
    def _without_suffix(filename: str) -> str:
        """
        Django does not overwrite files on the storage backend; instead, it appends a
        suffix to the filename (e.g., `_MtYT6pg` etc.) to avoid collisions.

        This helper returns the original filename by removing any such suffix.

        :warning: A file with a suffixed name may legitimately exist, even if it wasn't
        created by Django's auto-renaming mechanism.
        """
        if '_' not in filename:
            return filename

        basename, ext = os.path.splitext(filename)
        *filename_parts, suffix = basename.split('_')

        # Django uses a 7-character random string as a suffix when avoiding filename
        # collisions.
        # See: https://github.com/django/django/blob/4.2/django/core/files/storage/base.py#L52-L58 # noqa
        if len(suffix) != 7:
            return filename

        return '_'.join(filename_parts) + ext

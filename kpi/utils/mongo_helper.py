from __future__ import annotations

import re
from typing import Any, Optional, TypeAlias, Union

from django.conf import settings
from pymongo.cursor import Cursor
from pymongo.errors import ExecutionTimeout

from kobo.celery import celery_app
from kpi.constants import (
    LIMITED_COUNT_MANY,
    LIMITED_COUNT_UNKNOWN,
    NESTED_MONGO_RESERVED_ATTRIBUTES,
)
from kpi.utils.strings import base64_encodestring

PermissionFilter = dict[str, Any]
# An exact number of submissions, or 'many' / 'unknown' (see `_get_limited_count`)
LimitedCount: TypeAlias = int | str


class MongoHelper:
    """
    Mongo's helper.

    Mix of KoBoCAT's onadata.apps.api.mongo_helper.MongoHelper
    and KoBoCAT's ParseInstance class to query mongo.
    """

    OR_OPERATOR = '$or'
    AND_OPERATOR = '$and'
    IN_OPERATOR = '$in'
    NIN_OPERATOR = '$nin'
    NOT_OPERATOR = '$not'

    KEY_WHITELIST = [
        OR_OPERATOR,
        AND_OPERATOR,
        IN_OPERATOR,
        NIN_OPERATOR,
        NOT_OPERATOR,
        '$exists',
        '$gt',
        '$gte',
        '$lt',
        '$lte',
        '$regex',
        '$options',
        '$all',
        '$elemMatch',
        '$ne',
        '$expr',
        '$ifNull',
    ]

    ENCODING_SUBSTITUTIONS = [
        (re.compile(r'^\$'), base64_encodestring('$').strip()),
        (re.compile(r'\.'), base64_encodestring('.').strip()),
    ]

    DECODING_SUBSTITUTIONS = [
        (re.compile(r'^' + base64_encodestring('$').strip()), '$'),
        (re.compile(base64_encodestring('.').strip()), '.'),
    ]

    # Match KoBoCAT's variables of ParsedInstance class
    USERFORM_ID = '_userform_id'
    SUBMISSION_UUID = '_uuid'
    SUBMISSION_ROOT_UUID = 'meta/rootUuid'
    SUBMISSION_TIME = '_submission_time'
    DATE_MODIFIED = '_date_modified'
    COLLECTION = 'instances'

    @classmethod
    def decode(cls, key):
        """
        Replace base64-encoded characters not allowed in Mongo keys with their
        original representations

        :param key: string
        :return: string
        """
        for pattern, repl in cls.DECODING_SUBSTITUTIONS:
            key = re.sub(pattern, repl, key)
        return key

    @classmethod
    def delete_one(cls, query: dict) -> int:
        return cls._raw_delete(query, many=False)

    @classmethod
    def delete_many(cls, query: dict) -> int:
        return cls._raw_delete(query, many=True)

    @classmethod
    def encode(cls, key: str) -> str:
        """
        Replace characters not allowed in Mongo keys with their base64-encoded
        representations
        """
        for pattern, repl in cls.ENCODING_SUBSTITUTIONS:
            key = re.sub(pattern, repl, key)
        return key

    @classmethod
    def get_count(
        cls,
        mongo_userform_id,
        query=None,
        submission_ids=None,
        permission_filters=None,
    ):
        _, total_count = cls._get_cursor_and_count(
            mongo_userform_id,
            fields={'_id': 1},
            query=query,
            submission_ids=submission_ids,
            permission_filters=permission_filters,
        )

        return total_count

    @classmethod
    def get_instance_ids(
        cls,
        mongo_userform_id: str,
        start: int = 0,
        limit: Optional[int] = None,
        sort: Optional[dict] = None,
        query: Optional[dict] = None,
        submission_ids: Optional[list] = None,
        permission_filters: Optional[
            Union[PermissionFilter, list[PermissionFilter]]
        ] = None,
        skip_count: bool = False,
    ) -> tuple[list[int], Optional[LimitedCount]]:
        """
        Return the ids of the submissions that `get_instances()` would return
        with the same arguments, and their count.

        Only `_id` is projected, so that the `_userform_id` and `_id` index
        answers the query without reading any document. `get_instances()`
        cannot: it always projects `_uuid` and `meta/rootUuid` too.

        The ids are read at once, so that no cursor stays open, and times out,
        while the caller works on them.
        """

        query = cls._get_query(
            mongo_userform_id, query, submission_ids, permission_filters
        )
        cursor = settings.MONGO_DB.instances.find(
            query, {'_id': 1}, max_time_ms=cls.get_max_time_ms()
        )
        cls._paginate(cursor, start, limit, sort)
        ids = [submission['_id'] for submission in cursor]
        count = None if skip_count else cls._get_limited_count(query)
        return ids, count

    @classmethod
    def get_instances(
        cls,
        mongo_userform_id,
        start=None,
        limit=None,
        sort: Optional[dict] = None,
        fields: Optional[dict] = None,
        query: Optional[dict] = None,
        submission_ids: Optional[list] = None,
        permission_filters: Optional[list] = None,
        skip_count=False,
    ):
        cursor, total_count = cls._get_cursor_and_count(
            mongo_userform_id,
            fields=fields,
            query=query,
            submission_ids=submission_ids,
            permission_filters=permission_filters,
            skip_count=skip_count,
        )
        cls._paginate(cursor, start, limit, sort)

        # set batch size
        cursor.batch_size = settings.DEFAULT_BATCH_SIZE

        return cursor, total_count

    @staticmethod
    def get_max_time_ms():
        """
        Return the appropriate query timeout in milliseconds
        """
        if celery_app.current_worker_task:
            max_time_secs = settings.DATABASE_CELERY_QUERY_TIMEOUT
        else:
            max_time_secs = settings.DATABASE_QUERY_TIMEOUT
        return max_time_secs

    @classmethod
    def is_attribute_invalid(cls, key: str) -> str:
        """
        Checks if an attribute can't be passed to Mongo as is.
        """
        return key not in cls.KEY_WHITELIST and (
            key.startswith('$') or key.count('.') > 0
        )

    @classmethod
    def replace_one(cls, document: dict) -> dict:
        """
        PyMongo's update_one and update_many methods do not support maxTimeMS queries.
        Use low-level command instead.

        Unfortunately, MockMongo (in the testing environment) does not support `command`
        yet.
        """

        if settings.TESTING:
            result = settings.MONGO_DB.instances.replace_one(
                {'_id': document['_id']}, document, upsert=True
            )
            return {
                'matched_count': result.matched_count,
                'modified_count': result.modified_count,
                'updated_existing': result.raw_result.get('updatedExisting', False)
            }

        command = {
            'update': cls.COLLECTION,
            'updates': [{
                'q': {'_id': document['_id']},
                'u': document,
                'upsert': True
            }],
            'maxTimeMS': cls.get_max_time_ms()
        }
        result = settings.MONGO_DB.command(command)

        return {
            'matched_count': result.get('n', 0),
            'modified_count': result.get('nModified', 0),
            'updated_existing': 'upserted' in result
        }

    @classmethod
    def to_readable_dict(cls, d: dict) -> dict:
        """
        Updates encoded attributes of a dict with human-readable attributes.
        For example:
        { "myLg==attribute": True } => { "my.attribute": True }
        """

        for key, value in list(d.items()):
            if isinstance(value, list):
                value = [
                    cls.to_readable_dict(e) if isinstance(e, dict) else e
                    for e in value
                ]
            elif isinstance(value, dict):
                value = cls.to_readable_dict(value)

            if cls._is_attribute_encoded(key):
                del d[key]
                d[cls.decode(key)] = value

        return d

    @classmethod
    def to_safe_dict(cls, d: dict, reading: bool = False) -> dict:
        """
        Updates invalid attributes of a dict by encoding disallowed characters
        and, when `reading=False`, expanding dotted keys into nested dicts for
        `NESTED_MONGO_RESERVED_ATTRIBUTES`

        Example:

            >>> d = {
                    '_validation_status.other.nested': 'lorem',
                    '_validation_status.uid': 'approved',
                    'my.string.with.dots': 'yes'
                }
            >>> MongoHelper.to_safe_dict(d)
                {
                    'myLg==stringLg==withLg==dots': 'yes',
                    '_validation_status': {
                        'other': {
                            'nested': 'lorem'
                        },
                        'uid': 'approved'
                    }
                }
            >>> MongoHelper.to_safe_dict(d, reading=True)
                {
                    'myLg==stringLg==withLg==dots': 'yes',
                    '_validation_status.other.nested': 'lorem',
                    '_validation_status.uid': 'approved'
                }
        """
        for key, value in list(d.items()):
            if isinstance(value, list):
                value = [
                    cls.to_safe_dict(e, reading=reading)
                    if isinstance(e, dict)
                    else e
                    for e in value
                ]
            elif isinstance(value, dict):
                value = cls.to_safe_dict(value, reading=reading)
            elif key == '_id':
                try:
                    d[key] = int(value)
                except ValueError:
                    # if it is not an int don't convert it
                    pass

            if cls._is_nested_reserved_attribute(key):
                # If we want to write into Mongo, we need to transform the dot
                # delimited string into a dict.
                # Otherwise, for reading, Mongo query engine reads dot delimited string
                # as a nested object.
                # Drawback, if a user uses a reserved property with dots, it will be
                # converted as well.
                if not reading and key.count('.') > 0:
                    tree = {}
                    t = tree
                    parts = key.split('.')
                    last_index = len(parts) - 1
                    for index, part in enumerate(parts):
                        v = value if index == last_index else {}
                        t = t.setdefault(part, v)
                    del d[key]
                    first_part = parts[0]
                    if first_part not in d:
                        d[first_part] = {}

                    # We update the main dict with new dict.
                    # We use dict_for_mongo again on the dict to ensure, no invalid characters are children
                    # elements
                    d[first_part].update(cls.to_safe_dict(tree[first_part]))

            elif cls.is_attribute_invalid(key):
                del d[key]
                d[cls.encode(key)] = value

        return d

    @classmethod
    def update_one(cls, query: dict, update: dict) -> dict[str, int]:
        return cls._raw_update(query, update, many=False)

    @classmethod
    def update_many(cls, query: dict, update: dict | list) -> dict[str, int]:
        return cls._raw_update(query, update, many=True)

    @classmethod
    def get_permission_filters_query(
        cls,
        query: dict,
        permission_filters: Optional[
            Union[PermissionFilter, list[PermissionFilter]]
        ],
    ) -> dict[str, list[dict]]:
        if permission_filters is None or len(permission_filters) == 0:
            return query
        if (
            isinstance(permission_filters, list)
            and len(permission_filters) == 1
        ):
            permission_filters_query = permission_filters[0]
        else:
            permission_filters_query = cls._convert_permissions(
                permission_filters
            )

        return {cls.AND_OPERATOR: [query, permission_filters_query]}

    @classmethod
    def _convert_permissions(
        cls, input_data: Union[PermissionFilter, list[PermissionFilter]]
    ) -> PermissionFilter:
        """
        Convert permissions to mongo readable perms

        - list implies OR
        - dict implies AND

        Additional MongoHelper.KEY_WHITELIST data is accepted.

        While this function is recursive, it is not tested nor intended to support
        infinite nesting. Values inside of a dict are passed as is.
        This will not work {"a": {"ba": "ca", "bb": "cb"}, {"c": "ca"}} inner dict
        will not receive AND
        """
        if isinstance(input_data, list):
            return {
                cls.OR_OPERATOR: [
                    cls._convert_permissions(item) for item in input_data
                ]
            }
        elif isinstance(input_data, dict) and len(input_data) > 1:
            return {cls.AND_OPERATOR: [{k: v} for k, v in input_data.items()]}
        else:
            return input_data

    @classmethod
    def _get_cursor_and_count(
        cls,
        mongo_userform_id: str,
        fields: Optional[list, dict] = None,
        query: Optional[dict] = None,
        submission_ids: Optional[list] = None,
        permission_filters: Optional[
            Union[PermissionFilter, list[PermissionFilter]]
        ] = None,
        skip_count: bool = False,
    ) -> tuple[Cursor, Optional[LimitedCount]]:
        query = cls._get_query(
            mongo_userform_id, query, submission_ids, permission_filters
        )

        if fields is not None and len(fields) > 0:
            # `cls.SUBMISSION_UUID` is mandatory.
            # It is needed to build the attachment link on fly on API response
            if cls.SUBMISSION_UUID not in fields:
                if isinstance(fields, list):
                    fields.append(cls.SUBMISSION_UUID)
                else:
                    fields[cls.SUBMISSION_UUID] = 1

            # `cls.SUBMISSION_ROOT_UUID` must be included in the query.
            # If missing, it is injected on the fly using `_uuid`, which can lead to
            # incorrect values for edited submissions (the root UUID never changes).
            if cls.SUBMISSION_ROOT_UUID not in fields:
                if isinstance(fields, list):
                    fields.append(cls.SUBMISSION_ROOT_UUID)
                else:
                    fields[cls.SUBMISSION_ROOT_UUID] = 1

            # `cls.SUBMISSION_TIME` must come along with `cls.DATE_MODIFIED`.
            # Submissions written before `_date_modified` was introduced do not
            # have it in Mongo, it is injected on the fly using `_submission_time`
            if cls.DATE_MODIFIED in fields and cls.SUBMISSION_TIME not in fields:
                if isinstance(fields, list):
                    fields.append(cls.SUBMISSION_TIME)
                else:
                    fields[cls.SUBMISSION_TIME] = 1

            # Retrieve only specified fields from Mongo. Remove
            # `cls.USERFORM_ID` from those fields in case users try to add it.
            if cls.USERFORM_ID in fields:
                if isinstance(fields, list):
                    fields.remove(cls.USERFORM_ID)
                else:
                    del fields[cls.USERFORM_ID]

            fields_to_select = dict(
                [(cls.encode(field), 1) for field in fields]
            )
        else:
            # Retrieve all fields except `cls.USERFORM_ID`
            fields_to_select = {cls.USERFORM_ID: 0}

        cursor = settings.MONGO_DB.instances.find(
            query, fields_to_select, max_time_ms=cls.get_max_time_ms()
        )
        count = None
        if not skip_count:
            count = cls._get_limited_count(query)
        return cursor, count

    @classmethod
    def _get_limited_count(cls, query: dict) -> LimitedCount:
        """
        Count the submissions matching `query` the same way as
        `LimitedCountPagination`: an exact number up to
        `settings.API_LIMITED_COUNT_MAX`, 'many' past it and 'unknown' when
        the count times out
        """
        max_rows = settings.API_LIMITED_COUNT_MAX
        try:
            # `limit` adds a `$limit` stage after `$match`, so the count stops
            # after `max_rows + 1` documents
            count = settings.MONGO_DB.instances.count_documents(
                query,
                limit=max_rows + 1,
                maxTimeMS=settings.API_LIMITED_COUNT_TIMEOUT or cls.get_max_time_ms(),
            )
        except ExecutionTimeout:
            return LIMITED_COUNT_UNKNOWN

        return LIMITED_COUNT_MANY if count > max_rows else count

    @classmethod
    def _get_query(
        cls,
        mongo_userform_id: str,
        query: Optional[dict],
        submission_ids: Optional[list],
        permission_filters: Optional[Union[PermissionFilter, list[PermissionFilter]]],
    ) -> dict:
        """
        Build the query for the submissions of `mongo_userform_id` that match
        `query` and `submission_ids`, narrowed down by `permission_filters`.
        """

        if query is None:
            query = {}

        if submission_ids is not None and len(submission_ids) > 0:
            query.update({'_id': {cls.IN_OPERATOR: submission_ids}})

        query.update({cls.USERFORM_ID: mongo_userform_id})

        # Narrow down query
        if permission_filters is not None:
            query = cls.get_permission_filters_query(query, permission_filters)

        return cls.to_safe_dict(query, reading=True)

    @classmethod
    def _is_attribute_encoded(cls, key: str) -> bool:
        """
        Checks if an attribute has been encoded when saved in Mongo.
        """
        return key not in cls.KEY_WHITELIST and (
            key.startswith('JA==') or key.count('Lg==') > 0
        )

    @staticmethod
    def _is_nested_reserved_attribute(key: str) -> bool:
        """
        Checks if key starts with one of variables values declared in
        NESTED_MONGO_RESERVED_ATTRIBUTES
        """
        for reserved_attribute in NESTED_MONGO_RESERVED_ATTRIBUTES:
            if key.startswith('{}.'.format(reserved_attribute)):
                return True
        return False

    @classmethod
    def _normalize_update(cls, update: dict | list) -> dict | list:
        """
        Normalize a MongoDB update to ensure it uses update operators like $set.

        If the update dict already uses an operator (e.g., $set, $unset), it is
        returned as-is.
        If not, it wraps the update inside a $set operator.
        """
        if isinstance(update, list):
            return [cls._normalize_update(item) for item in update]

        first_key = next(iter(update), None)

        # Check if the first key is an operator (starts with "$")
        if first_key is not None and first_key.startswith('$'):
            # Update already uses an operator, return as-is
            return update

        # Otherwise, wrap inside $set
        return {'$set': update}

    @classmethod
    def _paginate(
        cls,
        cursor: Cursor,
        start: Optional[int],
        limit: Optional[int],
        sort: Optional[dict],
    ):
        """
        Apply `start`, `limit` and `sort` to `cursor`.
        """

        cursor.skip(start)
        if limit is not None:
            cursor.limit(limit)

        if sort is not None:
            sorts = cls.to_safe_dict(sort, reading=True)
            sort_params = [(key, int(val)) for key, val in sorts.items()]
            cursor.sort(sort_params)

    @classmethod
    def _raw_delete(cls, query: dict, many: bool = True) -> int:
        """
        PyMongo's delete_one and delete_many methods do not support maxTimeMS queries.
        Use low-level command instead.

        Unfortunately, MockMongo (in the testing environment) does not support `command`
        yet.
        """
        if settings.TESTING:
            if many:
                result = settings.MONGO_DB.instances.delete_many(query)
            else:
                result = settings.MONGO_DB.instances.delete_one(query)

            return result.deleted_count

        command = {
            'delete': cls.COLLECTION,
            'deletes': [
                {
                    'q': query,
                    'limit': 0 if many else 1,
                }
            ],
            'maxTimeMS': cls.get_max_time_ms(),
        }

        result = settings.MONGO_DB.command(command)
        return result.get('n', 0)

    @classmethod
    def _raw_update(
        cls, query: dict, update: dict | list, many: bool = True
    ) -> dict[str, int]:
        """
        PyMongo's update_one and update_many methods do not support maxTimeMS queries.
        Use low-level command instead.

        Unfortunately, MockMongo (in the testing environment) does not support `command`
        yet.
        """
        if settings.TESTING:
            if isinstance(update, list):
                update = [{'$set': item} for item in update]
            else:
                update = {'$set': update}
            if many:
                result = settings.MONGO_DB.instances.update_many(query, update)
            else:
                result = settings.MONGO_DB.instances.update_one(query, update)

            return {
                'matched_count': result.matched_count,
                'modified_count': result.modified_count,
            }

        safe_update = cls._normalize_update(update)

        command = {
            'update': cls.COLLECTION,
            'updates': [
                {
                    'q': query,
                    'u': safe_update,
                    'multi': many,
                }
            ],
            'maxTimeMS': cls.get_max_time_ms(),
        }
        result = settings.MONGO_DB.command(command)

        return {
            'matched_count': result.get('n', 0),
            'modified_count': result.get('nModified', 0),
        }

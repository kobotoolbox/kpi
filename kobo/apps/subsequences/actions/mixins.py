from copy import deepcopy

from dateutil import parser
from django.utils.translation import gettext as t

from kobo.apps.openrosa.apps.logger.xform_instance_parser import remove_uuid_prefix
from ..constants import (
    DELETED_FIELD,
    DEPENDENCY_SOURCE_SUBMISSION,
    IMAGE_SOURCE_TYPE,
    SORT_BY_DATE_FIELD,
    SUBMISSION_UUID_FIELD,
    TEXT_SOURCE_TYPE,
)
from ..exceptions import (
    InvalidSourceLanguage,
    SourceLanguageNotFound,
    TranscriptionNotFound,
)
from ..type_aliases import SimplifiedOutputCandidatesByColumnKey


def is_deleted_version_data(version_data: dict) -> bool:
    """
    Report whether a version's `_data` represents a deletion.

    A version is a deletion when it has a null value and no status (manual
    actions), or an explicit 'deleted' status (automatic actions).
    In-progress/failed automatic versions carry a status and are therefore
    not deletions.
    """
    return (
        'status' not in version_data and version_data.get('value') is None
    ) or version_data.get('status') == 'deleted'


class RequiresAdditionalSource:

    def attach_action_dependency(self, action_data: dict, submission: dict):
        """
        Attach the source this action depends on.

        For a `text` or `image` source question, attach a synthetic dependency pointing
        at the submission itself; the source text is read straight from the
        submission later. Otherwise, attach the latest *accepted* transcript.

        Transcript selection logic:
          - Scan `self._action_dependencies` for prior transcription actions.
          - Consider only versions that have a non-empty `DATE_ACCEPTED_FIELD`.
          - Pick the version with the most recent acceptance timestamp.
          - Prefer a specific `locale` if present; otherwise fall back to `language`.

        Side effects:
          - Mutates and returns `action_data` by setting `action_data[DEPENDENCY_FIELD]`
            to a dependency payload.

        Deletion guard:
          - If the caller explicitly wants to delete the result, i.e.
            `action_data['value']` equals `None`, no dependency is attached.

        Raises:
          - TranscriptionNotFound: if a transcript source has no accepted transcript.
        """
        latest_version = latest_accepted_dt = latest_version_action_id = None
        latest_deletion_dt = None

        if 'value' in action_data and action_data['value'] is None:
            return action_data

        if (source_question_type := self.get_source_question_type()) in [
            TEXT_SOURCE_TYPE,
            IMAGE_SOURCE_TYPE,
        ]:
            # Direct-text source: point the dependency at the submission. The
            # `_question_type` key is in-flight only; the sanitizer in
            # `revise_data` strips it before persistence.
            action_data[self.DEPENDENCY_FIELD] = {
                self.UUID_FIELD: remove_uuid_prefix(submission[SUBMISSION_UUID_FIELD]),
                self.ACTION_ID_FIELD: DEPENDENCY_SOURCE_SUBMISSION,
                '_question_type': source_question_type,
            }
            return action_data

        for action_id, action_supplemental_data in self._action_dependencies[
            'question_supplemental_data'
        ].items():
            # avoid circular imports
            from . import ManualQualAction

            if action_id == ManualQualAction.ID:
                continue
            versions = action_supplemental_data.get(self.VERSION_FIELD) or []
            if not versions:
                continue

            for version in versions:
                version_data = version.get(self.VERSION_DATA_FIELD, {})

                if is_deleted_version_data(version_data):
                    # Track the most recent deletion timestamp across all versions
                    created_raw = version.get(self.DATE_CREATED_FIELD)
                    created_dt = parser.parse(created_raw)
                    if latest_deletion_dt is None or created_dt > latest_deletion_dt:
                        latest_deletion_dt = created_dt
                else:
                    # Skip versions that are not accepted
                    accepted_raw = version.get(self.DATE_ACCEPTED_FIELD)
                    if not accepted_raw:
                        continue

                    accepted_dt = parser.parse(accepted_raw)
                    if latest_accepted_dt is None or accepted_dt > latest_accepted_dt:
                        latest_accepted_dt = accepted_dt
                        latest_version = version
                        latest_version_action_id = action_id

        if latest_version is None or (
            latest_deletion_dt and latest_deletion_dt > latest_accepted_dt
        ):
            raise TranscriptionNotFound

        latest_version_data = latest_version.get(self.VERSION_DATA_FIELD, {})

        # Prefer a specific locale when available; otherwise use the base language.
        language_or_locale = (
            latest_version_data.get('locale') or latest_version_data['language']
        )

        # Inject dependency property for translation service
        action_data[self.DEPENDENCY_FIELD] = {
            'value': latest_version_data['value'],
            'language': language_or_locale,
            self.UUID_FIELD: latest_version[self.UUID_FIELD],
            self.ACTION_ID_FIELD: latest_version_action_id,
        }

        return action_data


class TranscriptionActionMixin:
    """
    Provides common methods and properties used by all transcription-related actions.

    This mixin centralizes them so that both manual and automatic transcription classes
    can reuse the same structure consistently.
    """

    @property
    def col_type(self):
        return 'transcript'

    def transform_data_for_output(
        self, action_data: dict
    ) -> SimplifiedOutputCandidatesByColumnKey:
        versions = action_data.get('_versions', [])
        if not versions:
            return {}

        # Sort by _dateCreated (newest first) so we always evaluate the latest
        # version, whether it is accepted or still pending review
        versions_sorted = sorted(
            versions,
            key=lambda x: x.get(self.DATE_CREATED_FIELD, ''),
            reverse=True,
        )

        latest = versions_sorted[0]
        version_data = latest.get(self.VERSION_DATA_FIELD, {})

        if version_data.get('value') is None:
            if not is_deleted_version_data(version_data):
                # In-progress results have a None value and must be skipped.
                # Google "no speech detected" results use an empty string and
                # are returned normally
                return {}
            # A deletion must compete in the cross-action arbitration by date so
            # it can suppress an older accepted result from a sibling action
            # instead of resurrecting it. Dated by creation: deletions have no
            # `_dateAccepted` (older ones have one equal to `_dateCreated`)
            return {
                self.col_type: {
                    SORT_BY_DATE_FIELD: latest.get(self.DATE_CREATED_FIELD),
                    DELETED_FIELD: True,
                }
            }

        date_accepted = latest.get(self.DATE_ACCEPTED_FIELD)
        pending_review = not bool(date_accepted)
        sort_by_date = date_accepted or latest.get(self.DATE_CREATED_FIELD)

        entry = {
            'languageCode': version_data['language'],
            'regionCode': version_data.get('locale'),
            SORT_BY_DATE_FIELD: sort_by_date,
        }

        if pending_review:
            # `value` is intentionally blanked out here: the FE only needs
            # `pendingReview` to render its "Review" button, but formpack
            # exports read `value` unconditionally and must not crash or
            # leak an unreviewed result
            entry['pendingReview'] = True
            entry['value'] = ''
            # Accepting a transcript in bulk needs the action that made it
            entry['actionId'] = self.ID
        else:
            entry['value'] = version_data.get('value')

        return {self.col_type: entry}

    @property
    def result_schema(self):

        # Move localized_value_schema definitions to main schema
        if self.action_class_config.automatic:
            data_schema = self.external_data_schema
        else:
            data_schema = self.data_schema
        data_schema = deepcopy(data_schema)
        data_schema_defs = data_schema.pop('$defs')
        data_schema.pop('$schema')  # Also discard this prior to nesting

        schema = {
            '$schema': 'https://json-schema.org/draft/2020-12/schema',
            'type': 'object',
            'additionalProperties': False,
            'properties': {
                self.VERSION_FIELD: {
                    'type': 'array',
                    'minItems': 1,
                    'items': {'$ref': '#/$defs/version'},
                },
                self.DATE_CREATED_FIELD: {'$ref': '#/$defs/dateTime'},
                self.DATE_MODIFIED_FIELD: {'$ref': '#/$defs/dateTime'},
            },
            'required': [self.DATE_CREATED_FIELD, self.DATE_MODIFIED_FIELD],
            '$defs': {
                'dateTime': {'type': 'string', 'format': 'date-time'},
                'version': {
                    'type': 'object',
                    'additionalProperties': False,
                    'properties': {
                        self.VERSION_DATA_FIELD: {'$ref': '#/$defs/dataSchema'},
                        self.DATE_CREATED_FIELD: {'$ref': '#/$defs/dateTime'},
                        self.DATE_ACCEPTED_FIELD: {'$ref': '#/$defs/dateTime'},
                        self.UUID_FIELD: {'$ref': '#/$defs/uuid'},
                    },
                    'required': [self.DATE_CREATED_FIELD, self.UUID_FIELD],
                },
                'uuid': {'type': 'string', 'format': 'uuid'},
                'dataSchema': data_schema,
                **data_schema_defs,  # Copy defs at the root level
            },
        }

        return schema


class TranslationActionMixin(RequiresAdditionalSource):
    """
    Provides common methods and properties used by all translation-related actions.

    This mixin centralizes them so that both manual and automatic translation classes
    can reuse the same structure consistently.
    """

    def attach_action_dependency(self, action_data: dict, submission: dict):
        """
        Attach the source like `RequiresTranscriptionMixin` does. For a text
        source, also set the dependency's `language` from the request's
        `source_language`, where a transcript dependency carries its own
        locale or language.
        """

        action_data = super().attach_action_dependency(action_data, submission)
        dependency = action_data.get(self.DEPENDENCY_FIELD)
        source_language = action_data.get('source_language')
        if (
            dependency
            and dependency[self.ACTION_ID_FIELD] == DEPENDENCY_SOURCE_SUBMISSION
            and source_language
        ):
            # In-flight only, like the transcript language: the sanitizer in
            # `revise_data` strips it before persistence
            dependency['language'] = source_language
        return action_data

    @property
    def col_type(self):
        return 'translation'

    @property
    def data_schema(self) -> dict:
        return self._add_source_language_schema(super().data_schema)

    @property
    def external_data_schema(self) -> dict:
        return self._add_source_language_schema(super().external_data_schema)

    @property
    def result_schema(self):
        localized_value_schema = {
            'type': 'object',
            'additionalProperties': False,
            'properties': {
                self.VERSION_FIELD: {
                    'type': 'array',
                    'minItems': 1,
                    'items': {'$ref': '#/$defs/version'},
                },
                self.DATE_CREATED_FIELD: {'$ref': '#/$defs/dateTime'},
                self.DATE_MODIFIED_FIELD: {'$ref': '#/$defs/dateTime'},
            },
            'required': [self.DATE_CREATED_FIELD, self.DATE_MODIFIED_FIELD],
        }

        # Move localized_value_schema definitions to main schema
        if self.action_class_config.automatic:
            data_schema = self.external_data_schema
        else:
            data_schema = self.data_schema
        data_schema = deepcopy(data_schema)
        data_schema_defs = data_schema.pop('$defs')
        data_schema.pop('$schema')  # Also discard this prior to nesting

        schema = {
            '$schema': 'https://json-schema.org/draft/2020-12/schema',
            'type': 'object',
            'additionalProperties': False,
            'properties': {
                language: {'$ref': '#/$defs/dataActionKey'}
                for language in self.languages
            },
            '$defs': {
                'dataActionKey': localized_value_schema,
                'dateTime': {'type': 'string', 'format': 'date-time'},
                'version': {
                    'type': 'object',
                    'additionalProperties': False,
                    'properties': {
                        self.VERSION_DATA_FIELD: {'$ref': '#/$defs/dataSchema'},
                        self.DATE_CREATED_FIELD: {'$ref': '#/$defs/dateTime'},
                        self.DATE_ACCEPTED_FIELD: {'$ref': '#/$defs/dateTime'},
                        self.UUID_FIELD: {'$ref': '#/$defs/uuid'},
                        self.DEPENDENCY_FIELD: {
                            'type': 'object',
                            'additionalProperties': False,
                            'properties': {
                                self.UUID_FIELD: {'$ref': '#/$defs/uuid'},
                                self.ACTION_ID_FIELD: {'type': 'string'},
                            },
                            'required': [self.UUID_FIELD, self.ACTION_ID_FIELD],
                        },
                    },
                    'required': [
                        self.DATE_CREATED_FIELD,
                        self.UUID_FIELD,
                    ],
                    'allOf': [
                        # Add conditional rule: `_dependency` is required unless `value`
                        # is explicitly null.
                        {
                            'if': {
                                # If `value` exists and is null…
                                'properties': {
                                    self.VERSION_DATA_FIELD: {
                                        'type': 'object',
                                        'properties': {
                                            'value': {'type': 'null'},
                                        },
                                        'required': ['value'],
                                    }
                                },
                            },
                            # …then `_dependency` must be absent.
                            'then': {
                                # Quand value est null → _dependency doit être absent
                                'not': {'required': ['_dependency']}
                            },
                            # Otherwise (value is absent or not null), `_dependency` is
                            # required.
                            'else': {'required': ['_dependency']},
                        }
                    ],
                },
                'uuid': {'type': 'string', 'format': 'uuid'},
                'dataSchema': data_schema,
                **data_schema_defs,
            },
        }

        return schema

    def transform_data_for_output(
        self, action_data: dict
    ) -> SimplifiedOutputCandidatesByColumnKey:
        result = {}
        for language, language_data in action_data.items():
            versions = language_data.get('_versions', [])
            if not versions:
                continue

            versions_sorted = sorted(
                versions,
                key=lambda x: x.get(self.DATE_CREATED_FIELD, ''),
                reverse=True,
            )
            latest = versions_sorted[0]
            version_data = latest.get(self.VERSION_DATA_FIELD, {})

            if version_data.get('value') is None:
                if not is_deleted_version_data(version_data):
                    # Skip in-progress versions
                    continue
                # A deletion must compete in the cross-action arbitration by
                # date so it can suppress an older accepted result from a
                # sibling action instead of resurrecting it. Dated by creation:
                # deletions have no `_dateAccepted` (older ones have one equal
                # to `_dateCreated`)
                result[(self.col_type, language)] = {
                    SORT_BY_DATE_FIELD: latest.get(self.DATE_CREATED_FIELD),
                    DELETED_FIELD: True,
                }
                continue

            date_accepted = latest.get(self.DATE_ACCEPTED_FIELD)
            pending_review = not bool(date_accepted)
            sort_by_date = date_accepted or latest.get(self.DATE_CREATED_FIELD)

            key = (self.col_type, language)
            entry = {
                'languageCode': version_data['language'],
                SORT_BY_DATE_FIELD: sort_by_date,
            }

            if pending_review:
                # `value` is intentionally blanked out here: the FE only needs
                # `pendingReview` to render its "Review" button, but formpack
                # exports read `value` unconditionally and must not crash or
                # leak an unreviewed result
                entry['pendingReview'] = True
                entry['value'] = ''
            else:
                entry['value'] = version_data.get('value')

            result[key] = entry

        return result

    def validate_data(self, data: dict):
        """
        Check `source_language` against the source question.

        Nothing records the language a respondent typed in, so translating a
        text question requires `source_language`. Any other source is a
        transcript, which already provides its own language, so
        `source_language` is rejected for those questions.

        The schemas accept `source_language` for every source, so that stored
        translations stay valid if the question is renamed or changes type in
        a later deployment. Only new requests are checked against the question
        type.

        `source_language` must also differ from the target `language`: a
        response is already in its own language, so there is nothing to
        translate, and Google rejects such a request.

        Raises:
          - SourceLanguageNotFound: if a text source has no `source_language`,
            unless the request only accepts or deletes an existing result.
          - InvalidSourceLanguage: if `source_language` is sent for a non-text
            source, or is the same as the target `language`.
        """

        super().validate_data(data)
        if self.get_source_question_type() != TEXT_SOURCE_TYPE:
            if 'source_language' in data:
                raise InvalidSourceLanguage(
                    t('`source_language` is only accepted for text questions')
                )
            return

        # Accepting or deleting a result does not translate anything
        is_accept_or_delete = 'accepted' in data or (
            'value' in data and data['value'] is None
        )
        source_language = data.get('source_language')
        if not source_language and not is_accept_or_delete:
            raise SourceLanguageNotFound

        if source_language == data['language']:
            raise InvalidSourceLanguage(
                t('`source_language` must differ from `language`')
            )

    def _add_source_language_schema(self, schema: dict) -> dict:
        """
        Add `source_language` (e.g. "es"), the language a text response is
        written in.

        A text response is translated straight from the submission, which does
        not record the language it was written in. `validate_data()` rejects
        it in requests for any other source.
        """

        schema['properties']['source_language'] = {'type': 'string', 'minLength': 1}
        return schema

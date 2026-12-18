import hashlib
import json
from functools import lru_cache

from django.conf import settings
from django.db import models, transaction
from django.db.models import Case, Count, F, Q, Value, When
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.lookups import Exact
from django.utils import timezone

from kobo.apps.openrosa.apps.logger.xform_instance_parser import remove_uuid_prefix
from kpi.fields import KpiUidField, LazyDefaultJSONBField
from kpi.models.abstract_models import AbstractTimeStampedModel
from kpi.utils.django_orm_helper import (
    JSONBSet,
    RemoveJSONFieldAttribute,
    UpdateJSONFieldAttributes,
)
from kpi.utils.log import logging
from .actions import ACTION_IDS_TO_CLASSES, AUTOMATIC_TRANSCRIPTION_ACTION_IDS
from .constants import (
    DELETED_FIELD,
    QUESTION_TYPE_TAGS,
    SCHEMA_VERSIONS,
    SORT_BY_DATE_FIELD,
    SUBMISSION_UUID_FIELD,
    UNIQUE_TRANSCRIPTION_CHUNK_PER_VERSION,
    Action,
    TranscriptionChunkStatus,
)
from .exceptions import InvalidAction, InvalidXPath, PolledRunNotInProgressError
from .schemas import validate_submission_supplement
from .utils.chunked_transcription import (
    ChunkedTranscriptionEngine,
    ChunkedTranscriptionRun,
)
from .utils.time import utc_datetime_to_js_str


class SubmissionSupplement(AbstractTimeStampedModel):
    submission_uuid = models.CharField(max_length=249)
    content = models.JSONField(default=dict)
    asset = models.ForeignKey(
        'kpi.Asset',
        related_name='submission_extras',
        on_delete=models.CASCADE,
    )

    class Meta:
        # ideally `submission_uuid` is universally unique, but its uniqueness
        # per-asset is most important
        unique_together = (('asset', 'submission_uuid'),)

    def __repr__(self):
        return f'Supplement for submission {self.submission_uuid}'

    @staticmethod
    def revise_data(
        asset: 'kpi.Asset',
        submission: dict,
        incoming_data: dict,
        *,
        poll_version_uuid: str | None = None,
    ) -> dict:
        """
        Apply `incoming_data` to the submission's supplement and return it

        `poll_version_uuid` is set by a poll checking on the run whose
        `in_progress` version has this `_uuid`. When the action's latest
        version is anything else, nothing is saved and
        `PolledRunNotInProgressError` is raised, telling whether that run has
        ended or was replaced (e.g. by a later one, which has its own poll)
        """

        from .utils.versioning import migrate_submission_supplementals

        if not asset.advanced_features_set.exists():
            raise InvalidAction

        schema_version = incoming_data.get('_version')

        if schema_version not in SCHEMA_VERSIONS:
            # TODO: raise error. Unknown version
            raise NotImplementedError

        if schema_version != SCHEMA_VERSIONS[0]:
            migrated_data = migrate_submission_supplementals(incoming_data)
            if migrated_data is None:
                raise InvalidAction
            incoming_data = migrated_data

        submission_uuid = remove_uuid_prefix(
            submission[SUBMISSION_UUID_FIELD]
        )  # constant?
        supplemental_data = SubmissionSupplement.objects.get_or_create(
            asset=asset, submission_uuid=submission_uuid
        )[
            0
        ].content  # lock it?

        pending_qual_tag_syncs = []
        has_new_data = False
        for question_xpath, data_for_this_question in incoming_data.items():
            if question_xpath == '_version':
                # FIXME: what's a better way? skip all leading underscore keys?
                # pop off the known special keys first?
                continue
            feature_configs_for_this_question = asset.advanced_features_set.filter(
                question_xpath=question_xpath
            )
            if not feature_configs_for_this_question.exists():
                raise InvalidXPath
            all_params = {
                feature.action: feature.params
                for feature in feature_configs_for_this_question
            }

            for action_id, action_data in data_for_this_question.items():
                if not ACTION_IDS_TO_CLASSES.get(action_id):
                    raise InvalidAction
                try:
                    feature = feature_configs_for_this_question.get(action=action_id)
                except QuestionAdvancedFeature.DoesNotExist as e:
                    raise InvalidAction from e

                question_supplemental_data = supplemental_data.setdefault(
                    question_xpath, {}
                )
                action_supplemental_data = question_supplemental_data.setdefault(
                    action_id, {}
                )

                prefetched_dependencies = {
                    'params': all_params,
                    'question_supplemental_data': question_supplemental_data,
                }
                action = feature.to_action(prefetched_dependencies)

                if poll_version_uuid:
                    _, current_data = SubmissionSupplement._locate_action(
                        action, question_xpath, action_data, action_supplemental_data
                    )
                    if not SubmissionSupplement._get_running_version(
                        action, current_data, poll_version_uuid
                    ):
                        # Going on would check on a run this poll does not own
                        # or, once its run has ended, take it for a new launch
                        # and transcribe (and charge) the audio again
                        raise PolledRunNotInProgressError(
                            run_ended=SubmissionSupplement._has_run_ended(
                                action, current_data, poll_version_uuid
                            )
                        )

                action.check_limits(asset.owner, action_data)

                # Create the `in_progress` version before calling the service,
                # so its `_dateCreated` is the real start of the action
                in_progress_created_upfront = False
                if upfront_data := action.build_in_progress_supplemental_data(
                    submission, action_supplemental_data, action_data
                ):
                    action_path, previous_data = SubmissionSupplement._locate_action(
                        action, question_xpath, action_data, action_supplemental_data
                    )
                    _, new_data = SubmissionSupplement._locate_action(
                        action, question_xpath, action_data, upfront_data
                    )
                    SubmissionSupplement._save_upfront_version(
                        asset, submission_uuid, action_path, new_data
                    )
                    # Keep the in-memory copy in sync, so `action.revise_data()`
                    # sees the new version as the current one
                    question_supplemental_data[action_id] = upfront_data
                    action_supplemental_data = upfront_data
                    in_progress_created_upfront = True

                try:
                    new_action_supplemental_data = action.revise_data(
                        submission,
                        action_supplemental_data,
                        action_data,
                        in_progress_created_upfront=in_progress_created_upfront,
                    )
                except Exception:
                    if in_progress_created_upfront:
                        # The launch was refused (e.g. usage limit reached) or
                        # put off (quota exceeded, retried later by Celery): the
                        # request fails as it always has, and the action is put
                        # back as it was
                        SubmissionSupplement._undo_upfront_write(
                            asset, submission_uuid, action_path, previous_data
                        )
                    raise

                if new_action_supplemental_data is None:
                    # Still running: nothing new to save for this action, apart
                    # from the refresh of its `in_progress` version
                    if action.action_class_config.create_in_progress_upfront:
                        action_path, running_data = SubmissionSupplement._locate_action(
                            action,
                            question_xpath,
                            action_data,
                            action_supplemental_data,
                        )
                        SubmissionSupplement._refresh_in_progress_action(
                            asset, submission_uuid, action_path, running_data
                        )
                    continue

                has_new_data = True
                question_supplemental_data[action_id] = new_action_supplemental_data

                if action_id == Action.MANUAL_QUAL:
                    # Defer tracker sync until the supplement content is
                    # actually persisted below, so both writes commit or
                    # roll back together
                    pending_qual_tag_syncs.append((feature.params, action_data))

        supplemental_data['_version'] = schema_version
        if not has_new_data:
            # Only running actions: their refresh is saved above, and a full
            # rewrite of `content` could erase an edit made meanwhile
            return supplemental_data

        # If this validation or the update below fails, the `in_progress` version
        # saved upfront stays as the latest one with no poll to end it. A new
        # launch calls the service again and saves its result
        validate_submission_supplement(asset, supplemental_data)

        with transaction.atomic():
            SubmissionSupplement.objects.filter(
                asset=asset, submission_uuid=submission_uuid
            ).update(content=supplemental_data)

            for params, action_data in pending_qual_tag_syncs:
                SubmissionSupplement._sync_qual_tag_trackers(
                    asset, params, action_data
                )

        return supplemental_data

    @staticmethod
    def _locate_action(
        action, question_xpath: str, action_data: dict, action_supplemental_data: dict
    ) -> tuple[list[str], dict]:
        """
        Return the keys leading to the action's data in `content`, and that
        data within `action_supplemental_data` (the same object, not a copy)

        A localized action (e.g. translation) has one block per language: the
        path leads to it, so targeted updates never rewrite sibling languages
        """
        path = [question_xpath, action.ID]
        if action.action_class_config.allow_multiple:
            needle = action_data[action.action_class_config.action_data_key]
            path.append(needle)
            action_supplemental_data = action_supplemental_data.get(needle, {})
        return path, action_supplemental_data

    @staticmethod
    def _save_upfront_version(
        asset: 'kpi.Asset',
        submission_uuid: str,
        action_path: list[str],
        new_data: dict,
    ) -> None:
        """
        Save the action with its new `in_progress` version on top, before the
        external service is called

        `_version` is written in the same statement: on a new supplement this is
        the first write, and content without it is read back as the legacy
        schema, which drops it
        """
        SubmissionSupplement.objects.filter(
            asset=asset, submission_uuid=submission_uuid
        ).update(
            content=JSONBSet(
                UpdateJSONFieldAttributes(
                    'content', path=action_path, updates=new_data
                ),
                ['_version'],
                Value(SCHEMA_VERSIONS[0], output_field=models.JSONField()),
            )
        )

    @staticmethod
    def _refresh_in_progress_action(
        asset: 'kpi.Asset',
        submission_uuid: str,
        action_path: list[str],
        running_data: dict,
    ) -> None:
        """
        Move the action's `_dateModified` forward while it is still running, so
        the front end knows when it last moved. `running_data`, the in-memory
        copy the caller returns, is kept in sync with what was saved
        """
        date_modified = utc_datetime_to_js_str(timezone.now())
        if SubmissionSupplement._update_while_in_progress(
            asset,
            submission_uuid,
            action_path,
            UpdateJSONFieldAttributes(
                'content', path=[*action_path, '_dateModified'], updates=date_modified
            ),
        ):
            running_data['_dateModified'] = date_modified

    @staticmethod
    def _undo_upfront_write(
        asset: 'kpi.Asset',
        submission_uuid: str,
        action_path: list[str],
        previous_data: dict,
    ) -> None:
        """
        Put the action back as it was before its `in_progress` version was
        saved upfront, unless a result landed meanwhile
        """
        if previous_data:
            content = JSONBSet(
                F('content'),
                action_path,
                Value(previous_data, output_field=models.JSONField()),
            )
        else:
            # Nothing was there before: remove the action, and its question too
            # when nothing else is left on it
            question_xpath = action_path[0]
            without_action = RemoveJSONFieldAttribute('content', action_path)
            content = Case(
                When(
                    Exact(
                        KeyTransform(question_xpath, without_action),
                        Value({}, output_field=models.JSONField()),
                    ),
                    then=RemoveJSONFieldAttribute('content', [question_xpath]),
                ),
                default=without_action,
            )

        SubmissionSupplement._update_while_in_progress(
            asset, submission_uuid, action_path, content
        )

    @staticmethod
    def fail_in_progress_action(
        asset: 'kpi.Asset',
        submission_uuid: str,
        question_xpath: str,
        action_id: str,
        action_data: dict,
        error: str,
        version_uuid: str | None,
    ) -> bool:
        """
        End the run `version_uuid` with a `failed` version carrying `error`,
        and tell whether it was saved

        For a run nothing else will end, such as a poll that crashed or ran
        out of retries. Saved only while that run is still the latest version
        and still `in_progress`: a result or a deletion that landed meanwhile
        is kept, and so is a later run launched after it, which an old poll
        must never end. `version_uuid` is `None` for a poll that does not know
        its run (scheduled before its `in_progress` version was saved), which
        then ends whichever run is in progress

        Once ended, what is left of a chunked run is cancelled: nothing else
        would send its remaining chunks, nor stop the job of the one being
        transcribed
        """
        supplemental_data = SubmissionSupplement.retrieve_data(
            asset, submission_root_uuid=submission_uuid
        )
        question_supplemental_data = supplemental_data.get(question_xpath, {})
        if not (action_supplemental_data := question_supplemental_data.get(action_id)):
            return False

        action = asset.advanced_features_set.get(
            question_xpath=question_xpath, action=action_id
        ).to_action(
            prefetched_dependencies={
                'question_supplemental_data': question_supplemental_data
            }
        )
        action_path, running_data = SubmissionSupplement._locate_action(
            action, question_xpath, action_data, action_supplemental_data
        )
        if not (
            running_version := SubmissionSupplement._get_running_version(
                action, running_data, version_uuid
            )
        ):
            return False

        failed_data = {
            key: value
            for key, value in action_data.items()
            # Request-only, forbidden in a saved version by the result schema
            if key != 'auto_accept'
        }
        failed_data.update(status='failed', error=error)
        _, failed_action_data = SubmissionSupplement._locate_action(
            action,
            question_xpath,
            action_data,
            action.get_new_action_supplemental_data(
                action_supplemental_data,
                failed_data,
                running_version.get(action.DEPENDENCY_FIELD),
            ),
        )
        # The run read above, even for a poll that does not know its run:
        # the `failed` version is built on it, and its chunks are cancelled
        run_uuid = running_version[action.UUID_FIELD]
        # Checked again in the update itself: a result or a new run can still
        # land between the read above and this write
        if not SubmissionSupplement._update_while_in_progress(
            asset,
            submission_uuid,
            action_path,
            UpdateJSONFieldAttributes(
                'content', path=action_path, updates=failed_action_data
            ),
            version_uuid=run_uuid,
        ):
            return False

        service_class = action.get_nlp_service_class()
        if issubclass(service_class, ChunkedTranscriptionEngine):
            ChunkedTranscriptionRun(
                asset, submission_uuid, question_xpath, run_uuid
            ).cancel(
                lambda: service_class(
                    submission={SUBMISSION_UUID_FIELD: submission_uuid}, asset=asset
                )
            )
        return True

    @staticmethod
    def _get_running_version(
        action, running_data: dict, version_uuid: str | None
    ) -> dict | None:
        """
        Return the latest version of the action while it is `in_progress`, and
        is the run `version_uuid` when one is given, otherwise `None`

        `running_data` is the action's data as `_locate_action()` returns it,
        in its language for a localized action
        """
        versions = running_data.get(action.VERSION_FIELD) or []
        if not versions:
            return None
        latest_version = versions[0]
        if latest_version[action.VERSION_DATA_FIELD].get('status') != 'in_progress':
            return None
        if version_uuid and latest_version[action.UUID_FIELD] != version_uuid:
            return None
        return latest_version

    @staticmethod
    def _has_run_ended(action, running_data: dict, version_uuid: str) -> bool:
        """
        Tell whether the latest version of the action is the result of the run
        `version_uuid`

        A result is saved as a new version right on top of its run's
        `in_progress` one. A poll resumed once it was saved is given the
        result's own `_uuid` instead, see `_extract_bulk_item_version_uuid()`.

        `running_data` is the action's data as `_locate_action()` returns it,
        in its language for a localized action
        """
        versions = running_data.get(action.VERSION_FIELD) or []
        if not versions:
            return False
        latest_status = versions[0][action.VERSION_DATA_FIELD].get('status')
        if latest_status not in ('complete', 'failed'):
            return False
        return version_uuid in (version[action.UUID_FIELD] for version in versions[:2])

    @staticmethod
    def _update_while_in_progress(
        asset: 'kpi.Asset',
        submission_uuid: str,
        action_path: list[str],
        content,
        version_uuid: str | None = None,
    ) -> bool:
        """
        Apply the `content` expression while the action's latest version is
        still `in_progress`, and tell whether it was applied

        A targeted JSON update, never a rewrite of `content`: it cannot erase an
        edit made on the same submission meanwhile. The condition on the status
        leaves a result or a deletion landing in between untouched.
        `version_uuid` narrows it to that one run, so a later run that is
        `in_progress` too is left untouched as well
        """
        latest_version = 'content'
        for key in [*action_path, '_versions', '0']:
            latest_version = KeyTransform(key, latest_version)

        conditions = [
            Exact(
                KeyTextTransform('status', KeyTransform('_data', latest_version)),
                'in_progress',
            )
        ]
        if version_uuid:
            conditions.append(
                Exact(KeyTextTransform('_uuid', latest_version), version_uuid)
            )

        updated = SubmissionSupplement.objects.filter(
            *conditions,
            asset=asset,
            submission_uuid=submission_uuid,
        ).update(content=content)
        return bool(updated)

    @staticmethod
    def _sync_qual_tag_trackers(
        asset: 'kpi.Asset', params: list, action_data: dict
    ) -> None:
        """
        Create QATagTracker rows for any new tags submitted on a qualTags question
        """
        question_uuid = action_data.get('uuid')
        tag_values = action_data.get('value')

        if not question_uuid or not tag_values:
            return

        question_type = next(
            (q['type'] for q in params if q.get('uuid') == question_uuid),
            None,
        )

        if question_type != QUESTION_TYPE_TAGS:
            return

        # Ignore conflicts so existing tag tracker records are skipped instead of
        # raising an integrity error
        QATagTracker.objects.bulk_create(
            [
                QATagTracker(asset=asset, question_uuid=question_uuid, value=tag)
                for tag in tag_values
            ],
            ignore_conflicts=True,
        )

    @staticmethod
    def retrieve_data(
        asset: 'kpi.Asset',
        submission_root_uuid: str | None = None,
        prefetched_supplement: dict | None = None,
        for_output: bool = False,
    ) -> dict | list[dict]:
        """
        `for_output = True` returns a flattened and simplified list of columns
        (field names) and values contributed by each enabled action, for use in
        exports and the like. Where multiple actions attempt to provide the
        same column, the most recent action result wins by date. Deletions
        compete too: when the most recent result is a deletion, the column is
        omitted instead of falling back to an older result from a sibling action
        """

        from .utils.versioning import migrate_submission_supplementals

        if (submission_root_uuid is None) == (prefetched_supplement is None):
            raise ValueError(
                'Specify either `submission_root_uuid` or `prefetched_supplement`'
            )

        if submission_root_uuid:
            submission_uuid = remove_uuid_prefix(submission_root_uuid)
            try:
                supplemental_data = SubmissionSupplement.objects.get(
                    asset=asset, submission_uuid=submission_uuid
                ).content
            except SubmissionSupplement.DoesNotExist:
                supplemental_data = None
        else:
            supplemental_data = prefetched_supplement

        if not supplemental_data:
            return {}

        schema_version = supplemental_data.pop('_version', None)

        if schema_version not in SCHEMA_VERSIONS:
            # TODO: raise error. Unknown version
            raise NotImplementedError

        if schema_version != SCHEMA_VERSIONS[0]:
            migrated_data = migrate_submission_supplementals(supplemental_data)
            if migrated_data is None:
                raise InvalidAction
            supplemental_data = migrated_data
            schema_version = supplemental_data.pop('_version')

        retrieved_supplemental_data = {}
        data_for_output = {}

        for question_xpath, data_for_this_question in supplemental_data.items():
            processed_data_for_this_question = retrieved_supplemental_data.setdefault(
                question_xpath, {}
            )
            advanced_features_for_this_question = asset.advanced_features_set.filter(
                question_xpath=question_xpath
            )
            output_data_for_question = {}
            max_sort_by_date_by_key = {}
            winning_data_by_key = {}

            for action_id, action_data in data_for_this_question.items():
                if not ACTION_IDS_TO_CLASSES.get(action_id):
                    # An action class present in the submission data no longer
                    # exists in the application code
                    # TODO: log an error
                    continue
                try:
                    feature = advanced_features_for_this_question.get(action=action_id)
                except QuestionAdvancedFeature.DoesNotExist:
                    # Stale data: the action is no longer configured for this
                    # question. Skip it so reads still succeed
                    _warn_unconfigured_action(asset.pk, question_xpath, action_id)
                    continue

                action = feature.to_action()

                retrieved_data = action.retrieve_data(action_data)
                processed_data_for_this_question[action_id] = retrieved_data
                if for_output:
                    # Arbitrate the output data so that each column is only
                    # represented once, and that the most recent action result
                    # wins by date. A deletion competes here too, so it can
                    # suppress an older accepted result from a sibling action
                    transformed_data = action.transform_data_for_output(retrieved_data)
                    for field_key, field_data in transformed_data.items():
                        # Omit `_dateAccepted` from the output data
                        sort_by_date = field_data.pop(SORT_BY_DATE_FIELD, None)
                        if not sort_by_date:
                            # Never return data without a date
                            continue
                        existing_max_date = max_sort_by_date_by_key.get(field_key, '')
                        if not existing_max_date or existing_max_date < sort_by_date:
                            max_sort_by_date_by_key[field_key] = sort_by_date
                            winning_data_by_key[field_key] = field_data

            for field_key, field_data in winning_data_by_key.items():
                if field_data.pop(DELETED_FIELD, False):
                    # The most recent result for this column is a deletion: omit
                    # the column instead of falling back to an older result from
                    # a sibling action
                    continue
                # Columns may be represented by a string or a tuple of strings
                # for when the API expects something like
                # {'translation': {'lang1': {value...}, 'lang2': {value...}}}
                # where ('translation','lang1') would be one key and
                # ('translation', 'lang2') would be the other
                if isinstance(field_key, str):
                    output_data_for_question[field_key] = field_data
                else:
                    # see https://stackoverflow.com/questions/13687924/setting-a-value-in-a-nested-python-dictionary-given-a-list-of-indices-and-value  # noqa: E501
                    current = output_data_for_question
                    for key_str in field_key[:-1]:
                        current = current.setdefault(key_str, {})
                    current[field_key[-1]] = field_data
            data_for_output[question_xpath] = output_data_for_question

        retrieved_supplemental_data['_version'] = schema_version

        if for_output:
            return data_for_output

        return retrieved_supplemental_data


class QuestionAdvancedFeature(models.Model):
    uid = KpiUidField(uid_prefix='qaf', primary_key=True)
    asset = models.ForeignKey(
        'kpi.Asset',
        related_name='advanced_features_set',
        null=False,
        blank=False,
        on_delete=models.CASCADE,
    )
    action = models.CharField(
        max_length=60,
        choices=Action.choices,
        db_index=True,
        null=False,
        blank=False,
    )
    question_xpath = models.CharField(null=False, blank=False, max_length=2000)
    params = LazyDefaultJSONBField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['asset_id', 'question_xpath', 'action'],
                name='unique_advanced_feature',
            )
        ]

    def save(self, *args, **kwargs):
        action_class = ACTION_IDS_TO_CLASSES[self.action]
        action_class.validate_params(self.params)
        super().save(*args, **kwargs)

    def to_action(self, prefetched_dependencies: dict | None = None) -> Action:
        action_class = ACTION_IDS_TO_CLASSES[self.action]
        return action_class(
            source_question_xpath=self.question_xpath,
            params=self.params,
            asset=self.asset,
            prefetched_dependencies=prefetched_dependencies,
        )


class QATagTracker(models.Model):
    asset = models.ForeignKey(
        'kpi.Asset',
        related_name='qa_tag_trackers',
        on_delete=models.CASCADE,
    )
    question_uuid = models.CharField(max_length=36)
    value = models.CharField(max_length=255)

    class Meta:
        verbose_name = 'QA tag tracker'
        verbose_name_plural = 'QA tag trackers'
        constraints = [
            models.UniqueConstraint(
                fields=['asset', 'question_uuid', 'value'],
                name='unique_qa_tag_per_question',
            )
        ]

    def __str__(self):
        return f'{self.value} (asset={self.asset_id}, question={self.question_uuid})'


class BulkActionStatus(models.TextChoices):
    """
    Represents the lifecycle status of a batch job

    Note: There is no 'failed' status at the parent level. Only individual
    BulkActionItems can be 'failed'. A parent job is marked as 'complete'
    once all constituent items have reached a terminal state (complete,
    failed, or cancelled).
    """
    PENDING = 'pending'
    IN_PROGRESS = 'in_progress'
    COMPLETE = 'complete'
    CANCELLED = 'cancelled'


class BulkActionItemStatus(models.TextChoices):
    PENDING = 'pending'
    IN_PROGRESS = 'in_progress'
    COMPLETE = 'complete'
    FAILED = 'failed'
    CANCELLED = 'cancelled'


# An item reaches one of these exactly once, which makes them the natural
# trigger for refreshing the bulk processing history log: the progress numbers
# only ever change when an item lands here
TERMINAL_BULK_ACTION_ITEM_STATUSES = frozenset(
    [
        BulkActionItemStatus.COMPLETE,
        BulkActionItemStatus.FAILED,
        BulkActionItemStatus.CANCELLED,
    ]
)


PENDING_OPERATION_MARKER = 'pending'

BULK_ACTION_TYPE_TRANSCRIPTION = 'transcription'
BULK_ACTION_TYPE_TRANSLATION = 'translation'


class SubsequenceBulkAction(AbstractTimeStampedModel):
    uid = KpiUidField(uid_prefix='sba', primary_key=True)
    asset = models.ForeignKey(
        'kpi.Asset',
        related_name='subsequence_bulk_actions',
        on_delete=models.CASCADE,
    )
    status = models.CharField(
        max_length=20,
        choices=BulkActionStatus.choices,
        default=BulkActionStatus.PENDING,
        db_index=True,
    )
    action_id = models.CharField(
        max_length=60,
        choices=Action.choices,
        db_index=True,
    )
    question_xpath = models.CharField(max_length=2000)
    params = LazyDefaultJSONBField(default=dict)
    auto_accept = models.BooleanField(default=False)
    # Uses a denormalized username string, similar to `Asset.created_by`,
    # instead of a foreign key so job records remain intact through user
    # lifecycle changes and are inexpensive to render.
    created_by = models.CharField(max_length=150, db_index=True)
    cancelled_by = models.CharField(
        max_length=150,
        db_index=True,
        null=True,
        blank=True,
    )
    progress = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['-date_created']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._original_status = self.status

    @staticmethod
    def make_params_hash(params: dict) -> str:
        """
        Generates a deterministic SHA-256 hash from a dictionary of parameters

        To ensure idempotency, parameters are sorted by key before serialization
        so that identical settings always produce the same hash, regardless of
        dictionary order.
        """
        params_json = json.dumps(params, sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(params_json.encode()).hexdigest()

    @classmethod
    def create_with_items(
        cls,
        *,
        asset,
        action_id: str,
        question_xpath: str,
        params: dict,
        created_by: str,
        submission_root_uuids: list[str],
        status: str = BulkActionStatus.PENDING,
        auto_accept: bool = False,
    ) -> 'SubsequenceBulkAction':
        """
        Orchestrates the atomic creation of a bulk action and its constituent items

        This method wraps the creation of the parent `SubsequenceBulkAction` and all
        related `SubsequenceBulkActionItem` rows in a single database transaction.
        If any child item violates the uniqueness constraint, the entire transaction
        is rolled back to prevent partial or duplicate records.
        """
        if not submission_root_uuids:
            raise ValueError('A bulk action must target at least one submission.')

        params_hash = cls.make_params_hash(params)

        with transaction.atomic():
            parent = cls.objects.create(
                asset=asset,
                action_id=action_id,
                question_xpath=question_xpath,
                params=params,
                created_by=created_by,
                status=status,
                auto_accept=auto_accept,
            )
            SubsequenceBulkActionItem.objects.bulk_create(
                [
                    SubsequenceBulkActionItem(
                        parent=parent,
                        submission_root_uuid=submission_root_uuid,
                        action_id=action_id,
                        question_xpath=question_xpath,
                        status=status,
                        hash=params_hash,
                    )
                    for submission_root_uuid in submission_root_uuids
                ]
            )
        return parent

    def _propagate_status_to_items(self):
        """
        Synchronizes the status of non-terminal child items with the parent job

        When a parent job moves to 'in_progress', pending items are also moved
        to 'in_progress'. When a parent is 'cancelled', all active children are
        cancelled. Items already in a terminal state (complete, failed) are
        never modified.
        """
        if self.status == BulkActionStatus.IN_PROGRESS:
            self.items.filter(status=BulkActionItemStatus.PENDING).update(
                status=BulkActionItemStatus.IN_PROGRESS,
                date_modified=timezone.now(),
            )
        elif self.status == BulkActionStatus.CANCELLED:
            self.items.filter(
                status__in=[
                    BulkActionItemStatus.PENDING,
                    BulkActionItemStatus.IN_PROGRESS,
                ]
            ).update(
                status=BulkActionItemStatus.CANCELLED,
                date_modified=timezone.now(),
            )

    def save(
        self,
        force_insert=False,
        force_update=False,
        using=None,
        update_fields=None,
    ):
        is_new = self._state.adding
        should_sync_items = update_fields is None or 'status' in update_fields
        previous_status = self._original_status

        with transaction.atomic():
            super().save(
                force_insert=force_insert,
                force_update=force_update,
                using=using,
                update_fields=update_fields,
            )
            if should_sync_items and not is_new and previous_status != self.status:
                self._propagate_status_to_items()

        if should_sync_items:
            self._original_status = self.status

    def start_batch(self) -> 'SubsequenceBulkAction':
        """
        Move a pending batch into execution

        The parent status change propagates pending children to in_progress,
        then the child Celery jobs are queued after the transaction commits so
        workers never see partially-created bulk action rows.
        """
        with transaction.atomic():
            locked = type(self).objects.select_for_update().get(pk=self.pk)
            if locked.status != BulkActionStatus.PENDING:
                self.refresh_from_db()
                return self

            locked.status = BulkActionStatus.IN_PROGRESS
            locked.save(update_fields=['status', 'date_modified'])
            transaction.on_commit(lambda: locked._schedule_batch_tasks())

        self.refresh_from_db()
        return self

    def cancel(self, *, cancelled_by: str | None = None) -> 'SubsequenceBulkAction':
        """
        Cancels the bulk action job and propagates cancellation to all eligible
        child items

        Database state transitions are performed atomically. Failures during
        external Google cancellation requests are logged and do not roll back
        the database transaction.
        """
        with transaction.atomic():
            locked = type(self).objects.select_for_update().get(pk=self.pk)
            if locked.status in [BulkActionStatus.CANCELLED, BulkActionStatus.COMPLETE]:
                self.refresh_from_db()
                return self

            in_progress_items = list(
                locked.items.filter(
                    status=BulkActionItemStatus.IN_PROGRESS,
                ).exclude(
                    service_id__isnull=True,
                ).exclude(
                    service_id='',
                ).exclude(
                    service_id=PENDING_OPERATION_MARKER,
                )
            )

            locked.status = BulkActionStatus.CANCELLED
            update_fields = ['status', 'date_modified']
            if cancelled_by and locked.cancelled_by != cancelled_by:
                locked.cancelled_by = cancelled_by
                update_fields.append('cancelled_by')
            locked.save(update_fields=update_fields)

            # Schedule the history log sync inside the atomic block so
            # that transaction.on_commit() defers it until after the DB
            # commit. Outside the block there is no open transaction,
            # causing on_commit to fire synchronously and add latency to
            # the cancel response.
            from .audit import sync_bulk_action_history_log

            sync_bulk_action_history_log(locked)

        for item in in_progress_items:
            try:
                item.cancel_external_operation()
            except Exception:
                logging.exception(
                    'Failed to cancel bulk action external operation for '
                    f'{locked.uid=}, {item.uid=}, {item.service_id=}'
                )

        self.refresh_from_db()
        return self

    def _schedule_batch_tasks(self) -> None:
        """
        Enqueue one execution task per child item plus parent status polling

        Scheduling happens from transaction.on_commit() callbacks and watchdog
        tasks. Broker failures must not raise back into the request after the
        database transaction has already committed, stale in-progress batches
        are retried by resume_stuck_bulk_actions().
        """
        from .tasks import start_bulk_item_job, update_batch_status

        delay_between_jobs = self._get_delay_between_jobs()
        item_ids = list(
            self.items.filter(status=BulkActionItemStatus.IN_PROGRESS)
            .values_list('pk', flat=True)
        )

        for index, item_id in enumerate(item_ids):
            countdown = (index * delay_between_jobs) if delay_between_jobs else 0
            try:
                start_bulk_item_job.apply_async(
                    args=(item_id,),
                    countdown=countdown,
                )
            except Exception:
                logging.exception(
                    'Failed to schedule bulk action item job for '
                    f'{self.uid=}, {item_id=}'
                )

        try:
            update_batch_status.apply_async(
                args=(self.pk,),
                countdown=settings.BULK_ACTION_STATUS_POLL_INTERVAL,
            )
        except Exception:
            logging.exception(
                f'Failed to schedule bulk action status polling for {self.uid=}'
            )

    def _get_delay_between_jobs(self) -> float:
        """
        Return the per-item enqueue delay required by configured rate limits
        """
        config = settings.BULK_ACTION_RATE_LIMITS.get(self.action_id)
        if not config:
            return 0

        max_jobs_per_minute = config.get('max_jobs_per_minute', 0)
        if not max_jobs_per_minute:
            return 0
        return 60 / max_jobs_per_minute

    def get_item_status_counts(self) -> dict[str, int]:
        """
        Return item counts grouped for bulk-processing activity log metadata
        """
        counts = self.items.aggregate(
            total=Count('pk'),
            pending=Count(
                'pk',
                filter=Q(status=BulkActionItemStatus.PENDING),
            ),
            in_progress=Count(
                'pk',
                filter=Q(status=BulkActionItemStatus.IN_PROGRESS),
            ),
            completed=Count(
                'pk',
                filter=Q(status=BulkActionItemStatus.COMPLETE),
            ),
            failed=Count(
                'pk',
                filter=Q(status=BulkActionItemStatus.FAILED),
            ),
            cancelled=Count(
                'pk',
                filter=Q(status=BulkActionItemStatus.CANCELLED),
            ),
        )
        return {key: value or 0 for key, value in counts.items()}

    def get_bulk_action_type(self) -> str:
        if self.action_id in AUTOMATIC_TRANSCRIPTION_ACTION_IDS:
            return BULK_ACTION_TYPE_TRANSCRIPTION
        if self.action_id == Action.AUTOMATIC_GOOGLE_TRANSLATION:
            return BULK_ACTION_TYPE_TRANSLATION
        return self.action_id

    def get_history_log_metadata(self) -> dict:
        """
        Build the bulk-specific metadata embedded in project history logs

        `processed_count` follows the product requirement: successful, failed,
        and cancelled submissions are no longer active.
        """
        counts = self.get_item_status_counts()
        processed_count = (
            counts['completed'] + counts['failed'] + counts['cancelled']
        )
        bulk_action_type = self.get_bulk_action_type()
        return {
            'uid': self.uid,
            'action_id': self.action_id,
            'type': bulk_action_type,
            'status': self.status,
            'question_xpath': self.question_xpath,
            'params': self.params,
            'created_by': self.created_by,
            'cancelled_by': self.cancelled_by,
            'total_count': counts['total'],
            'processed_count': processed_count,
            'completed_count': counts['completed'],
            'failed_count': counts['failed'],
            'cancelled_count': counts['cancelled'],
        }


class SubsequenceBulkActionItem(AbstractTimeStampedModel):
    uid = KpiUidField(uid_prefix='sbai', primary_key=True)
    parent = models.ForeignKey(
        SubsequenceBulkAction,
        related_name='items',
        on_delete=models.CASCADE,
    )
    submission_root_uuid = models.CharField(max_length=249, db_index=True)
    action_id = models.CharField(
        max_length=60,
        choices=Action.choices,
        db_index=True,
    )
    question_xpath = models.CharField(max_length=2000)
    status = models.CharField(
        max_length=20,
        choices=BulkActionItemStatus.choices,
        default=BulkActionItemStatus.PENDING,
        db_index=True,
    )
    hash = models.CharField(max_length=64, db_index=True)
    service_id = models.CharField(max_length=2048, null=True, blank=True)
    failure_error = models.TextField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    'action_id',
                    'submission_root_uuid',
                    'question_xpath',
                    'hash',
                ],
                condition=Q(
                    status__in=[
                        BulkActionItemStatus.PENDING,
                        BulkActionItemStatus.IN_PROGRESS,
                    ]
                ),
                name='uniq_active_bulk_job_item_per_submission_action',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.hash and self.parent_id:
            self.hash = self.parent.make_params_hash(self.parent.params)
        super().save(*args, **kwargs)

    def cancel_external_operation(self) -> None:
        if not self.service_id:
            return

        service = self._get_external_service()
        service.cancel_google_operation(self.service_id)

    def _get_external_service(self):
        from .integrations.gemini.gemini_transcribe import GeminiTranscriptionService
        from .integrations.google.google_transcribe import GoogleTranscriptionService
        from .integrations.google.google_translate import GoogleTranslationService

        service_class_by_action = {
            Action.AUTOMATIC_GEMINI_TRANSCRIPTION: GeminiTranscriptionService,
            Action.AUTOMATIC_GOOGLE_TRANSCRIPTION: GoogleTranscriptionService,
            Action.AUTOMATIC_GOOGLE_TRANSLATION: GoogleTranslationService,
        }
        service_class = service_class_by_action.get(self.action_id)
        if service_class is None:
            raise ValueError(
                f'No external service registered for action_id={self.action_id}'
            )
        return service_class(
            submission={SUBMISSION_UUID_FIELD: self.submission_root_uuid},
            asset=self.parent.asset,
        )


class TranscriptionChunk(AbstractTimeStampedModel):
    """
    One slice of a long audio file going through transcription, for both single
    and bulk processing

    Rows are kept once the transcription completes: `started_at` and `ended_at`
    are how real durations are measured
    """

    id = models.BigAutoField(primary_key=True)
    # `stc` stands for subsequence transcription chunk
    uid = KpiUidField(uid_prefix='stc')
    asset = models.ForeignKey(
        'kpi.Asset',
        related_name='transcription_chunks',
        on_delete=models.CASCADE,
    )
    submission_uuid = models.CharField(max_length=249)
    question_xpath = models.CharField(max_length=2000)
    # `_uuid` of the `in_progress` version this run belongs to, so a re-run after
    # a delete never picks up the rows of a previous run
    version_uuid = models.CharField(max_length=36)
    index = models.PositiveSmallIntegerField()
    # In seconds, into the original audio
    start_offset = models.FloatField()
    end_offset = models.FloatField()
    # Empty until the chunk file is uploaded
    file_path = models.CharField(max_length=2048, blank=True, default='')
    service_id = models.CharField(max_length=2048, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=TranscriptionChunkStatus.choices,
        default=TranscriptionChunkStatus.PENDING,
    )
    # `None` until the chunk is transcribed: an empty string is a valid result
    # for a chunk without speech
    transcript = models.TextField(null=True, blank=True)
    # All rows of a run share `date_created` and `date_modified` moves on every
    # status change, so neither can measure how long a chunk actually took
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    failure_error = models.TextField(null=True, blank=True)
    retry_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['index']
        constraints = [
            models.UniqueConstraint(
                fields=['version_uuid', 'index'],
                name=UNIQUE_TRANSCRIPTION_CHUNK_PER_VERSION,
            ),
        ]
        indexes = [
            # `question_xpath` is left out: a submission only has a handful of
            # rows, so it adds index size without narrowing the search in any
            # useful way
            models.Index(
                fields=['asset', 'submission_uuid'],
                name='transcription_chunk_sub_idx',
            ),
        ]


@lru_cache(maxsize=1024)
def _warn_unconfigured_action(
    asset_id: int, question_xpath: str, action_id: str
) -> None:
    """
    Log each orphaned (asset, question, action) once per process: this runs
    per submission in table and export streams and Sentry turns warnings
    into events
    """
    logging.warning(
        f'Supplement data for asset #{asset_id} references unconfigured '
        f'action {action_id!r} on question {question_xpath!r}'
    )

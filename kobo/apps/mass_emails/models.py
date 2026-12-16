from collections.abc import Callable
from datetime import timedelta
from enum import Enum

from django.db import models
from django.utils import timezone
from import_export import fields, resources

from kobo.apps.kobo_auth.shortcuts import User
from kobo.apps.mass_emails.user_queries import (
    _is_user_active_and_not_trashed,
    get_active_users,
    get_all_test_users,
    get_inactive_users,
    get_users_over_80_percent_of_auto_qa_limits,
    get_users_over_80_percent_of_nlp_limits,
    get_users_over_80_percent_of_storage_limit,
    get_users_over_80_percent_of_submission_limit,
    get_users_over_90_percent_of_auto_qa_limits,
    get_users_over_90_percent_of_nlp_limits,
    get_users_over_90_percent_of_storage_limit,
    get_users_over_90_percent_of_submission_limit,
    get_users_over_100_percent_of_auto_qa_limits,
    get_users_over_100_percent_of_nlp_limits,
    get_users_over_100_percent_of_storage_limit,
    get_users_over_100_percent_of_submission_limit,
    is_user_a_test_user,
    is_user_active,
    is_user_inactive,
    is_user_over_80_percent_of_auto_qa_limits,
    is_user_over_80_percent_of_nlp_limits,
    is_user_over_80_percent_of_storage_limit,
    is_user_over_80_percent_of_submission_limit,
    is_user_over_90_percent_of_auto_qa_limits,
    is_user_over_90_percent_of_nlp_limits,
    is_user_over_90_percent_of_storage_limit,
    is_user_over_90_percent_of_submission_limit,
    is_user_over_100_percent_of_auto_qa_limits,
    is_user_over_100_percent_of_nlp_limits,
    is_user_over_100_percent_of_storage_limit,
    is_user_over_100_percent_of_submission_limit,
)
from kpi.fields import KpiUidField
from kpi.models.abstract_models import AbstractTimeStampedModel
from kpi.utils.log import logging

USER_QUERIES: dict[str, Callable] = {
    'users_above_80_percent_storage': get_users_over_80_percent_of_storage_limit,
    'users_above_90_percent_storage': get_users_over_90_percent_of_storage_limit,
    'users_above_100_percent_storage': get_users_over_100_percent_of_storage_limit,
    'users_inactive_for_365_days': get_inactive_users,
    'users_active_within_365_days': get_active_users,
    'users_above_80_percent_submissions': get_users_over_80_percent_of_submission_limit,
    'users_above_90_percent_submissions': get_users_over_90_percent_of_submission_limit,
    'users_above_100_percent_submissions': get_users_over_100_percent_of_submission_limit,  # noqa: E501
    'users_above_80_percent_nlp_usage': get_users_over_80_percent_of_nlp_limits,
    'users_above_90_percent_nlp_usage': get_users_over_90_percent_of_nlp_limits,
    'users_above_100_percent_nlp_usage': get_users_over_100_percent_of_nlp_limits,
    'users_above_80_percent_autoqa_usage': get_users_over_80_percent_of_auto_qa_limits,
    'users_above_90_percent_autoqa_usage': get_users_over_90_percent_of_auto_qa_limits,
    'users_above_100_percent_autoqa_usage': get_users_over_100_percent_of_auto_qa_limits,  # noqa: E501
    'test_users': get_all_test_users,
}
USER_QUERY_CHOICES = [(name, name.lower()) for name in USER_QUERIES.keys()]
# One cheap single-user boolean check per USER_QUERIES entry, used to
# re-validate a stale enqueued record without re-running the fleet-wide query
USER_ELIGIBILITY_CHECKS: dict[str, Callable] = {
    'users_above_80_percent_storage': is_user_over_80_percent_of_storage_limit,
    'users_above_90_percent_storage': is_user_over_90_percent_of_storage_limit,
    'users_above_100_percent_storage': is_user_over_100_percent_of_storage_limit,
    'users_inactive_for_365_days': is_user_inactive,
    'users_active_within_365_days': is_user_active,
    'users_above_80_percent_submissions': is_user_over_80_percent_of_submission_limit,
    'users_above_90_percent_submissions': is_user_over_90_percent_of_submission_limit,
    'users_above_100_percent_submissions': is_user_over_100_percent_of_submission_limit,  # noqa
    'users_above_80_percent_nlp_usage': is_user_over_80_percent_of_nlp_limits,
    'users_above_90_percent_nlp_usage': is_user_over_90_percent_of_nlp_limits,
    'users_above_100_percent_nlp_usage': is_user_over_100_percent_of_nlp_limits,
    'users_above_80_percent_autoqa_usage': is_user_over_80_percent_of_auto_qa_limits,
    'users_above_90_percent_autoqa_usage': is_user_over_90_percent_of_auto_qa_limits,
    'users_above_100_percent_autoqa_usage': is_user_over_100_percent_of_auto_qa_limits,  # noqa
    'test_users': is_user_a_test_user,
}
EmailType = Enum('EmailType', ['RECURRING', 'ONE_TIME'])


class EmailStatus(models.TextChoices):
    ENQUEUED = 'enqueued'
    FAILED = 'failed'
    SENT = 'sent'
    STALE = 'stale'


class MassEmailConfig(AbstractTimeStampedModel):
    uid = KpiUidField(uid_prefix='mec')
    name = models.CharField()
    subject = models.CharField(null=True, blank=True, max_length=200)
    template = models.TextField(
        null=True,
        blank=True,
        help_text='Available placeholders:<br />'
        '##username##<br />'
        "##full_name## - user's full name<br />"
        "##plan_name## - user's current subscription plan",
    )
    query = models.CharField(
        null=True, blank=True, max_length=100, choices=USER_QUERY_CHOICES
    )
    frequency = models.IntegerField(
        default=-1,
        help_text='-1: one-time email<br />'
        '1: recurring, sent daily<br />'
        '&gt;1: recurring, sent every N days',
    )
    live = models.BooleanField(default=False)

    def __str__(self):
        return self.name

    @property
    def type(self):
        if self.frequency == -1:
            return EmailType.ONE_TIME
        return EmailType.RECURRING

    @classmethod
    def export_resource_classes(cls):
        return {
            'mass_email_config_expected_recipients': (
                'Expected recipients resource',
                MassEmailConfigExpectedRecipientsResource,
            ),
            'mass_email_config_recipients': (
                'Last 30 days recipients resource',
                MassEmailConfigRecipientsResource,
            ),
        }

    def get_users_queryset(self):
        queryset_getter = USER_QUERIES.get(self.query, lambda: [])
        parameters = self._resolve_parameters(queryset_getter)
        return queryset_getter(**parameters)

    def is_user_still_eligible(
        self, user: User | None, reevaluate_query: bool = True
    ) -> bool:
        """
        Whether a queued record's recipient may still be emailed.

        A deleted, deactivated or trashed user is never eligible. With
        `reevaluate_query`, the user is also re-checked against
        `self.query`'s criteria - used for records that sat in the queue
        long enough to go stale.
        """

        # This also keeps the fail-open path below from applying to a
        # deleted, deactivated or trashed user.
        if not _is_user_active_and_not_trashed(user):
            return False

        if not reevaluate_query:
            return True

        check = USER_ELIGIBILITY_CHECKS.get(self.query)
        if check is None:
            # Only reachable if an admin edits a live config's `query` while
            # old records are still enqueued. Fail open rather than silently
            # dropping mail an unrelated admin edit didn't intend to affect.
            logging.warning(
                f'No eligibility check registered for query {self.query!r} on '
                f'MassEmailConfig {self.id}; treating {user} as still eligible.'
            )
            return True
        queryset_getter = USER_QUERIES.get(self.query, lambda: [])
        parameters = self._resolve_parameters(queryset_getter)
        return check(user, **parameters)

    def _resolve_parameters(self, func: Callable) -> dict:
        parameters = {}
        for param in self.parameters.all():
            if (
                param.name not in func.__annotations__
                or func.__annotations__[param.name] not in (int, float, str)
            ):  # fmt: skip
                continue
            try:
                value = func.__annotations__[param.name](param.value)
            except ValueError:
                continue

            parameters[param.name] = value

        return parameters


class MassEmailConfigExpectedRecipientsResource(resources.ModelResource):
    recipients = fields.Field(dehydrate_method='get_recipients')

    class Meta:
        model = MassEmailConfig
        fields = (
            'name',
            'uid',
            'recipients',
        )

    def get_recipients(self, email_config):
        user_queryset = email_config.get_users_queryset()
        return [
            user
            for user in user_queryset.values('username', 'email', 'extra_details__uid')
        ]

    def after_export(self, queryset, dataset, **kwargs):
        # change from 1 row per config to 1 row per user
        super().after_export(queryset, dataset, **kwargs)
        preformatted = dataset._data
        reformatted = []
        for [config_name, uid, users] in preformatted:
            for user in users:
                reformatted.append(
                    [
                        config_name,
                        uid,
                        user['username'],
                        user['email'],
                        user['extra_details__uid'],
                    ]
                )
        # empty the old dataset so we can set the new headers without an
        # "InvalidDimensions" error
        dataset.wipe()
        dataset.headers = [
            'MassEmailConfig name',
            'MassEmailConfig uid',
            'username',
            'email',
            'uid',
        ]
        dataset._data = reformatted


class MassEmailConfigRecipientsResource(resources.ModelResource):
    recipients = fields.Field(dehydrate_method='get_recipients')

    class Meta:
        model = MassEmailConfig
        fields = (
            'name',
            'uid',
            'recipients',
        )

    def get_recipients(self, email_config):
        thirty_days_ago = timezone.now() - timedelta(days=30)
        records = (
            MassEmailRecord.objects.filter(
                email_job__email_config=email_config, date_created__gt=thirty_days_ago
            )
            .exclude(status=EmailStatus.ENQUEUED)
            .values(
                'email_job__pk',
                'email_job__date_created',
                'date_created',
                'date_modified',
                'user__username',
                'user__email',
                'user__extra_details__uid',
                'status',
            )
        )
        return list(records)

    def after_export(self, queryset, dataset, **kwargs):
        # change from 1 row per config to 1 row per record
        super().after_export(queryset, dataset, **kwargs)
        preformatted = dataset._data
        reformatted = []
        for [config_name, uid, records] in preformatted:
            for record in records:
                reformatted.append(
                    [
                        config_name,
                        uid,
                        record['email_job__pk'],
                        # xslx exports don't allow raw dates with timezones,
                        # so convert to string
                        record['email_job__date_created'].isoformat(),
                        record['date_created'].isoformat(),
                        record['date_modified'].isoformat(),
                        record['user__username'],
                        record['user__email'],
                        record['user__extra_details__uid'],
                        record['status'],
                    ]
                )
        # empty the old dataset so we can set the new headers without an
        # "InvalidDimensions" error
        dataset.wipe()
        dataset.headers = [
            'MassEmailConfig name',
            'MassEmailConfig uid',
            'MassEmailJob id',
            'MassEmailJob created',
            'MassEmailRecord created',
            'MassEmailRecord last updated',
            'username',
            'email',
            'uid',
            'status',
        ]
        dataset._data = reformatted


class MassEmailQueryParam(models.Model):
    email_config = models.ForeignKey(
        MassEmailConfig, on_delete=models.CASCADE, related_name='parameters'
    )
    name = models.CharField()
    value = models.CharField()


class MassEmailJob(AbstractTimeStampedModel):
    email_config = models.ForeignKey(
        MassEmailConfig, on_delete=models.PROTECT, related_name='jobs'
    )
    uid = KpiUidField(uid_prefix='mej')

    def __str__(self):
        return f'{self.email_config} started at {self.date_created.isoformat()}'


class MassEmailRecord(AbstractTimeStampedModel):
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    email_job = models.ForeignKey(
        MassEmailJob, on_delete=models.PROTECT, related_name='records'
    )
    status = models.CharField(choices=EmailStatus, null=True, blank=True)
    uid = KpiUidField(uid_prefix='mer')

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['email_job', 'user'], name='unique_user_per_email_job'
            )
        ]

    def __str__(self):
        return f'{self.email_job.email_config} send to {self.user.username}'

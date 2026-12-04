from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('organizations', '0011_emptyorganization'),
    ]

    operations = [
        migrations.CreateModel(
            name='OrganizationUsageLimit',
            fields=[
                (
                    'id',
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                (
                    'submission_limit',
                    models.PositiveBigIntegerField(
                        blank=True,
                        null=True,
                        help_text=(
                            'Maximum submissions in the current period. '
                            'Blank means unlimited.'
                        ),
                    ),
                ),
                (
                    'storage_bytes_limit',
                    models.PositiveBigIntegerField(
                        blank=True,
                        null=True,
                        help_text=(
                            'Maximum stored attachment bytes. Blank means unlimited.'
                        ),
                    ),
                ),
                (
                    'mt_characters_limit',
                    models.PositiveBigIntegerField(
                        blank=True,
                        null=True,
                        help_text=(
                            'Maximum translation characters in the current period. '
                            'Blank means unlimited.'
                        ),
                    ),
                ),
                (
                    'asr_seconds_limit',
                    models.PositiveBigIntegerField(
                        blank=True,
                        null=True,
                        help_text=(
                            'Maximum transcription seconds in the current period. '
                            'Blank means unlimited.'
                        ),
                    ),
                ),
                (
                    'llm_requests_limit',
                    models.PositiveBigIntegerField(
                        blank=True,
                        null=True,
                        help_text=(
                            'Maximum LLM requests in the current period. '
                            'Blank means unlimited.'
                        ),
                    ),
                ),
                (
                    'log_lookback_days_limit',
                    models.PositiveIntegerField(
                        blank=True,
                        null=True,
                        help_text=(
                            'Days of project history and access logs to keep visible. '
                            'Blank keeps the server default.'
                        ),
                    ),
                ),
                (
                    'organization',
                    models.OneToOneField(
                        on_delete=models.deletion.CASCADE,
                        related_name='usage_limit',
                        to='organizations.organization',
                    ),
                ),
            ],
            options={
                'verbose_name': 'organization usage limit',
                'verbose_name_plural': 'organization usage limits',
            },
        ),
    ]

from django.conf import settings
from django.db import models

from kpi.models.abstract_models import AbstractTimeStampedModel


class UserDisplaySettings(AbstractTimeStampedModel):
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    display_type = models.CharField(
        max_length=60,
        db_index=True,
    )
    display_settings = models.JSONField(default=dict)

    class Meta:
        unique_together = ('user', 'display_type')

from django.conf import settings
from django.db import models

from kpi.models.abstract_models import AbstractTimeStampedModel


class ViewType(models.TextChoices):
    DATA_TABLE = 'data-table'


class UserViewSettings(AbstractTimeStampedModel):
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    view_type = models.CharField(
        max_length=60,
        choices=ViewType.choices,
        db_index=True,
    )
    view_settings = models.JSONField(default=dict)

    class Meta:
        unique_together = ('user', 'view_type')

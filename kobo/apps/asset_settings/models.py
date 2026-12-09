from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models

from kpi.models import Asset
from kpi.models.abstract_models import AbstractTimeStampedModel


class UserAssetSettings(AbstractTimeStampedModel):
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE)
    display_type = models.CharField(
        max_length=60,
        db_index=True,
        # since these are used in a url path, restrict to alphanumeric and dashes
        validators=[
            RegexValidator(
                regex=r'^[A-Za-z0-9_-]+$',
            )
        ],
    )
    settings = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ('user', 'asset', 'display_type')

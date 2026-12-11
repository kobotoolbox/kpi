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
        # since these are used in a url path, no backslashes allowed
        validators=[
            RegexValidator(
                regex=r'^[^/]+$',
            )
        ],
    )
    settings = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'asset', 'display_type'),
                name='unique_user_asset_display_type',
            )
        ]

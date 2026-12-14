from django.urls import path

from kobo.apps.asset_settings.views import UserAssetSettingsView

urlpatterns = [
    path(
        '<str:uid_asset>/<str:display_type>/',
        UserAssetSettingsView.as_view({'put': 'update', 'get': 'retrieve'}),
        name='assetsettings-detail',
    ),
]

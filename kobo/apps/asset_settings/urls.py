from django.urls import path

from kobo.apps.asset_settings.views import UserAssetSettingsView

urlpatterns = [
    path(
        '<str:uid_asset>/',
        UserAssetSettingsView.as_view({'post': 'create'}),
        name='assetsettings-list',
    ),
    path(
        '<str:uid_asset>/<str:display_type>/',
        UserAssetSettingsView.as_view(
            {'get': 'retrieve', 'patch': 'partial_update', 'delete': 'destroy'}
        ),
        name='assetsettings-detail',
    ),
]

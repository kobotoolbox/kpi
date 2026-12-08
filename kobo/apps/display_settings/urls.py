from django.urls import path

from kobo.apps.display_settings.views import UserDisplaySettingsView

urlpatterns = [
    path(
        '',
        UserDisplaySettingsView.as_view({'post': 'create'}),
        name='displaysettings-list',
    ),
    path(
        '<str:display_type>/',
        UserDisplaySettingsView.as_view(
            {'get': 'retrieve', 'patch': 'partial_update', 'delete': 'destroy'}
        ),
        name='displaysettings-detail',
    ),
]

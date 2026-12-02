from django.urls import path

from kobo.apps.view_settings.views import UserViewSettingsView

urlpatterns = [
    path(
        '<str:view_type>/',
        UserViewSettingsView.as_view({'get': 'retrieve'}),
        name='view-settings-detail',
    ),
]

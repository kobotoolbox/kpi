from django.apps import AppConfig


class MainConfig(AppConfig):
    name = 'kobo.apps.openrosa.apps.main'

    def ready(self):
        super().ready()

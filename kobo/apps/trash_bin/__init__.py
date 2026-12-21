from django.apps import AppConfig


class TrashBinAppConfig(AppConfig):
    name = 'kobo.apps.trash_bin'
    verbose_name = 'Trash bin'

    def ready(self):
        # Makes sure all signal handlers are connected
        # Uncomment the lines below if you need signals
        # from kobo.apps.trash_bin import signals

        # The purgers register themselves on their trash models. Once all the
        # models are loaded: the trash models are loaded with `kpi.models` and avoid a
        # ton of circular imports.
        from .purgers import account, attachment, project  # noqa: F401

        super().ready()

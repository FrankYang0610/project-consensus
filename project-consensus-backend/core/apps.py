from django.apps import AppConfig
from django.db.models.signals import pre_migrate


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'

    def ready(self):
        from . import checks  # noqa: F401
        from .catalog_sync import check_pending_catalog_seeds

        pre_migrate.connect(check_pending_catalog_seeds, sender=self)

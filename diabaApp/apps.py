import sys
from django.apps import AppConfig


class DiabaappConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'diabaApp'

    def ready(self):
        import diabaApp.signals
        skip_cmds = {"makemigrations", "migrate", "collectstatic", "build_semantic_index", "shell"}
        if not any(cmd in sys.argv for cmd in skip_cmds):
            from diabaApp.services.semantic_search_service import warmup_semantic_search_async
            warmup_semantic_search_async()

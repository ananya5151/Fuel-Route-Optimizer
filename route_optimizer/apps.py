from django.apps import AppConfig


class RouteOptimizerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "route_optimizer"

    def ready(self):
        # Lazy-loaded; the station index builds on first request, not at import time,
        # so management commands like `migrate` and `test` don't pay the load cost.
        pass

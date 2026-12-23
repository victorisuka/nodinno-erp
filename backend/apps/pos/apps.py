from django.apps import AppConfig


class PosConfig(AppConfig):
    name = "apps.pos"
    label = "pos"

    def ready(self):
        from apps.socle.services import cash

        from .services import reports, shifts

        for hooks, handler in (
            (cash.CLOSING_CHECKS, shifts.check_closing),
            (cash.VALIDATION_HANDLERS, reports.freeze),
        ):
            if handler not in hooks:
                hooks.append(handler)

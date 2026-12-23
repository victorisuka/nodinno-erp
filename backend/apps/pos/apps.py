from django.apps import AppConfig


class PosConfig(AppConfig):
    name = "apps.pos"
    label = "pos"

    def ready(self):
        from apps.socle.services import cash, customers

        from .services import reports, reservations, shifts, sync

        for hooks, handler in (
            (cash.CLOSING_CHECKS, sync.check_closing),
            (cash.CLOSING_CHECKS, shifts.check_closing),
            (cash.VALIDATION_HANDLERS, reports.freeze),
            (customers.MERGE_HANDLERS, reservations.merged),
            (customers.ANONYMISATION_BLOCKERS, reservations.anonymisation_blockers),
            (customers.ANONYMISATION_HANDLERS, reservations.anonymised),
        ):
            if handler not in hooks:
                hooks.append(handler)

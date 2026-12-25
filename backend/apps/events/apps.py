from django.apps import AppConfig


class EventsConfig(AppConfig):
    name = "apps.events"
    label = "events"

    def ready(self):
        from apps.socle.services import customers

        from .services import bookings

        for hooks, handler in (
            (customers.MERGE_HANDLERS, bookings.customer_merged),
            (customers.ANONYMISATION_BLOCKERS, bookings.anonymisation_blockers),
            (customers.ANONYMISATION_HANDLERS, bookings.customer_anonymised),
        ):
            if handler not in hooks:
                hooks.append(handler)

from django.apps import AppConfig


class PosConfig(AppConfig):
    name = "apps.pos"
    label = "pos"

    def ready(self):
        from apps.inventory.services import items, warehouses
        from apps.socle.services import cash, customers

        from .services import recipes, reports, reservations, shifts, sync

        for hooks, handler in (
            (items.USES, recipes.item_uses),
            (warehouses.USES, recipes.place_uses),
            (cash.CLOSING_CHECKS, sync.check_closing),
            (cash.CLOSING_CHECKS, shifts.check_closing),
            (cash.VALIDATION_HANDLERS, reports.freeze),
            (customers.MERGE_HANDLERS, reservations.merged),
            (customers.ANONYMISATION_BLOCKERS, reservations.anonymisation_blockers),
            (customers.ANONYMISATION_HANDLERS, reservations.anonymised),
        ):
            if handler not in hooks:
                hooks.append(handler)

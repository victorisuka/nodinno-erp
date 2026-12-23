from django.apps import AppConfig


class PurchasingConfig(AppConfig):
    name = "apps.purchasing"
    label = "purchasing"

    def ready(self):
        from apps.inventory.services import items, warehouses

        from .services import orders, suppliers, supplies

        for hooks, handler in (
            (items.UNIT_USES, supplies.unit_uses),
            (items.UNIT_USES, orders.unit_uses),
            (warehouses.USES, orders.place_uses),
            (suppliers.MERGE_HANDLERS, orders.merged),
        ):
            if handler not in hooks:
                hooks.append(handler)

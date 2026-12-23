from django.apps import AppConfig


class PurchasingConfig(AppConfig):
    name = "apps.purchasing"
    label = "purchasing"

    def ready(self):
        from apps.inventory.services import items, warehouses

        from .services import (
            credit_notes,
            invoices,
            orders,
            receipts,
            requests,
            returns,
            suppliers,
            supplies,
        )

        for hooks, handler in (
            (items.UNIT_USES, supplies.unit_uses),
            (items.UNIT_USES, orders.unit_uses),
            (items.UNIT_USES, requests.unit_uses),
            (warehouses.USES, orders.place_uses),
            (warehouses.USES, receipts.place_uses),
            (warehouses.USES, returns.place_uses),
            (suppliers.MERGE_HANDLERS, orders.merged),
            (suppliers.MERGE_HANDLERS, invoices.merged),
            (suppliers.MERGE_HANDLERS, credit_notes.merged),
        ):
            if handler not in hooks:
                hooks.append(handler)

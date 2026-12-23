from django.apps import AppConfig


class PurchasingConfig(AppConfig):
    name = "apps.purchasing"
    label = "purchasing"

    def ready(self):
        from apps.inventory.services import items

        from .services import supplies

        if supplies.unit_uses not in items.UNIT_USES:
            items.UNIT_USES.append(supplies.unit_uses)

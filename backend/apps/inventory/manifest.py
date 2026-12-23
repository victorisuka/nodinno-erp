"""Manifeste du stock (cahier des charges, section 7.1).

`stock_movement.create` et `stock_count.validate` étaient publiés avant le module et le restent
(RG-PER-03) ; le second valide les écarts d'un inventaire physique.
"""

from apps.core.manifest import (
    BAR,
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    HOTEL,
    ORGANISATION_LEVEL,
    RESTAURANT,
    Manifest,
    Menu,
    Setting,
    declare,
)

INVENTORY = "inventory"


def initialise(establishment_id):
    from .services import warehouses

    warehouses.defaults(establishment_id)


def discard(establishment_id):
    from .services import warehouses

    warehouses.discard(establishment_id)


MANIFEST = Manifest(
    code=INVENTORY,
    name="Stock",
    version="0.1.0",
    optional=("accounting",),
    suggested_for=(HOTEL, RESTAURANT, BAR),
    permissions=(
        *declare(INVENTORY, ESTABLISHMENT, "stock_movement", "create"),
        *declare(INVENTORY, ESTABLISHMENT, "stock_count", "validate"),
        *declare(INVENTORY, ESTABLISHMENT, "stock_item", "view edit"),
        *declare(INVENTORY, ESTABLISHMENT, "warehouse", "manage"),
        *declare(INVENTORY, ESTABLISHMENT, "stock_report", "view"),
    ),
    menus=(
        Menu("menu.inventory.items", "/stock", "stock_item.view", 10),
        Menu("menu.inventory.movements", "/mouvements-stock", "stock_item.view", 11),
        Menu("menu.inventory.counts", "/inventaires", "stock_item.view", 12),
        Menu("menu.inventory.expiries", "/peremptions", "stock_item.view", 13),
        Menu("menu.inventory.reports", "/rapports-de-stock", "stock_report.view", 14),
        Menu("menu.inventory.warehouses", "/depots", "warehouse.manage", 50),
    ),
    settings=(
        # RG-INV-01 : le stock ne passe sous zéro que si l'établissement l'autorise.
        Setting(
            "inventory.allow_negative",
            INVENTORY,
            "settings.inventoryAllowNegative",
            "boolean",
            False,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
        ),
        # EF-INV-07 : jours d'avance de l'alerte, sauf délai propre à l'article.
        Setting(
            "inventory.expiry_alert_days",
            INVENTORY,
            "settings.inventoryExpiryAlertDays",
            "integer",
            7,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=365,
        ),
    ),
    initialise=initialise,
    discard=discard,
)

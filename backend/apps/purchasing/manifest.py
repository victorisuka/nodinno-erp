"""Manifeste des achats (spécifications du module Achats, sections 1, 13 et 16).

`purchase_order.view`, `create` et `approve` étaient publiés avant le module et le restent
(RG-PER-03).
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    RESTAURANT,
    ApprovalKind,
    Manifest,
    Menu,
    SequenceType,
    Setting,
    declare,
)

PURCHASING = "purchasing"
BANK = ("view_bank", "edit_bank", "approve_bank")


def initialise(establishment_id):
    from .services import lists

    lists.defaults()
    lists.departments(establishment_id)


def discard(establishment_id):
    from .services import lists

    lists.discard(establishment_id)


def blockers(establishment_id):
    """Une commande en approbation ou pas encore soldée empêche la désactivation."""
    from .services import orders

    return orders.pending(establishment_id)


def decided(approval):
    from .services import orders

    orders.decided(approval)


LEVELS = (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL)

MANIFEST = Manifest(
    code=PURCHASING,
    name="Achats",
    version="0.1.0",
    requires=("inventory",),
    optional=("accounting",),
    suggested_for=(RESTAURANT,),
    # Le Socle (devises, taxes, modèles de documents) s'ouvre avec les achats, même seuls.
    bills=True,
    permissions=(
        *declare(
            PURCHASING, ESTABLISHMENT, "purchase_order", "view create approve", (), ("approve",)
        ),
        # Lot A-L3 : la commande après sa création.
        *declare(PURCHASING, ESTABLISHMENT, "purchase_order", "edit cancel send close"),
        *declare(
            PURCHASING,
            ESTABLISHMENT,
            "supplier",
            "view create edit block archive merge view_bank edit_bank approve_bank",
            BANK,
        ),
        *declare(PURCHASING, ESTABLISHMENT, "supplier_price", "view edit"),
        *declare(PURCHASING, ESTABLISHMENT, "purchase_config", "manage", ("manage",)),
    ),
    settings=(
        # Hausse par rapport au dernier achat qui se signale à l'acheteur et à l'approbateur.
        Setting(
            "purchasing.price_alert_percent",
            PURCHASING,
            "settings.priceAlertPercent",
            "integer",
            10,
            LEVELS,
            minimum=0,
            maximum=1000,
        ),
        # Commandes au même fournisseur regardées ensemble (RG-APP-05).
        Setting(
            "purchasing.split_window_days",
            PURCHASING,
            "settings.splitWindowDays",
            "integer",
            7,
            LEVELS,
            minimum=0,
            maximum=90,
        ),
    ),
    # Pas une pièce fiscale : un trou est permis (RG-BCO-02).
    sequences=(
        SequenceType(
            "purchase_order", PURCHASING, "sequences.purchaseOrder", "BC-{ETB}-{YYYY}-{N}", 6
        ),
    ),
    menus=(
        Menu("menu.purchasing.orders", "/commandes-achat", "purchase_order.view", 9),
        Menu("menu.purchasing.suppliers", "/fournisseurs", "supplier.view", 10),
        Menu("menu.purchasing.items", "/prix-fournisseurs", "supplier_price.view", 11),
        Menu("menu.approvals.inbox", "/a-approuver", "purchase_order.approve", 12),
        Menu("menu.approvals.circuits", "/circuits-approbation", "purchase_config.manage", 49),
        Menu("menu.purchasing.config", "/reglages-achats", "purchase_config.manage", 50),
    ),
    approvals=(
        ApprovalKind(
            "purchase_order",
            PURCHASING,
            "approvals.kinds.purchase_order",
            "purchase_order.approve",
            "purchase_config.manage",
            route="/commandes-achat",
            decided=decided,
        ),
    ),
    initialise=initialise,
    discard=discard,
    blockers=blockers,
)

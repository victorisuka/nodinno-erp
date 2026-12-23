"""Manifeste des achats (spécifications du module Achats, sections 1, 13 et 16).

`purchase_order.view`, `create` et `approve` étaient publiés avant le module et le restent
(RG-PER-03) ; les commandes elles-mêmes arrivent avec le lot A-L3.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    RESTAURANT,
    ApprovalKind,
    Manifest,
    Menu,
    declare,
)

PURCHASING = "purchasing"
BANK = ("view_bank", "edit_bank", "approve_bank")


def initialise(establishment_id):
    from .services import lists

    lists.defaults()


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
    menus=(
        Menu("menu.purchasing.suppliers", "/fournisseurs", "supplier.view", 10),
        Menu("menu.purchasing.items", "/prix-fournisseurs", "supplier_price.view", 11),
        Menu("menu.approvals.inbox", "/a-approuver", "purchase_order.approve", 12),
        Menu("menu.approvals.circuits", "/circuits-approbation", "purchase_config.manage", 49),
        Menu("menu.purchasing.config", "/reglages-achats", "purchase_config.manage", 50),
    ),
    # `route` et `decided` arrivent avec les commandes (A-L3).
    approvals=(
        ApprovalKind(
            "purchase_order",
            PURCHASING,
            "approvals.kinds.purchase_order",
            "purchase_order.approve",
            "purchase_config.manage",
        ),
    ),
    initialise=initialise,
)

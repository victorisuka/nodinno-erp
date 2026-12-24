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
    Subscription,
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
    """Une commande pas encore soldée, un retour à valider ou une facture à contrôler empêche la
    désactivation (11.3)."""
    from .services import invoices, orders, returns

    return [
        *orders.pending(establishment_id),
        *returns.pending(establishment_id),
        *invoices.pending(establishment_id),
    ]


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
        # Lot A-L9 : acheter, recevoir et payer d'un seul geste, dans la limite du plafond.
        *declare(PURCHASING, ESTABLISHMENT, "purchase_order", "buy_direct", ("buy_direct",)),
        *declare(
            PURCHASING,
            ESTABLISHMENT,
            "supplier",
            "view create edit block archive merge view_bank edit_bank approve_bank",
            BANK,
        ),
        *declare(PURCHASING, ESTABLISHMENT, "supplier_price", "view edit"),
        *declare(PURCHASING, ESTABLISHMENT, "purchase_config", "manage", ("manage",)),
        # Lot A-L4. `exceed` : accepter plus que la commande et sa tolérance.
        *declare(
            PURCHASING,
            ESTABLISHMENT,
            "goods_receipt",
            "view create reverse exceed",
            ("reverse", "exceed"),
        ),
        # Lot A-L6 : la demande d'un service et sa validation, sans montant à plafonner.
        *declare(PURCHASING, ESTABLISHMENT, "purchase_request", "view create cancel approve"),
        # Lot A-L7 : factures reçues. `accept_variance` : accepter un écart, avec plafond.
        *declare(
            PURCHASING,
            ESTABLISHMENT,
            "supplier_invoice",
            "view create approve accept_variance",
            ("accept_variance",),
            ("accept_variance",),
        ),
        # Lot A-L8 : marchandise rendue. Un avoir reçu suit les droits des factures.
        *declare(PURCHASING, ESTABLISHMENT, "supplier_return", "view create"),
        # Lot A-L5 : montants, prix et fournisseurs comparés.
        *declare(PURCHASING, ESTABLISHMENT, "purchase_report", "view"),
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
        # Surplus accepté sans autre accord (RG-PUR-03). Zéro : à fixer avec l'établissement.
        Setting(
            "purchasing.receipt_tolerance_percent",
            PURCHASING,
            "settings.receiptTolerancePercent",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=100,
        ),
        Setting(
            "purchasing.receipt_weighed_tolerance_percent",
            PURCHASING,
            "settings.receiptWeighedTolerancePercent",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=100,
        ),
        # La quantité commandée reste cachée jusqu'à la validation (7.2).
        Setting(
            "purchasing.blind_receipt",
            PURCHASING,
            "settings.blindReceipt",
            "boolean",
            False,
            LEVELS,
        ),
        Setting(
            "purchasing.receipt_temperature",
            PURCHASING,
            "settings.receiptTemperature",
            "boolean",
            False,
            LEVELS,
        ),
        # Faux : l'acheteur ne reçoit pas sa propre commande (RG-REC-07).
        Setting(
            "purchasing.buyer_may_receive",
            PURCHASING,
            "settings.buyerMayReceive",
            "boolean",
            True,
            LEVELS,
        ),
        # Montant le plus haut d'un achat direct, dans la devise de l'établissement. Zéro : fermé.
        Setting(
            "purchasing.direct_purchase_limit",
            PURCHASING,
            "settings.directPurchaseLimit",
            "integer",
            0,
            (ESTABLISHMENT_LEVEL,),
            minimum=0,
            maximum=1_000_000_000,
        ),
        # Vrai : une commande ne reprend que des demandes validées (section 4).
        Setting(
            "purchasing.request_required",
            PURCHASING,
            "settings.requestRequired",
            "boolean",
            False,
            (ESTABLISHMENT_LEVEL,),
        ),
        # Un écart de prix passe sous le pourcentage ET sous le montant (RG-FFO-06). Montant dans
        # la devise de l'établissement ; zéro, à fixer : tout écart demande un accord.
        Setting(
            "purchasing.invoice_tolerance_percent",
            PURCHASING,
            "settings.invoiceTolerancePercent",
            "integer",
            2,
            LEVELS,
            minimum=0,
            maximum=100,
        ),
        Setting(
            "purchasing.invoice_tolerance_amount",
            PURCHASING,
            "settings.invoiceToleranceAmount",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=1_000_000_000,
        ),
        Setting(
            "purchasing.invoice_auto_approve",
            PURCHASING,
            "settings.invoiceAutoApprove",
            "boolean",
            False,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL),
        ),
    ),
    # Pas une pièce fiscale : un trou est permis (RG-BCO-02).
    sequences=(
        SequenceType(
            "purchase_request", PURCHASING, "sequences.purchaseRequest", "DA-{ETB}-{YYYY}-{N}", 6
        ),
        SequenceType(
            "purchase_order", PURCHASING, "sequences.purchaseOrder", "BC-{ETB}-{YYYY}-{N}", 6
        ),
        SequenceType(
            "goods_receipt", PURCHASING, "sequences.goodsReceipt", "BR-{ETB}-{YYYY}-{N}", 6
        ),
        SequenceType(
            "supplier_return", PURCHASING, "sequences.supplierReturn", "RF-{ETB}-{YYYY}-{N}", 6
        ),
    ),
    menus=(
        Menu("menu.purchasing.board", "/suivi-achats", "purchase_order.view", 8),
        Menu("menu.purchasing.requests", "/demandes-achat", "purchase_request.view", 8),
        Menu("menu.purchasing.orders", "/commandes-achat", "purchase_order.view", 9),
        Menu("menu.purchasing.receipts", "/receptions", "goods_receipt.view", 10),
        Menu("menu.purchasing.invoices", "/factures-fournisseurs", "supplier_invoice.view", 10),
        Menu("menu.purchasing.returns", "/retours-fournisseurs", "supplier_return.view", 10),
        Menu("menu.purchasing.suppliers", "/fournisseurs", "supplier.view", 10),
        Menu("menu.purchasing.items", "/prix-fournisseurs", "supplier_price.view", 11),
        Menu("menu.approvals.inbox", "/a-approuver", "purchase_order.approve", 12),
        Menu("menu.purchasing.reports", "/rapports-achats", "purchase_report.view", 13),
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
    # Règlements confirmés, ou annulés, par la comptabilité (Comptabilité, 8.4).
    subscriptions=tuple(
        Subscription(event, "purchasing", "apps.purchasing.services.settlement:on_paid")
        for event in ("accounting.supplier_invoice_paid", "accounting.supplier_payment_reversed")
    ),
    initialise=initialise,
    discard=discard,
    blockers=blockers,
)

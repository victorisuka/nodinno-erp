"""Manifeste de la blanchisserie (spécifications Maintenance, Blanchisserie et Événements, 6 et 7).

Le linge de l'hôtel, ses mouvements, ses inventaires, ses lavages et leurs produits ; les tickets du
linge des clients ; les uniformes du personnel.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    HOTEL,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    Manifest,
    Menu,
    SequenceType,
    Setting,
    Subscription,
    declare,
)

LAUNDRY = "laundry"
LEVELS = (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL)


def initialise(establishment_id):
    from .services import places

    places.defaults(establishment_id)


def discard(establishment_id):
    from .services import places

    places.discard(establishment_id)


def blockers(establishment_id):
    """Un inventaire ouvert, un rebut à approuver, un lot parti ou un ticket non remis empêchent la
    désactivation (11.3)."""
    from .services import batches, counts, discards, tickets

    return [
        *counts.pending(establishment_id),
        *discards.pending(establishment_id),
        *batches.pending(establishment_id),
        *tickets.pending(establishment_id),
    ]


MANIFEST = Manifest(
    code=LAUNDRY,
    name="Blanchisserie",
    version="0.1.0",
    optional=("pms", "inventory", "purchasing"),
    suggested_for=(HOTEL,),
    bills=True,
    permissions=(
        *declare(LAUNDRY, ESTABLISHMENT, "linen", "view move count"),
        # Faire sortir du linge du total, ou accepter un écart d'inventaire.
        *declare(
            LAUNDRY,
            ESTABLISHMENT,
            "linen",
            "discard approve_count",
            ("discard", "approve_count"),
        ),
        # Préparer, envoyer, recevoir et clore un lot ; rapprocher la facture du prestataire.
        *declare(LAUNDRY, ESTABLISHMENT, "laundry_batch", "manage bill"),
        # Recevoir le linge d'un client, le traiter, le facturer et le rendre.
        *declare(LAUNDRY, ESTABLISHMENT, "laundry_ticket", "view create hand_over"),
        # Corriger un ticket confirmé, l'annuler, accorder une réduction.
        *declare(LAUNDRY, ESTABLISHMENT, "laundry_ticket", "adjust", ("adjust",)),
        *declare(LAUNDRY, ESTABLISHMENT, "laundry_config", "manage"),
    ),
    menus=(
        Menu("menu.laundry.board", "/linge", "linen.view", 40),
        Menu("menu.laundry.movements", "/linge/mouvements", "linen.view", 41),
        Menu("menu.laundry.batches", "/linge/lots", "linen.view", 42),
        Menu("menu.laundry.counts", "/linge/inventaires", "linen.view", 43),
        Menu("menu.laundry.billing", "/linge/factures", "laundry_batch.bill", 44),
        Menu("menu.laundry.tickets", "/linge/tickets", "laundry_ticket.view", 45),
        Menu("menu.laundry.uniforms", "/linge/uniformes", "linen.move", 46),
        Menu("menu.laundry.reports", "/linge/rapports", "linen.view", 47),
        Menu("menu.laundry.articles", "/linge/tarif", "laundry_config.manage", 62),
        Menu("menu.laundry.config", "/reglages-linge", "laundry_config.manage", 61),
    ),
    settings=(
        # Un jeu en service, un en lavage, un en réserve (6.1).
        Setting(
            "laundry.linen_sets",
            LAUNDRY,
            "settings.laundryLinenSets",
            "integer",
            3,
            LEVELS,
            minimum=1,
            maximum=10,
        ),
        # « Non » par défaut dans les spécifications (16.2).
        Setting(
            "laundry.auto_after_housekeeping",
            LAUNDRY,
            "settings.laundryAutoAfterHousekeeping",
            "boolean",
            False,
            LEVELS,
        ),
        # « À fixer » dans les spécifications : zéro, donc chaque sortie se fait approuver.
        Setting(
            "laundry.approval_pieces",
            LAUNDRY,
            "settings.laundryApprovalPieces",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=10_000,
        ),
        # Les spécifications n'en donnent pas : zéro, donc le taux se lit sans alerte.
        Setting(
            "laundry.loss_alert_percent",
            LAUNDRY,
            "settings.laundryLossAlertPercent",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=100,
        ),
        # Heure limite et supplément proposés par les spécifications (16.2).
        Setting(
            "laundry.cutoff_time",
            LAUNDRY,
            "settings.laundryCutoffTime",
            "text",
            "09:00",
            LEVELS,
            maximum=5,
        ),
        Setting(
            "laundry.express_percent",
            LAUNDRY,
            "settings.laundryExpressPercent",
            "integer",
            50,
            LEVELS,
            minimum=0,
            maximum=500,
        ),
        # Aucun délai donné : zéro, donc l'heure d'un ticket express se saisit.
        Setting(
            "laundry.express_hours",
            LAUNDRY,
            "settings.laundryExpressHours",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=240,
        ),
        # Comme la carte du restaurant : le prix affiché au client contient ses taxes.
        Setting(
            "laundry.prices_include_tax",
            LAUNDRY,
            "settings.laundryPricesIncludeTax",
            "boolean",
            True,
            LEVELS,
        ),
        # « À fixer selon la loi locale » : zéro, donc aucun plafond annoncé sur le ticket.
        Setting(
            "laundry.claim_cap",
            LAUNDRY,
            "settings.laundryClaimCap",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=100_000_000,
        ),
        # RG-BLA-06.
        Setting(
            "laundry.unclaimed_days",
            LAUNDRY,
            "settings.laundryUnclaimedDays",
            "integer",
            30,
            LEVELS,
            minimum=1,
            maximum=365,
        ),
    ),
    sequences=(
        SequenceType("laundry_batch", LAUNDRY, "sequences.laundryBatch", "LV-{ETB}-{YYYY}-{N}", 6),
        SequenceType(
            "laundry_ticket", LAUNDRY, "sequences.laundryTicket", "BL-{ETB}-{YYYY}-{N}", 6
        ),
    ),
    subscriptions=(
        Subscription(
            "stay.closed", "laundry.tickets", "apps.laundry.services.tickets:on_departure"
        ),
        Subscription(
            "housekeeping.finished",
            "laundry.cleaning",
            "apps.laundry.services.cleaning:on_finished",
        ),
    ),
    initialise=initialise,
    discard=discard,
    blockers=blockers,
)

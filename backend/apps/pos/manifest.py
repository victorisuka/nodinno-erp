"""Manifeste du point de vente (spécifications du POS ; décisions V1 à V9 et C1 à C9).

`order.view/create/cancel` et `cash_session.open/close` étaient publiés avant le module et le
restent (RG-PER-03). La caisse se tient avec les droits du Socle, `cash.use` et `cash.validate` :
les deux codes `cash_session.*` n'ont donc aucun effet (décision C6).
"""

from apps.core.manifest import (
    BAR,
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    EVENTS,
    ORGANISATION_LEVEL,
    RESTAURANT,
    Manifest,
    Menu,
    Setting,
    Subscription,
    declare,
)

POS = "pos"


def initialise(establishment_id):
    from .services import stations

    stations.defaults(establishment_id)


def discard(establishment_id):
    from .services import stations

    stations.discard(establishment_id)


def blockers(establishment_id):
    """Une commande ouverte empêche la désactivation (section 14.3)."""
    from .services import orders

    return orders.pending(establishment_id)


MANIFEST = Manifest(
    code=POS,
    name="Point de vente",
    version="0.1.0",
    optional=("pms", "inventory", "events"),
    suggested_for=(RESTAURANT, BAR, EVENTS),
    bills=True,
    permissions=(
        *declare(POS, ESTABLISHMENT, "order", "view create cancel", (), ("cancel",)),
        *declare(POS, ESTABLISHMENT, "cash_session", "open close"),
        # Lot V-L1 : carte, articles épuisés, lieux et terminaux.
        *declare(POS, ESTABLISHMENT, "menu_item", "view edit set_availability"),
        *declare(POS, ESTABLISHMENT, "pos_config", "manage", ("manage",)),
        # Lot V-L2 : commandes des autres serveurs et prix libre (3.2 et RG-CMD-07).
        *declare(POS, ESTABLISHMENT, "order", "view_all set_price", ("set_price",)),
        # Lot V-L3 : écran de préparation.
        *declare(POS, ESTABLISHMENT, "preparation", "execute"),
        # Lot V-L4 : additions, encaissement et remboursement (section 6).
        *declare(POS, ESTABLISHMENT, "bill", "view create settle refund", ("refund",)),
        # Lot V-L5 : fin de service et rapports (section 8).
        *declare(POS, ESTABLISHMENT, "order", "transfer"),
        *declare(POS, ESTABLISHMENT, "pos_report", "view"),
        # Lot V-L6 : chambre du client et repas compris (section 7).
        *declare(POS, ESTABLISHMENT, "bill", "charge_to_room"),
        # Lot EV-L6 : addition au compte d'un événement, ou comprise dans son forfait.
        *declare(POS, ESTABLISHMENT, "bill", "charge_to_event"),
        # Lot V-L7 : remise jusqu'au plafond du rôle, article offert (6.3).
        *declare(
            POS, ESTABLISHMENT, "bill", "discount offer", ("discount", "offer"), ("discount",)
        ),
        # Lot V-L8 : réservations de tables ; passer outre une table prise ou trop petite (4.2).
        *declare(POS, ESTABLISHMENT, "table_reservation", "manage override", ("override",)),
        # Lot V-L9 : décider des conflits au retour du réseau (9.3).
        *declare(POS, ESTABLISHMENT, "sync_conflict", "resolve", ("resolve",)),
        # Lot V-L10 : recettes, coût matière et marge (EF-POS-06 et EF-INV-12).
        *declare(POS, ESTABLISHMENT, "recipe", "view edit"),
    ),
    menus=(
        Menu("menu.pos.floor", "/salle", "order.view", 10),
        Menu("menu.pos.scheduled", "/a-emporter", "order.view", 11),
        Menu("menu.pos.tableReservations", "/reservations-tables", "table_reservation.manage", 13),
        Menu("menu.pos.bills", "/additions", "bill.view", 12),
        Menu("menu.pos.reports", "/rapports-de-vente", "pos_report.view", 30),
        Menu("menu.pos.preparation", "/preparation", "preparation.execute", 15),
        Menu("menu.pos.menu", "/carte", "menu_item.view", 20),
        Menu("menu.pos.availability", "/articles-epuises", "menu_item.set_availability", 21),
        Menu("menu.pos.recipes", "/recettes", "recipe.view", 22),
        Menu("menu.pos.outlets", "/points-de-vente", "pos_config.manage", 50),
        Menu("menu.pos.terminals", "/terminaux", "pos_config.manage", 51),
        Menu("menu.pos.sync", "/synchronisation", "sync_conflict.resolve", 31),
        Menu("menu.pos.device", "/cet-appareil", "order.view", 52),
        Menu("menu.pos.pins", "/codes-pin", "order.view", 53),
    ),
    settings=(
        # 14.2 : le profil de la RDC affiche des prix taxes comprises.
        Setting(
            "pos.prices_include_tax",
            POS,
            "settings.posPricesIncludeTax",
            "boolean",
            True,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
        ),
        # 14.2 : un terminal où un PIN existe se verrouille sans activité.
        Setting(
            "pos.terminal_lock_seconds",
            POS,
            "settings.posTerminalLock",
            "integer",
            60,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=15,
            maximum=3600,
        ),
        # 4.2 : rappel par e-mail avant l'heure réservée ; zéro : aucun.
        Setting(
            "pos.reservation_reminder_hours",
            POS,
            "settings.posReservationReminder",
            "integer",
            3,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=72,
        ),
        # 14.2 : interdit tant que l'établissement ne l'a pas autorisé ; la loi du pays décide.
        Setting(
            "pos.offline_cash",
            POS,
            "settings.posOfflineCash",
            "boolean",
            False,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
        ),
        # RG-HLI-03 : au-delà, le terminal ne fait plus qu'envoyer ce qui attend.
        Setting(
            "pos.offline_max_hours",
            POS,
            "settings.posOfflineMaxHours",
            "integer",
            12,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=1,
            maximum=72,
        ),
    ),
    # Le stock sort après coup : une vente ne dépend jamais de lui (décision V9).
    subscriptions=tuple(
        Subscription(event, "pos.stock", "apps.pos.services.recipes:follow")
        for event in ("order.closed", "order_line.cancelled", "bill.refunded")
    ),
    initialise=initialise,
    discard=discard,
    blockers=blockers,
)

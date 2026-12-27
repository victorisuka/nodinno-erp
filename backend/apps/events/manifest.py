"""Manifeste des événements (spécifications Maintenance, Blanchisserie et Événements, 8 à 10).

Le code `events` et le préfixe d'API sont ceux des spécifications ; les écrans sont sous
`/banquets`, car `/evenements` montre déjà le journal des messages entre modules.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    HOTEL,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    ApprovalKind,
    Manifest,
    Menu,
    SequenceType,
    Setting,
    Subscription,
    declare,
)
from apps.core.manifest import EVENTS as EVENTS_PLACE

EVENTS = "events"


def blockers(establishment_id):
    """Option, événement vendu ou acompte non imputé empêche la désactivation (11.3)."""
    from .services import bookings

    return bookings.pending(establishment_id)


def discount_decided(approval):
    from .services import quotes

    quotes.decided(approval)


LEVELS = (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL)

MANIFEST = Manifest(
    code=EVENTS,
    name="Événements",
    version="0.1.0",
    optional=("pms", "pos"),
    suggested_for=(EVENTS_PLACE, HOTEL),
    bills=True,
    permissions=(
        *declare(EVENTS, ESTABLISHMENT, "event", "view create edit confirm cancel override bill"),
        *declare(EVENTS, ESTABLISHMENT, "event_space", "manage"),
        # Le plafond d'une remise est un montant, comme celui des circuits d'approbation.
        *declare(
            EVENTS,
            ESTABLISHMENT,
            "event_quote",
            "create send discount view_margin",
            (),
            ("discount",),
        ),
        *declare(EVENTS, ESTABLISHMENT, "event_config", "manage"),
        # Lire sa partie de la fiche ; la préparer et la diffuser ; conduire le jour J.
        *declare(EVENTS, ESTABLISHMENT, "event_sheet", "view edit execute"),
        *declare(EVENTS, ESTABLISHMENT, "event_report", "view"),
    ),
    menus=(
        Menu("menu.banquets.calendar", "/banquets", "event.view", 40),
        Menu("menu.banquets.bookings", "/banquets/dossiers", "event.view", 41),
        Menu("menu.banquets.due", "/banquets/echeances", "event.view", 42),
        Menu("menu.banquets.sheets", "/banquets/fiches", "event_sheet.view", 43),
        Menu("menu.banquets.today", "/banquets/jour-j", "event_sheet.execute", 44),
        Menu("menu.banquets.reports", "/banquets/rapports", "event_report.view", 45),
        Menu("menu.banquets.teams", "/banquets/equipes", "event_sheet.edit", 60),
        Menu("menu.banquets.spaces", "/banquets/espaces", "event_space.manage", 61),
        Menu("menu.banquets.offers", "/banquets/offres", "event_config.manage", 62),
        Menu("menu.approvals.inbox", "/a-approuver", "event_quote.discount", 42),
        Menu("menu.approvals.circuits", "/circuits-approbation", "event_config.manage", 63),
    ),
    settings=(
        Setting(
            "events.option_days",
            EVENTS,
            "settings.eventsOptionDays",
            "integer",
            7,
            LEVELS,
            minimum=1,
            maximum=90,
        ),
        Setting(
            "events.quote_days",
            EVENTS,
            "settings.eventsQuoteDays",
            "integer",
            15,
            LEVELS,
            minimum=1,
            maximum=365,
        ),
        Setting(
            "events.guaranteed_days",
            EVENTS,
            "settings.eventsGuaranteedDays",
            "integer",
            7,
            LEVELS,
            minimum=0,
            maximum=90,
        ),
        # Zéro : toute baisse d'un événement confirmé demande un accord (RG-DVS-07).
        Setting(
            "events.decrease_percent",
            EVENTS,
            "settings.eventsDecreasePercent",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=100,
        ),
        # Part de la limite à partir de laquelle le point de vente prévient (10.4).
        Setting(
            "events.tab_warning_percent",
            EVENTS,
            "settings.eventsTabWarningPercent",
            "integer",
            80,
            LEVELS,
            minimum=1,
            maximum=100,
        ),
        # Une allergie est une donnée de santé : son texte s'efface après l'événement (16.5).
        Setting(
            "events.allergy_days",
            EVENTS,
            "settings.eventsAllergyDays",
            "integer",
            30,
            LEVELS,
            minimum=0,
            maximum=365,
        ),
    ),
    sequences=(
        SequenceType("event_booking", EVENTS, "sequences.eventBooking", "EV-{ETB}-{YYYY}-{N}", 5),
    ),
    approvals=(
        ApprovalKind(
            "event_discount",
            EVENTS,
            "approvals.kinds.event_discount",
            "event_quote.discount",
            "event_config.manage",
            route="/banquets/devis",
            decided=discount_decided,
        ),
    ),
    subscriptions=(
        *(
            Subscription(event, "events.deposits", "apps.events.services.deposits:on_payment")
            for event in ("payment.validated", "payment.reversed")
        ),
        # Après la transaction qui confirme ou annule : l'hôtel ne la retient jamais (12.5).
        *(
            Subscription(event, "events.lodging", f"apps.events.services.lodging:{reader}")
            for event, reader in (
                ("events.booking_confirmed", "on_confirmed"),
                ("events.booking_cancelled", "on_cancelled"),
                ("reservation_group.released", "on_released"),
            )
        ),
    ),
    blockers=blockers,
)

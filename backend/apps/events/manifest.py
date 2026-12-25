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
    Manifest,
    Menu,
    SequenceType,
    Setting,
    declare,
)
from apps.core.manifest import EVENTS as EVENTS_PLACE

EVENTS = "events"


def blockers(establishment_id):
    """Une option en cours empêche la désactivation (11.3)."""
    from .services import bookings

    return bookings.pending(establishment_id)


MANIFEST = Manifest(
    code=EVENTS,
    name="Événements",
    version="0.1.0",
    optional=("pms", "pos"),
    suggested_for=(EVENTS_PLACE, HOTEL),
    bills=True,
    permissions=(
        *declare(EVENTS, ESTABLISHMENT, "event", "view create edit"),
        *declare(EVENTS, ESTABLISHMENT, "event_space", "manage"),
    ),
    menus=(
        Menu("menu.banquets.calendar", "/banquets", "event.view", 40),
        Menu("menu.banquets.bookings", "/banquets/dossiers", "event.view", 41),
        Menu("menu.banquets.spaces", "/banquets/espaces", "event_space.manage", 61),
    ),
    settings=(
        Setting(
            "events.option_days",
            EVENTS,
            "settings.eventsOptionDays",
            "integer",
            7,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=1,
            maximum=90,
        ),
    ),
    sequences=(
        SequenceType("event_booking", EVENTS, "sequences.eventBooking", "EV-{ETB}-{YYYY}-{N}", 5),
    ),
    blockers=blockers,
)

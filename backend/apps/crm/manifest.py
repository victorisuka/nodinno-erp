"""Manifeste de la relation client (spécifications du CRM).

Le module rattache au client du Socle ce que l'hôtel sait de lui et ce qu'il accepte. Lot CRM-L1 :
les accords de contact, leur journal, la liste d'opposition et le centre de préférences. Lot
CRM-L2 : le profil, l'historique lu dans les autres modules, les mesures et le résumé. Lot
CRM-L3 : les préférences, les remarques, l'anniversaire et les demandes du client sur ses données.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    Manifest,
    Menu,
    Setting,
    Subscription,
    declare,
)

CRM = "crm"

READ = {
    "on_reservation": (
        "reservation.created",
        "reservation.modified",
        "reservation.cancelled",
        "reservation.no_show",
        "stay.opened",
        "stay.closed",
    ),
    "on_order": ("order.closed", "bill.room_charge_reversed"),
    "on_booking": (
        "events.booking_confirmed",
        "events.booking_cancelled",
        "events.booking_closed",
    ),
    "on_piece": ("invoice.issued", "credit_note.issued"),
}


def initialise(establishment_id) -> None:
    """Module activé en cours de route : l'histoire d'avant se lit dans les autres modules."""
    from .services import history

    history.start_rebuild(establishment_id)


MANIFEST = Manifest(
    code=CRM,
    name="Relation client",
    version="0.3.0",
    optional=("pms", "pos", "events"),
    permissions=(
        *declare(
            CRM,
            ESTABLISHMENT,
            "customer_profile",
            "view_summary view view_amounts export",
            ("view_amounts", "export"),
        ),
        *declare(CRM, ESTABLISHMENT, "customer_preference", "edit"),
        *declare(CRM, ESTABLISHMENT, "customer_note", "create view_restricted hide"),
        *declare(CRM, ESTABLISHMENT, "contact_consent", "view create"),
        *declare(CRM, ESTABLISHMENT, "crm_config", "manage"),
    ),
    menus=(
        Menu("menu.crm.profiles", "/historique-clients", "customer_profile.view", 49),
        Menu("menu.crm.consents", "/accords", "contact_consent.view", 50),
        Menu("menu.crm.requests", "/demandes-donnees", "customer_profile.export", 51),
        Menu("menu.crm.config", "/reglages-crm", "crm_config.manage", 64),
    ),
    subscriptions=tuple(
        Subscription(event, CRM, f"apps.crm.services.history:{reader}")
        for reader, events in READ.items()
        for event in events
    ),
    initialise=initialise,
    settings=(
        # RG-ACC-07. Un choix de l'organisation : l'accord vaut dans tout le groupe.
        Setting(
            "crm.consent_renewal_months",
            CRM,
            "settings.crmConsentRenewal",
            "integer",
            36,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL),
            minimum=1,
            maximum=120,
        ),
        # RG-PRE-04. Au-delà, sans passage du client, ses remarques s'effacent.
        Setting(
            "crm.note_retention_months",
            CRM,
            "settings.crmNoteRetention",
            "integer",
            36,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL),
            minimum=1,
            maximum=120,
        ),
    ),
)

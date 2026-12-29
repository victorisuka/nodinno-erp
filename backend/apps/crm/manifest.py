"""Manifeste de la relation client (spécifications du CRM).

Le module rattache au client du Socle ce que l'hôtel sait de lui et ce qu'il accepte. Lot CRM-L1 :
les accords de contact, leur journal, la liste d'opposition et le centre de préférences.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    Manifest,
    Menu,
    Setting,
    declare,
)

CRM = "crm"

MANIFEST = Manifest(
    code=CRM,
    name="Relation client",
    version="0.1.0",
    optional=("pms", "pos", "events"),
    permissions=(
        *declare(CRM, ESTABLISHMENT, "contact_consent", "view create"),
        *declare(CRM, ESTABLISHMENT, "crm_config", "manage"),
    ),
    menus=(
        Menu("menu.crm.consents", "/accords", "contact_consent.view", 50),
        Menu("menu.crm.config", "/reglages-crm", "crm_config.manage", 64),
    ),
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
    ),
)

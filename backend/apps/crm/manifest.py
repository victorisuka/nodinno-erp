"""Manifeste de la relation client (spécifications du CRM).

Le module rattache au client du Socle ce que l'hôtel sait de lui et ce qu'il accepte. Lot CRM-L1 :
les accords de contact, leur journal, la liste d'opposition et le centre de préférences. Lot
CRM-L2 : le profil, l'historique lu dans les autres modules, les mesures et le résumé. Lot
CRM-L3 : les préférences, les remarques, l'anniversaire et les demandes du client sur ses données.
Lot CRM-L4 : les réclamations et le tableau de bord. Lot CRM-L5 : les segments de clients. Lot
CRM-L6 : les modèles de messages, les campagnes par e-mail et leurs bilans. Lot CRM-L7 : les
SMS, les messages automatiques, les questionnaires et les avis. Lot CRM-L8 : la fidélité, ses
comptes, ses gains et ses niveaux. Lot CRM-L9 : l'utilisation des points, leur valeur et les
rapports.
"""

from decimal import Decimal

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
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


# Ce qui change les points d'une facture (8.1).
EARN = {
    "on_piece": ("invoice.issued", "credit_note.issued"),
    "on_payment": ("payment.validated", "payment.allocated", "payment.reversed"),
    "on_stay": ("stay.closed",),
}


def initialise(establishment_id) -> None:
    """Module activé en cours de route : l'histoire d'avant se lit dans les autres modules."""
    from .services import history

    history.start_rebuild(establishment_id)


def blockers(establishment_id) -> list[str]:
    """RG-MOD-04 : une réclamation ouverte ou une campagne en route empêche de désactiver (10.2)."""
    from .services import campaigns, complaints, loyalty_program, redemption

    return [
        reason
        for service in (complaints, campaigns, loyalty_program, redemption)
        for reason in service.pending(establishment_id)
    ]


def gesture_decided(approval) -> None:
    from .services import complaints

    complaints.decided(approval)


def campaign_decided(approval) -> None:
    from .services import campaigns

    campaigns.decided(approval)


def points_decided(approval) -> None:
    from .services import loyalty

    loyalty.decided(approval)


def _delay(priority, what, default, maximum) -> Setting:
    """Délai d'une réclamation (9.5) ; chaque établissement choisit les siens."""
    return Setting(
        f"crm.complaint_{priority}_{what}",
        CRM,
        f"settings.crmComplaint.{priority}.{what}",
        "integer",
        default,
        (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
        minimum=1,
        maximum=maximum,
    )


GROUP = (PLATFORM_LEVEL, ORGANISATION_LEVEL)
EVERYWHERE = (*GROUP, ESTABLISHMENT_LEVEL)


def _count(code, label, default, maximum, levels, low=1) -> Setting:
    return Setting(code, CRM, label, "integer", default, levels, minimum=low, maximum=maximum)


MANIFEST = Manifest(
    code=CRM,
    name="Relation client",
    version="0.9.0",
    optional=("pms", "pos", "events", "maintenance"),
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
        # `direct` : répondre aux dossiers réservés et recevoir les escalades.
        *declare(CRM, ESTABLISHMENT, "complaint", "view create handle close direct"),
        # Le plafond est la valeur du geste, dans la devise de l'établissement.
        *declare(CRM, ESTABLISHMENT, "complaint_gesture", "approve", (), ("approve",)),
        # Exporter une liste : une personne désignée, aucun rôle modèle.
        *declare(CRM, ESTABLISHMENT, "segment", "view create export", ("export",)),
        # Le plafond compte des destinataires.
        *declare(CRM, ESTABLISHMENT, "campaign", "view create approve", (), ("approve",)),
        *declare(CRM, ESTABLISHMENT, "campaign_template", "manage"),
        *declare(CRM, ESTABLISHMENT, "guest_review", "view manage"),
        # `approve` : le plafond compte des points.
        *declare(
            CRM,
            ESTABLISHMENT,
            "loyalty_account",
            "view create adjust approve redeem",
            ("adjust",),
            ("approve",),
        ),
        *declare(CRM, ESTABLISHMENT, "loyalty_program", "manage", ("manage",)),
        *declare(CRM, ESTABLISHMENT, "loyalty_value", "view"),
        *declare(CRM, ESTABLISHMENT, "crm_report", "view"),
        *declare(CRM, ESTABLISHMENT, "crm_config", "manage"),
    ),
    menus=(
        Menu("menu.crm.dashboard", "/relation-client", "customer_profile.view", 47),
        Menu("menu.crm.complaints", "/reclamations", "complaint.view", 48),
        Menu("menu.crm.profiles", "/historique-clients", "customer_profile.view", 49),
        Menu("menu.crm.segments", "/segments", "segment.view", 50),
        Menu("menu.crm.campaigns", "/campagnes", "campaign.view", 51),
        Menu("menu.crm.templates", "/modeles-messages", "campaign_template.manage", 52),
        Menu("menu.crm.automations", "/messages-automatiques", "campaign.view", 53),
        Menu("menu.crm.reviews", "/avis", "guest_review.view", 54),
        Menu("menu.crm.loyalty", "/fidelite", "loyalty_account.view", 54),
        Menu("menu.crm.program", "/programme-fidelite", "loyalty_program.manage", 54),
        Menu("menu.crm.consents", "/accords", "contact_consent.view", 55),
        Menu("menu.crm.requests", "/demandes-donnees", "customer_profile.export", 56),
        Menu("menu.crm.reports", "/rapports-crm", "crm_report.view", 57),
        Menu("menu.crm.value", "/valeur-points", "loyalty_value.view", 58),
        Menu("menu.crm.config", "/reglages-crm", "crm_config.manage", 64),
    ),
    sequences=(SequenceType("complaint", CRM, "sequences.complaint", "REC-{ETB}-{YYYY}-{N}", 5),),
    approvals=(
        ApprovalKind(
            "complaint_gesture",
            CRM,
            "approvals.kinds.complaint_gesture",
            "complaint_gesture.approve",
            "crm_config.manage",
            route="/reclamations",
            decided=gesture_decided,
        ),
        ApprovalKind(
            "campaign",
            CRM,
            "approvals.kinds.campaign",
            "campaign.approve",
            "crm_config.manage",
            route="/campagnes",
            counted=True,
            decided=campaign_decided,
        ),
        ApprovalKind(
            "loyalty_adjustment",
            CRM,
            "approvals.kinds.loyalty_adjustment",
            "loyalty_account.approve",
            "crm_config.manage",
            counted=True,
            decided=points_decided,
        ),
    ),
    subscriptions=(
        *(
            Subscription(event, CRM, f"apps.crm.services.history:{reader}")
            for reader, events in READ.items()
            for event in events
        ),
        *(
            Subscription(event, "crm.loyalty", f"apps.crm.services.earnings:{reader}")
            for reader, events in EARN.items()
            for event in events
        ),
        # Un avoir rend les points de la remise qu'il annule.
        Subscription(
            "credit_note.issued", "crm.redemption", "apps.crm.services.redemption:on_credit"
        ),
        Subscription(
            "maintenance.request_resolved",
            "crm.complaints",
            "apps.crm.services.complaints:on_repaired",
        ),
    ),
    initialise=initialise,
    blockers=blockers,
    settings=(
        _delay("critique", "accept_minutes", 10, 1440),
        _delay("critique", "reply_hours", 1, 168),
        _delay("haute", "accept_minutes", 15, 1440),
        _delay("haute", "reply_hours", 2, 168),
        _delay("normale", "accept_minutes", 60, 1440),
        _delay("normale", "reply_hours", 12, 168),
        # Jours ouvrés : samedi et dimanche ne comptent pas.
        _delay("basse", "accept_days", 1, 30),
        _delay("basse", "reply_days", 3, 60),
        # Zéro : tout geste commercial demande un accord.
        Setting(
            "crm.gesture_approval_from",
            CRM,
            "settings.crmGestureApproval",
            "decimal",
            Decimal(0),
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=1_000_000_000,
        ),
        # Loi du numérique, art. 245 : l'analyse d'impact précède le profilage (5.4). C'est
        # l'organisation qui la fait ; elle déclare ici qu'elle est faite.
        Setting(
            "crm.impact_assessment_done",
            CRM,
            "settings.crmImpactAssessment",
            "boolean",
            False,
            (ORGANISATION_LEVEL,),
        ),
        # RG-CAM-05 : tous canaux et tous établissements du groupe.
        _count("crm.solicitation_max", "settings.crmSolicitationMax", 2, 30, GROUP),
        _count("crm.solicitation_days", "settings.crmSolicitationDays", 30, 365, GROUP),
        # 7.3 : heures de l'établissement.
        _count("crm.sending_from_hour", "settings.crmSendingFrom", 8, 23, EVERYWHERE, low=0),
        _count("crm.sending_to_hour", "settings.crmSendingTo", 20, 24, EVERYWHERE),
        # RG-CAM-03 : zéro, toute campagne demande un accord.
        _count("crm.campaign_approval_over", "settings.crmCampaignOver", 200, 10**6, EVERYWHERE, 0),
        # Un SMS porte un nom court et, si un numéro reçoit les réponses, « STOP au … ».
        Setting("crm.sms_sender", CRM, "settings.crmSmsSender", "text", "", EVERYWHERE, maximum=11),
        Setting(
            "crm.sms_stop_number", CRM, "settings.crmSmsStop", "text", "", EVERYWHERE, maximum=20
        ),
        # Prix d'un SMS dans la devise principale. Zéro : inconnu, aucun coût ne s'affiche.
        Setting(
            "crm.sms_price",
            CRM,
            "settings.crmSmsPrice",
            "decimal",
            Decimal(0),
            EVERYWHERE,
            minimum=0,
            maximum=1000,
        ),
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

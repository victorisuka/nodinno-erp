"""Manifeste du PMS, la réception (spécifications du PMS ; décisions B1 à B9).

Les codes publiés dans le catalogue avant la livraison du module sont gardés tels quels
(RG-PER-03) ; les nouveaux suivent la même convention anglaise (décision B1).
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    HOTEL,
    ORGANISATION_LEVEL,
    Manifest,
    Menu,
    SequenceType,
    Setting,
    Subscription,
    declare,
)

PMS = "pms"


def initialise(establishment_id):
    from .services import rooms, tariffs

    rooms.default_amenities()
    tariffs.defaults(establishment_id)


def discard(establishment_id):
    from .services import tariffs

    tariffs.discard(establishment_id)


def blockers(establishment_id):
    """Clients présents et réservations à venir empêchent la désactivation (RG-MOD-04)."""
    from .services import reservations

    return reservations.pending(establishment_id)


MANIFEST = Manifest(
    code=PMS,
    name="Hébergement",
    version="0.1.0",
    optional=("pos", "maintenance"),
    types=(HOTEL,),
    suggested_for=(HOTEL,),
    bills=True,
    permissions=(
        # Publiés avant le module : sens inchangé. `reservation.delete` ne supprime qu'une
        # option jamais confirmée (décision B2).
        *declare(PMS, ESTABLISHMENT, "reservation", "view create edit cancel delete"),
        *declare(PMS, ESTABLISHMENT, "room", "view create edit"),
        *declare(PMS, ESTABLISHMENT, "stay", "check_in check_out"),
        # Lot P-L1 : mise hors service d'une chambre (pms.chambre.bloquer).
        *declare(PMS, ESTABLISHMENT, "room", "block", ("block",)),
        # Lot P-L2 : plans, saisons, grille, suppléments, restrictions (pms.tarif.gerer).
        *declare(PMS, ESTABLISHMENT, "rate", "manage", ("manage",)),
        # Lot P-L3 : dérogation (restriction, pénalité) et sur-réservation contrôlée.
        *declare(PMS, ESTABLISHMENT, "reservation", "override overbook", ("override", "overbook")),
        # Lot P-L6 : folio et départ non soldé (RG-PMS-03).
        *declare(PMS, ESTABLISHMENT, "folio", "view post transfer"),
        *declare(PMS, ESTABLISHMENT, "stay", "unpaid_departure", ("unpaid_departure",)),
        # Lot P-L7 : ménage (gouvernante, femme de chambre) et signalements.
        *declare(PMS, ESTABLISHMENT, "housekeeping", "manage execute"),
        *declare(PMS, ESTABLISHMENT, "room_issue", "report resolve"),
        # Lot P-L8 : clôture de journée (sensible) et rapports.
        *declare(PMS, ESTABLISHMENT, "closure", "run", ("run",)),
        *declare(PMS, ESTABLISHMENT, "report", "view"),
        # Lot P-L9 : agences et commissions, dépassement d'un plafond de crédit.
        *declare(PMS, ESTABLISHMENT, "agency", "manage"),
        *declare(PMS, ESTABLISHMENT, "credit", "override", ("override",)),
        # Lot P-L10 : vigilance (motifs sensibles, lecture journalisée) et objets trouvés.
        *declare(PMS, ESTABLISHMENT, "watchlist", "view manage", ("view", "manage")),
        *declare(PMS, ESTABLISHMENT, "lost_item", "view report manage"),
        # Consignes de santé : détail chiffré, lecture journalisée (EF-PMS-37).
        *declare(PMS, ESTABLISHMENT, "health_note", "view manage", ("view", "manage")),
    ),
    menus=(
        Menu("menu.pms.rooms", "/chambres", "room.view", 10),
        Menu("menu.pms.roomTypes", "/types-chambres", "room.edit", 20),
        Menu("menu.pms.rates", "/tarifs", "rate.manage", 30),
        Menu("menu.pms.today", "/aujourdhui", "reservation.view", 3),
        Menu("menu.pms.housekeeping", "/menage", "housekeeping.manage", 20),
        Menu("menu.pms.myTasks", "/mes-taches", "housekeeping.execute", 21),
        Menu("menu.pms.issues", "/signalements", "room_issue.report", 22),
        Menu("menu.pms.lostItems", "/objets-trouves", "lost_item.view", 23),
        Menu("menu.pms.watchlist", "/vigilance", "watchlist.view", 24),
        Menu("menu.pms.closure", "/cloture", "closure.run", 30),
        Menu("menu.pms.reports", "/rapports", "report.view", 31),
        Menu("menu.pms.planning", "/planning", "reservation.view", 4),
        Menu("menu.pms.reservations", "/reservations", "reservation.view", 5),
        Menu("menu.pms.search", "/disponibilite", "reservation.view", 6),
        Menu("menu.pms.groups", "/groupes", "reservation.view", 7),
        Menu("menu.pms.waitlist", "/liste-attente", "reservation.view", 8),
        Menu("menu.pms.agencies", "/agences", "agency.manage", 32),
        Menu("menu.pms.quote", "/prix", "reservation.view", 40),
    ),
    settings=(
        # Heures usuelles (16.2) ; à confirmer avec l'hôtel pilote.
        Setting(
            "pms.check_in_time",
            PMS,
            "settings.checkInTime",
            "choice",
            "14:00",
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            choices=tuple(f"{h:02d}:00" for h in range(6, 24)),
        ),
        Setting(
            "pms.check_out_time",
            PMS,
            "settings.checkOutTime",
            "choice",
            "12:00",
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            choices=tuple(f"{h:02d}:00" for h in range(6, 24)),
        ),
        # Sur-réservation contrôlée (5.5) : chambres vendables au-delà de la capacité, par type
        # et par nuit ; 0 = désactivée.
        Setting(
            "pms.overbooking_rooms",
            PMS,
            "settings.overbookingRooms",
            "integer",
            0,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=20,
        ),
        # Arrivée anticipée et départ tardif (7.2) : pourcentage du prix de la nuit, 0 = aucun.
        Setting(
            "pms.early_check_in_percent",
            PMS,
            "settings.earlyCheckInPercent",
            "integer",
            0,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=100,
        ),
        Setting(
            "pms.late_check_out_percent",
            PMS,
            "settings.lateCheckOutPercent",
            "integer",
            0,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=100,
        ),
        # Base des commissions d'agence (9.1), toujours hors taxe : hébergement ou tout le séjour.
        Setting(
            "pms.commission_basis",
            PMS,
            "settings.commissionBasis",
            "choice",
            "hebergement",
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            choices=("hebergement", "sejour"),
        ),
        # Ménage (10.1) : « propre » ne suffit à attribuer qu'une fois contrôlée, sauf si le
        # contrôle par la gouvernante est désactivé.
        Setting(
            "pms.inspection_required",
            PMS,
            "settings.inspectionRequired",
            "boolean",
            True,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
        ),
        # Arrivée (7.1) : une pièce d'identité du client principal est enregistrée au Socle.
        Setting(
            "pms.identity_required",
            PMS,
            "settings.identityRequired",
            "boolean",
            True,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
        ),
        # Pré-enregistrement (6.10) : jours avant l'arrivée où le lien part seul ; 0 = l'hôtel
        # n'écrit au client que si la réception le demande.
        Setting(
            "pms.pre_registration_days",
            PMS,
            "settings.preRegistrationDays",
            "integer",
            0,
            (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=30,
        ),
    ),
    sequences=(
        SequenceType("reservation", PMS, "sequences.reservation", "RES-{ETB}-{YYYY}-{N}", 6),
        SequenceType(
            "reservation_group", PMS, "sequences.reservationGroup", "GRP-{ETB}-{YYYY}-{N}", 4
        ),
    ),
    # Un avoir change le prix facturé, donc la commission (RG-AGE-01).
    subscriptions=(
        Subscription(
            "credit_note.issued",
            "pms-commissions",
            "apps.pms.services.agencies:on_credit_note",
        ),
    ),
    initialise=initialise,
    discard=discard,
    blockers=blockers,
)

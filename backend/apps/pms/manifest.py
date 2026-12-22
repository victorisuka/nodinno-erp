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
    Setting,
    declare,
)

PMS = "pms"


def initialise(establishment_id):
    from .services import rooms, tariffs

    rooms.default_amenities()
    tariffs.defaults(establishment_id)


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
    ),
    menus=(
        Menu("menu.pms.rooms", "/chambres", "room.view", 10),
        Menu("menu.pms.roomTypes", "/types-chambres", "room.edit", 20),
        Menu("menu.pms.rates", "/tarifs", "rate.manage", 30),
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
    ),
    initialise=initialise,
)

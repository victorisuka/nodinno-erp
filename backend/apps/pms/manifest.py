"""Manifeste du PMS, la réception (spécifications du PMS ; décisions B1 à B9).

Les codes publiés dans le catalogue avant la livraison du module sont gardés tels quels
(RG-PER-03) ; les nouveaux suivent la même convention anglaise (décision B1).
"""

from apps.core.manifest import ESTABLISHMENT, HOTEL, Manifest, Menu, declare

PMS = "pms"


def initialise(establishment_id):
    from .services import rooms

    rooms.default_amenities()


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
    ),
    menus=(
        Menu("menu.pms.rooms", "/chambres", "room.view", 10),
        Menu("menu.pms.roomTypes", "/types-chambres", "room.edit", 20),
    ),
    initialise=initialise,
)

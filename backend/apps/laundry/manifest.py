"""Manifeste de la blanchisserie (spécifications Maintenance, Blanchisserie et Événements, 6 et 7).

Lot BL-L1 : le linge de l'hôtel, ses mouvements et ses inventaires.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    HOTEL,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    Manifest,
    Menu,
    Setting,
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
    """Un inventaire ouvert ou un rebut à approuver empêchent la désactivation (11.3)."""
    from .services import counts, discards

    return [*counts.pending(establishment_id), *discards.pending(establishment_id)]


MANIFEST = Manifest(
    code=LAUNDRY,
    name="Blanchisserie",
    version="0.1.0",
    optional=("pms", "inventory"),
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
        *declare(LAUNDRY, ESTABLISHMENT, "laundry_config", "manage"),
    ),
    menus=(
        Menu("menu.laundry.board", "/linge", "linen.view", 40),
        Menu("menu.laundry.movements", "/linge/mouvements", "linen.view", 41),
        Menu("menu.laundry.counts", "/linge/inventaires", "linen.view", 43),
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
    ),
    initialise=initialise,
    discard=discard,
    blockers=blockers,
)

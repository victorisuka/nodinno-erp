"""Catalogue des permissions, groupes et rôles modèles (spécifications CORE, 9 et 8.1).

Le catalogue vit dans le code, comme les manifestes (RG-PER-01) : un client n'en crée pas.
Les permissions des modules métier sont les premiers exemples de la section 9.3 ; chaque module
fixera sa liste dans ses propres spécifications. Un code publié ne change plus (RG-PER-03).
"""

from dataclasses import dataclass

ORGANISATION = "organisation"
ESTABLISHMENT = "etablissement"


@dataclass(frozen=True)
class Permission:
    code: str
    module: str
    scope: str
    sensitive: bool = False
    accepts_limit: bool = False


def _declare(module, scope, resource, actions, sensitive=(), limits=()):
    return [
        Permission(f"{resource}.{action}", module, scope, action in sensitive, action in limits)
        for action in actions.split()
    ]


_ALL = [
    *_declare("core", ORGANISATION, "organisation", "view edit", sensitive=("edit",)),
    *_declare(
        "core", ORGANISATION, "legal_entity", "view create edit archive", ("edit", "archive")
    ),
    *_declare("core", ORGANISATION, "establishment", "create close", ("close",)),
    *_declare("core", ESTABLISHMENT, "establishment", "view edit suspend", ("suspend",)),
    *_declare(
        "core", ESTABLISHMENT, "module", "view activate deactivate", ("activate", "deactivate")
    ),
    *_declare(
        "core",
        ESTABLISHMENT,
        "user",
        "view create edit suspend reset_password",
        ("suspend", "reset_password"),
    ),
    *_declare(
        "core", ORGANISATION, "role", "view create edit archive", ("create", "edit", "archive")
    ),
    *_declare("core", ESTABLISHMENT, "role", "assign", ("assign",)),
    *_declare("core", ORGANISATION, "organisation_setting", "view edit", ("edit",)),
    *_declare("core", ESTABLISHMENT, "setting", "view edit", ("edit",)),
    *_declare("core", ESTABLISHMENT, "sequence", "view edit", ("edit",)),
    *_declare("core", ESTABLISHMENT, "audit", "view export", ("export",)),
    *_declare("core", ORGANISATION, "session", "view revoke", ("revoke",)),
    *_declare("core", ORGANISATION, "support_access", "grant revoke", ("grant", "revoke")),
    *_declare("pms", ESTABLISHMENT, "reservation", "view create edit cancel delete"),
    *_declare("pms", ESTABLISHMENT, "room", "view create edit"),
    *_declare("pms", ESTABLISHMENT, "stay", "check_in check_out"),
    *_declare("socle", ESTABLISHMENT, "invoice", "view create cancel discount", (), ("discount",)),
    *_declare("pos", ESTABLISHMENT, "order", "view create cancel", (), ("cancel",)),
    *_declare("pos", ESTABLISHMENT, "cash_session", "open close"),
    *_declare("inventory", ESTABLISHMENT, "stock_movement", "create"),
    *_declare("inventory", ESTABLISHMENT, "stock_count", "validate"),
    *_declare(
        "purchasing", ESTABLISHMENT, "purchase_order", "view create approve", (), ("approve",)
    ),
    *_declare("maintenance", ESTABLISHMENT, "work_order", "view create close"),
]


def _index(permissions):
    """Un doublon, ou une ressource partagée entre modules, bloque le démarrage (RG-PER-02)."""
    by_code, owners = {}, {}
    for permission in permissions:
        resource = permission.code.split(".")[0]
        if permission.code in by_code or owners.setdefault(resource, permission.module) != (
            permission.module
        ):
            raise RuntimeError(f"Permission en doublon : {permission.code}")
        by_code[permission.code] = permission
    return by_code


PERMISSIONS = _index(_ALL)

# Lots de permissions d'un même module, non modifiables par un client (RG-GRP-01 à 04).
GROUPS = {
    "reception": {
        "name": "Réception – opérations courantes",
        "module": "pms",
        "permissions": [
            "reservation.create",
            "reservation.edit",
            "stay.check_in",
            "stay.check_out",
        ],
    },
    "parc_chambres": {
        "name": "Parc de chambres",
        "module": "pms",
        "permissions": ["room.create", "room.edit"],
    },
    "caisse": {
        "name": "Caisse",
        "module": "pos",
        "permissions": ["cash_session.open", "cash_session.close"],
    },
}

ADMIN = "administrateur_organisation"

# Cumuls signalés à l'administrateur (RG-ROL-08).
RISKY_PAIRS = [("purchase_order.create", "purchase_order.approve")]

# Plafond 0 : « A » dans la matrice 9.4, l'accord d'un responsable est requis.
NEEDS_APPROVAL = 0

_DIRECTOR = [
    "establishment.edit",
    "user.create",
    "user.edit",
    "user.suspend",
    "user.reset_password",
    "role.assign",
    "audit.view",
    "reservation.create",
    "reservation.edit",
    "reservation.delete",
    "room.create",
    "room.edit",
    "invoice.create",
    "invoice.discount",
    "invoice.cancel",
    "order.create",
    "order.cancel",
    "stock_movement.create",
    "purchase_order.create",
    ("purchase_order.approve", NEEDS_APPROVAL),
    "work_order.create",
    "work_order.close",
]

TEMPLATE_VERSION = 1

# code : (nom, permissions). L'Administrateur reçoit tout le catalogue et reste verrouillé.
TEMPLATES = {
    ADMIN: ("Administrateur Organisation", []),
    "directeur": ("Directeur", _DIRECTOR),
    "receptionniste": (
        "Réceptionniste",
        [
            "reservation.create",
            "reservation.edit",
            "invoice.create",
            ("invoice.discount", NEEDS_APPROVAL),
            "work_order.create",
        ],
    ),
    "comptable": ("Comptable", ["audit.view", "invoice.create", "invoice.cancel"]),
    "magasinier": (
        "Magasinier",
        ["stock_movement.create", "purchase_order.create", "work_order.create"],
    ),
    "serveur": (
        "Serveur",
        ["order.create", ("order.cancel", NEEDS_APPROVAL), "work_order.create"],
    ),
    "technicien": ("Technicien", ["work_order.create", "work_order.close"]),
}


def with_implied_views(grants: dict) -> dict:
    """create, edit, cancel et approve exigent aussi view (RG-PER-05)."""
    result = dict(grants)
    for code in grants:
        resource, action = code.split(".")
        view = f"{resource}.view"
        if action in {"create", "edit", "cancel", "approve"} and view in PERMISSIONS:
            result.setdefault(view, None)
    return result

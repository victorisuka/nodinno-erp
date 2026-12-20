"""Catalogue des modules, permissions, groupes et rôles modèles (spécifications CORE, 6, 8 et 9).

Le catalogue vit dans le code, comme les manifestes (RG-PER-01) : un client n'en crée pas.
Les modules métier qui n'existent pas encore sont déclarés ici ; un module livré comme
application Django fournit son propre `manifest.py`, lu au démarrage. Les permissions métier
sont les premiers exemples de la section 9.3. Un code publié ne change plus (RG-PER-03).
"""

import importlib
import importlib.util

from django.conf import settings

from .manifest import (
    BAR,
    ESTABLISHMENT,
    EVENTS,
    HOTEL,
    ORGANISATION,
    RESTAURANT,
    Manifest,
    Permission,
    declare,
)

__all__ = ["ESTABLISHMENT", "ORGANISATION", "Permission"]

CORE = "core"
SHARED = "socle"

_CORE = [
    *declare(CORE, ORGANISATION, "organisation", "view edit", sensitive=("edit",)),
    *declare(CORE, ORGANISATION, "legal_entity", "view create edit archive", ("edit", "archive")),
    *declare(CORE, ORGANISATION, "establishment", "create close", ("close",)),
    *declare(CORE, ESTABLISHMENT, "establishment", "view edit suspend", ("suspend",)),
    *declare(CORE, ESTABLISHMENT, "module", "view activate deactivate", ("activate", "deactivate")),
    *declare(
        CORE,
        ESTABLISHMENT,
        "user",
        "view create edit suspend reset_password",
        ("suspend", "reset_password"),
    ),
    *declare(CORE, ORGANISATION, "role", "view create edit archive", ("create", "edit", "archive")),
    *declare(CORE, ESTABLISHMENT, "role", "assign", ("assign",)),
    *declare(CORE, ORGANISATION, "organisation_setting", "view edit", ("edit",)),
    *declare(CORE, ESTABLISHMENT, "setting", "view edit", ("edit",)),
    *declare(CORE, ESTABLISHMENT, "sequence", "view edit", ("edit",)),
    *declare(CORE, ESTABLISHMENT, "audit", "view export", ("export",)),
    *declare(CORE, ORGANISATION, "session", "view revoke", ("revoke",)),
    *declare(CORE, ORGANISATION, "support_access", "grant revoke", ("grant", "revoke")),
    *declare(SHARED, ESTABLISHMENT, "invoice", "view create cancel discount", (), ("discount",)),
]

# Menus du CORE : des écrans d'organisation, sans contrôle de module.
CORE_MENUS = [
    ("menu.establishments", "/etablissements", "establishment.view", 10),
    ("menu.modules", "/modules", "module.view", 20),
    ("menu.users", "/utilisateurs", "user.view", 30),
    ("menu.roles", "/roles", "role.view", 40),
    ("menu.legalEntities", "/entites", "legal_entity.view", 50),
]

E = ESTABLISHMENT
_BUILT_IN = [
    Manifest(
        "pms",
        "Hébergement",
        "0.1.0",
        optional=("pos", "maintenance"),
        types=(HOTEL,),
        suggested_for=(HOTEL,),
        bills=True,
        permissions=(
            *declare("pms", E, "reservation", "view create edit cancel delete"),
            *declare("pms", E, "room", "view create edit"),
            *declare("pms", E, "stay", "check_in check_out"),
        ),
    ),
    Manifest(
        "pos",
        "Point de vente",
        "0.1.0",
        optional=("pms", "inventory"),
        suggested_for=(RESTAURANT, BAR, EVENTS),
        bills=True,
        permissions=(
            *declare("pos", E, "order", "view create cancel", (), ("cancel",)),
            *declare("pos", E, "cash_session", "open close"),
        ),
    ),
    Manifest(
        "inventory",
        "Stock",
        "0.1.0",
        optional=("accounting",),
        suggested_for=(HOTEL, RESTAURANT, BAR),
        permissions=(
            *declare("inventory", E, "stock_movement", "create"),
            *declare("inventory", E, "stock_count", "validate"),
        ),
    ),
    Manifest(
        "purchasing",
        "Achats",
        "0.1.0",
        requires=("inventory",),
        optional=("accounting",),
        suggested_for=(RESTAURANT,),
        permissions=declare(
            "purchasing", E, "purchase_order", "view create approve", (), ("approve",)
        ),
    ),
    Manifest("accounting", "Comptabilité", "0.1.0"),
    Manifest(
        "events",
        "Événements",
        "0.1.0",
        optional=("pms", "pos"),
        suggested_for=(EVENTS,),
        bills=True,
    ),
    Manifest(
        "laundry",
        "Blanchisserie",
        "0.1.0",
        optional=("pms", "inventory"),
        suggested_for=(HOTEL,),
        bills=True,
    ),
    Manifest(
        "maintenance",
        "Maintenance",
        "0.1.0",
        optional=("pms", "inventory"),
        suggested_for=(HOTEL, EVENTS),
        permissions=declare("maintenance", E, "work_order", "view create close"),
    ),
    Manifest("hr", "Ressources humaines", "0.1.0", optional=("accounting",)),
    Manifest("crm", "Relation client", "0.1.0", optional=("pms", "pos", "events")),
]


def _app_manifests():
    found = []
    for app in settings.INSTALLED_APPS:
        if app.startswith("apps.") and app != "apps.core":
            if importlib.util.find_spec(f"{app}.manifest"):
                found.append(importlib.import_module(f"{app}.manifest").MANIFEST)
    return found


def _check_graph(modules):
    """Dépendances connues et sans cycle (RG-MOD-08)."""
    for module in modules.values():
        for other in (*module.requires, *module.optional):
            if other not in modules:
                raise RuntimeError(f"{module.code} dépend d'un module inconnu : {other}")
    state = {}

    def visit(code, path):
        if state.get(code) == "fait":
            return
        if state.get(code) == "en_cours":
            raise RuntimeError(f"Cycle de dépendances : {' -> '.join([*path, code])}")
        state[code] = "en_cours"
        for other in modules[code].requires:
            visit(other, [*path, code])
        state[code] = "fait"

    for code in modules:
        visit(code, [])


def _index(permissions, modules):
    """Un doublon, ou une ressource partagée entre modules, bloque le démarrage (RG-PER-02)."""
    by_code, owners = {}, {}
    for permission in permissions:
        resource = permission.code.split(".")[0]
        if permission.code in by_code or owners.setdefault(resource, permission.module) != (
            permission.module
        ):
            raise RuntimeError(f"Permission en doublon : {permission.code}")
        by_code[permission.code] = permission
    for module in modules.values():
        for menu in module.menus:
            if by_code.get(menu.permission, Permission("", "", "")).module != module.code:
                raise RuntimeError(f"Menu de {module.code} sur une permission étrangère")
    return by_code


def _build():
    modules = {}
    for manifest in [*_BUILT_IN, *_app_manifests()]:
        if manifest.code in modules or manifest.code in (CORE, SHARED):
            raise RuntimeError(f"Module en doublon : {manifest.code}")
        if any(p.module != manifest.code for p in manifest.permissions):
            raise RuntimeError(f"{manifest.code} déclare une permission d'un autre module")
        modules[manifest.code] = manifest
    _check_graph(modules)
    permissions = [*_CORE, *(p for m in modules.values() for p in m.permissions)]
    return modules, _index(permissions, modules)


MODULES, PERMISSIONS = _build()


def is_reading(code: str) -> bool:
    """Consultation et export restent permis en lecture seule (spécifications 6.3)."""
    return code.split(".")[1] in {"view", "export"}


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

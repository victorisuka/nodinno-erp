"""Fiche technique d'un module (spécifications CORE, 2.4 et 6).

Un module déclare ici son code, ses dépendances, ses permissions et ses menus. Le CORE lit les
manifestes au démarrage et refuse de démarrer s'ils se contredisent (RG-PER-02, RG-MOD-08).
Ce fichier ne dépend de rien d'autre : un manifeste de module peut l'importer sans cycle.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

ORGANISATION = "organisation"
ESTABLISHMENT = "etablissement"

# Types d'établissement (spécifications 5.1).
HOTEL = "hotel"
RESTAURANT = "restaurant"
BAR = "bar"
EVENTS = "evenementiel"
TYPES = (HOTEL, RESTAURANT, BAR, EVENTS)


@dataclass(frozen=True)
class Permission:
    code: str
    module: str
    scope: str
    sensitive: bool = False
    accepts_limit: bool = False


@dataclass(frozen=True)
class Menu:
    """Entrée de menu ; `label` est une clé de traduction, jamais un texte."""

    label: str
    route: str
    permission: str
    order: int = 100


@dataclass(frozen=True)
class Manifest:
    code: str
    name: str
    version: str
    status: str = "disponible"  # disponible, beta, retire
    requires: tuple = ()
    optional: tuple = ()
    types: tuple = TYPES
    suggested_for: tuple = ()
    # Le Socle partagé (factures, encaissements) s'active avec le premier module qui facture.
    bills: bool = False
    permissions: tuple = ()
    menus: tuple = ()
    # Prépare les données par défaut d'un établissement ; doit pouvoir être rejoué.
    initialise: Callable | None = field(default=None, compare=False)
    # Opérations en cours qui empêchent de désactiver le module ou de fermer l'établissement.
    blockers: Callable | None = field(default=None, compare=False)


def declare(module, scope, resource, actions, sensitive=(), limits=()):
    return tuple(
        Permission(f"{resource}.{action}", module, scope, action in sensitive, action in limits)
        for action in actions.split()
    )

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


OWN = ""


@dataclass(frozen=True)
class Menu:
    """Entrée de menu ; `label` est une clé de traduction, jamais un texte."""

    label: str
    route: str
    permission: str  # OWN : espace de la personne, montré à qui porte un matricule.
    order: int = 100


# Niveaux d'un paramètre (spécifications 3.9).
PLATFORM_LEVEL = "plateforme"
ORGANISATION_LEVEL = "organisation"
ESTABLISHMENT_LEVEL = "etablissement"


@dataclass(frozen=True)
class Setting:
    """Définition d'un paramètre ; `label` est une clé de traduction.

    `stricter` vaut "higher" ou "lower" pour une règle de sécurité : un niveau inférieur peut la
    durcir, jamais l'assouplir (RG-PAR-05).
    """

    key: str
    module: str
    label: str
    # integer, decimal (en texte, vide : non fixé), boolean, text, choice, secret
    type: str
    default: object
    levels: tuple
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple = ()
    stricter: str | None = None


@dataclass(frozen=True)
class SequenceType:
    """Type de pièce numérotée. Une pièce fiscale est continue et sans trou."""

    code: str
    module: str
    label: str
    pattern: str = "{ETB}-{YYYY}-{N}"
    padding: int = 5
    fiscal: bool = False
    yearly: bool = True


@dataclass(frozen=True)
class ApprovalKind:
    """Type de pièce soumis à un circuit d'approbation du CORE (services/approvals.py).

    `permission` donne le droit d'approuver et son plafond ; `manage` celui de régler le circuit.
    `route` est l'écran de la pièce, suivi de son identifiant (vide : pas de lien). `decided`
    reçoit la demande une fois close, dans la même transaction.
    """

    code: str
    module: str
    label: str
    permission: str
    manage: str
    route: str = ""
    # Le circuit compte des personnes, pas de l'argent : sa devise est vide.
    counted: bool = False
    decided: Callable | None = field(default=None, compare=False)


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
    # Le Socle partagé (factures, encaissements, devises) s'active avec le premier module
    # qui facture ou achète.
    bills: bool = False
    permissions: tuple = ()
    menus: tuple = ()
    settings: tuple = ()
    sequences: tuple = ()
    approvals: tuple = ()
    # Lecteurs d'événements métier : Subscription(événement, lecteur, fonction).
    subscriptions: tuple = ()
    # Prépare les données par défaut d'un établissement ; doit pouvoir être rejoué.
    initialise: Callable | None = field(default=None, compare=False)
    # Efface ces données quand l'établissement, resté brouillon, est supprimé (RG-ETB-06).
    discard: Callable | None = field(default=None, compare=False)
    # Opérations en cours qui empêchent de désactiver le module ou de fermer l'établissement.
    blockers: Callable | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Subscription:
    """Un lecteur reçoit chaque événement `event` jusqu'à ce qu'il l'accepte sans erreur.

    `handler` est un chemin « module:fonction » appelé avec l'événement ; il doit être
    idempotent, par l'identifiant de l'événement, car une livraison peut se rejouer.
    """

    event: str
    reader: str
    handler: str


def declare(module, scope, resource, actions, sensitive=(), limits=()):
    return tuple(
        Permission(f"{resource}.{action}", module, scope, action in sensitive, action in limits)
        for action in actions.split()
    )

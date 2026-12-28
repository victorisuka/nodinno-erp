"""Souscription, activation et menus des modules (spécifications CORE, 6 et 10.3).

Un module est utilisable dans un établissement s'il est au catalogue, souscrit par
l'organisation et actif dans l'établissement. Désactivé, il garde ses données (RG-MOD-05).
"""

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .. import catalogue
from ..context import current
from ..errors_identity import Refused
from ..manifest import OWN
from ..models import (
    Establishment,
    EstablishmentModule,
    Membership,
    Organisation,
    OrganisationModule,
)
from . import audit, events, rights

logger = logging.getLogger(__name__)

State = EstablishmentModule.State
LIVE = (State.ACTIVE, State.READ_ONLY)
# Fin de souscription : lecture seule pendant 30 jours (durée à valider, spécifications 6.3).
GRACE = timedelta(days=30)


def effective_state(stored: str, subscription, today: date) -> str:
    """État réel, compte tenu des dates de souscription. `ends_on` est le dernier jour inclus."""
    if subscription is None or subscription[0] > today:
        return State.INACTIVE
    ends_on = subscription[1]
    if ends_on is not None and ends_on < today:
        if stored in LIVE and today <= ends_on + GRACE:
            return State.READ_ONLY
        return State.INACTIVE
    return stored


def is_subscribed(subscription, today: date) -> bool:
    return (
        subscription is not None
        and subscription[0] <= today
        and (subscription[1] is None or subscription[1] >= today)
    )


@dataclass(frozen=True)
class Place:
    status: str
    type: str
    parent_id: object
    stored: dict  # code -> état enregistré


@dataclass(frozen=True)
class Situation:
    """Établissements et modules d'une organisation, à un instant donné."""

    places: dict  # id -> Place
    subscriptions: dict  # code -> (début, fin)

    def state(self, establishment_id, code) -> str:
        place = self.places.get(establishment_id)
        if place is None:
            return State.INACTIVE
        if code == catalogue.SHARED:
            states = {
                self.state(establishment_id, m.code) for m in catalogue.MODULES.values() if m.bills
            }
            for candidate in (State.ACTIVE, State.READ_ONLY):
                if candidate in states:
                    return candidate
            return State.INACTIVE
        today = timezone.localdate()
        return effective_state(
            place.stored.get(code, State.INACTIVE), self.subscriptions.get(code), today
        )

    def refusal(self, code, establishment_id) -> str | None:
        """Code d'erreur si l'état du module ou de l'établissement interdit P (9.5)."""
        module = catalogue.PERMISSIONS[code].module
        if module == catalogue.CORE:
            return None  # Une ressource du CORE saute le contrôle de module (10.6).
        place = self.places.get(establishment_id)
        state = self.state(establishment_id, module)
        reading = catalogue.is_reading(code)
        if place is None or state not in LIVE:
            return "MODULE_INACTIF"
        if state == State.READ_ONLY and not reading:
            return "MODULE_LECTURE_SEULE"
        if place.status == Establishment.Status.DRAFT or (
            place.status != Establishment.Status.ACTIVE and not reading
        ):
            return "ETABLISSEMENT_INACTIF"
        return None


def _load() -> Situation:
    places = {
        e.pk: Place(e.status, e.type, e.parent_id, {})
        for e in Establishment.objects.only("id", "status", "type", "parent_id")
    }
    for row in EstablishmentModule.objects.values_list("establishment_id", "module_code", "state"):
        places[row[0]].stored[row[1]] = row[2]
    subscriptions = {
        s.module_code: (s.starts_on, s.ends_on) for s in OrganisationModule.objects.all()
    }
    return Situation(places, subscriptions)


def situation(*, fresh=False) -> Situation:
    """Mise en cache avec la version des droits ; recalculée en base si le cache est muet."""
    if fresh:
        return _load()
    organisation_id = current().organisation_id
    version = Organisation.objects.values_list("permissions_version", flat=True).get(
        pk=organisation_id
    )
    key = f"{organisation_id}:places:{version}"
    try:
        found = cache.get(key)
    except Exception:
        logger.warning("Cache des modules indisponible", exc_info=True)
        found = None
    if found is None:
        found = _load()
        try:
            cache.set(key, found, rights.CACHE_SECONDS)
        except Exception:
            logger.warning("Cache des modules indisponible", exc_info=True)
    return found


def allows(held, code, establishment_id, current_situation) -> bool:
    """Droit effectif : permission détenue et module utilisable (RG-MOD-06)."""
    return held.has(code, establishment_id) and (
        current_situation.refusal(code, establishment_id) is None
    )


def effective_codes(held, establishment_id, current_situation) -> list[str]:
    return [
        code
        for code in catalogue.PERMISSIONS
        if catalogue.PERMISSIONS[code].scope == catalogue.ESTABLISHMENT
        and allows(held, code, establishment_id, current_situation)
    ]


def _own_menus(held, current_situation) -> dict:
    """Écrans personnels des modules ouverts dans au moins un établissement. Ils ne demandent
    aucun rôle, seulement un matricule : la personne est salariée."""
    found = {}
    for module in catalogue.MODULES.values():
        items = [{"label": m.label, "route": m.route} for m in module.menus if m.permission == OWN]
        if items and any(
            current_situation.state(pk, module.code) in LIVE for pk in current_situation.places
        ):
            found[module.code] = items
    if not found or held.membership_id is None:
        return {}
    known = Membership.objects.filter(pk=held.membership_id).exclude(employee_number="")
    return found if known.exists() else {}


def menus(held, current_situation, establishment_id=None) -> list[dict]:
    """Menu déjà filtré ; un groupe sans entrée visible disparaît (spécifications 6.4)."""
    groups, seen = [], set()  # Un écran partagé, comme les approbations, n'apparaît qu'une fois.
    core = [
        {"label": label, "route": route}
        for label, route, code, _ in sorted(catalogue.CORE_MENUS, key=lambda m: m[3])
        if held.has(code)
    ]
    if core:
        groups.append({"module": catalogue.CORE, "items": core})
    own = _own_menus(held, current_situation)
    if establishment_id is None:
        return groups + [{"module": code, "items": items} for code, items in own.items()]
    shared = [catalogue.SHARED_MANIFEST] if catalogue.SHARED_MANIFEST else []
    for module in [*shared, *catalogue.MODULES.values()]:
        items = [
            {"label": m.label, "route": m.route}
            for m in sorted(module.menus, key=lambda m: m.order)
            if (
                module.code in own
                if m.permission == OWN
                else allows(held, m.permission, establishment_id, current_situation)
            )
        ]
        items = [item for item in items if item["route"] not in seen]
        seen |= {item["route"] for item in items}
        if items:
            groups.append({"module": module.code, "items": items})
    return groups


# Actions.


def _manifest(code):
    manifest = catalogue.MODULES.get(code)
    if manifest is None:
        raise EstablishmentModule.DoesNotExist
    return manifest


def _names(codes) -> str:
    return ", ".join(catalogue.MODULES[c].name for c in codes)


def check(establishment: Establishment, code: str) -> dict:
    """Ce qui empêcherait d'activer ou de désactiver le module, avant d'agir."""
    manifest = _manifest(code)
    now = _load()
    today = timezone.localdate()

    def missing(module, seen):
        result = []
        for other in catalogue.MODULES[module].requires:
            if other not in seen and now.state(establishment.pk, other) != State.ACTIVE:
                seen.add(other)
                result += [*missing(other, seen), other]
        return result

    return {
        "code": code,
        "state": now.state(establishment.pk, code),
        "subscribed": is_subscribed(now.subscriptions.get(code), today),
        "compatible": establishment.type in manifest.types,
        "missing": missing(code, set()),
        "dependents": [
            m.code
            for m in catalogue.MODULES.values()
            if code in m.requires and now.state(establishment.pk, m.code) in LIVE
        ],
        "blockers": list(manifest.blockers(establishment.pk)) if manifest.blockers else [],
    }


def _locked(establishment_id, code) -> EstablishmentModule:
    row, _ = EstablishmentModule.objects.select_for_update().get_or_create(
        establishment_id=establishment_id, module_code=code
    )
    return row


def _set(row, state, action) -> None:
    before = {"state": row.state}
    row.state = state
    row.save()
    audit.record(action, row, before=before, after={"state": state})
    events.emit(
        "module.state_changed",
        payload={"establishment_id": str(row.establishment_id), "module": row.module_code},
    )


def activate(establishment_id, code: str, *, with_dependencies=False) -> list[str]:
    """Renvoie les modules activés, dépendances comprises (workflow 10.3)."""
    with transaction.atomic():
        establishment = Establishment.objects.select_for_update().get(pk=establishment_id)
        manifest = _manifest(code)
        if establishment.status == Establishment.Status.CLOSED:
            raise Refused("Cet établissement est fermé.", code="ETABLISSEMENT_FERME")
        if manifest.status == "retire":
            raise Refused("Ce module est retiré du catalogue.", code="MODULE_RETIRE")
        status = check(establishment, code)
        if not status["subscribed"]:
            raise Refused(
                "Ce module n'est pas souscrit par votre organisation.", code="MODULE_NON_SOUSCRIT"
            )
        if not status["compatible"]:
            raise Refused(
                "Ce module ne convient pas à ce type d'établissement.", code="MODULE_INCOMPATIBLE"
            )
        activated = []
        if status["missing"]:
            if not with_dependencies:
                raise Refused(
                    f"Activez d'abord : {_names(status['missing'])}.",
                    code="DEPENDANCE_MANQUANTE",
                )
            for dependency in status["missing"]:  # Dans l'ordre : les plus profondes d'abord.
                activated += activate(establishment_id, dependency)
        row = _locked(establishment_id, code)
        if row.state == State.ACTIVE:
            return activated
        _set(row, State.ACTIVATING, "module.activating")
        try:
            with transaction.atomic():
                if manifest.initialise:
                    manifest.initialise(establishment_id)
        except Exception:
            logger.exception("Échec de l'initialisation du module %s", code)
            raise Refused(
                "Le module n'a pas pu préparer ses données. Réessayez plus tard.",
                code="ECHEC_ACTIVATION",
            ) from None
        _set(row, State.ACTIVE, "module.activate")
        rights.invalidate()
    return [*activated, code]


def read_only(establishment_id, code: str) -> None:
    with transaction.atomic():
        establishment = Establishment.objects.get(pk=establishment_id)
        row = _locked(establishment_id, code)
        status = check(establishment, code)
        if row.state != State.ACTIVE:
            raise Refused("Seul un module actif passe en lecture seule.")
        _refuse_if_required(status)
        _set(row, State.READ_ONLY, "module.read_only")
        rights.invalidate()


def deactivate(establishment_id, code: str) -> None:
    with transaction.atomic():
        establishment = Establishment.objects.get(pk=establishment_id)
        row = _locked(establishment_id, code)
        status = check(establishment, code)
        if row.state != State.READ_ONLY:
            raise Refused("Passez d'abord le module en lecture seule.")
        _refuse_if_required(status)
        if status["blockers"]:  # RG-MOD-04
            raise Refused(
                f"Opérations en cours : {'; '.join(status['blockers'])}.",
                code="OPERATIONS_EN_COURS",
            )
        _set(row, State.INACTIVE, "module.deactivate")
        rights.invalidate()


def _refuse_if_required(status) -> None:
    if status["dependents"]:  # RG-MOD-03
        raise Refused(
            f"Ces modules en ont besoin : {_names(status['dependents'])}.", code="MODULE_REQUIS"
        )


def subscribe(code: str, *, starts_on: date, ends_on: date | None = None) -> None:
    """Réservé à la plateforme (console au lot 6, commande en attendant)."""
    _manifest(code)
    with transaction.atomic():
        row = OrganisationModule.objects.select_for_update().filter(module_code=code).first()
        before = audit.snapshot(row) if row else None
        row = row or OrganisationModule(module_code=code)
        row.starts_on, row.ends_on = starts_on, ends_on
        row.full_clean(exclude=["organisation"], validate_unique=False)
        row.save()
        audit.record("module.subscribe", row, before=before, after=audit.snapshot(row))
        rights.invalidate()

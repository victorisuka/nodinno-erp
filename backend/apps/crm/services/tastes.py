"""Préférences d'un client et leur catalogue (spécifications du CRM, 4.2 et 4.5).

Le catalogue fourni ne porte ni sur la santé, ni sur la religion, l'opinion, l'origine ou la vie
intime (RG-PRE-01). L'organisation y ajoute des valeurs, relues avant de servir, et retire celles
dont elle ne veut pas. Une préférence retirée reste lisible chez les clients qui l'ont.
"""

import datetime
import re
from dataclasses import dataclass
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events
from apps.socle.models import Customer
from apps.socle.services import customers

from ..models import CustomerPreference, PreferenceType

Family, Status, Source = PreferenceType.Family, PreferenceType.Status, CustomerPreference.Source
# Sans confirmation depuis ce délai, une préférence se vérifie (4.2).
CONFIRMED_FOR = datetime.timedelta(days=730)
# Observée deux jours différents, elle peut devenir durable : un employé confirme.
TWICE = 2
DURABLE, STALE, TO_CONFIRM, OBSERVED = STATES = [
    "durable",
    "a_verifier",
    "a_confirmer",
    "observee",
]
PROVIDED = {
    Family.ROOM: [
        ("etage_eleve", "Étage élevé", "High floor"),
        ("etage_bas", "Étage bas", "Low floor"),
        ("loin_ascenseur", "Loin de l'ascenseur", "Away from the lift"),
        ("chambre_calme", "Chambre calme", "Quiet room"),
        ("chambre_vue", "Chambre avec vue", "Room with a view"),
        ("chambre_habituelle", "Même chambre que d'habitude", "Same room as usual"),
    ],
    Family.BEDDING: [
        ("lit_double", "Lit double", "Double bed"),
        ("lits_jumeaux", "Lits jumeaux", "Twin beds"),
        ("oreiller_ferme", "Oreiller ferme", "Firm pillow"),
        ("oreiller_souple", "Oreiller souple", "Soft pillow"),
        ("couverture_supplementaire", "Couverture supplémentaire", "Extra blanket"),
    ],
    Family.FOOD: [
        ("table_terrasse", "Table en terrasse", "Table on the terrace"),
        ("table_calme", "Table au calme", "Quiet table"),
        ("cafe_sans_sucre", "Café sans sucre", "Coffee without sugar"),
        ("the", "Thé plutôt que café", "Tea rather than coffee"),
        ("eau_gazeuse", "Eau gazeuse", "Sparkling water"),
        ("petit_dejeuner_chambre", "Petit-déjeuner en chambre", "Breakfast in the room"),
    ],
    Family.CONTACT: [
        ("journal_francais", "Journal en français", "Newspaper in French"),
        ("journal_anglais", "Journal en anglais", "Newspaper in English"),
        ("pas_appel_matin", "Pas d'appel le matin", "No calls in the morning"),
    ],
    Family.TRANSPORT: [
        ("navette_aeroport", "Navette de l'aéroport", "Airport shuttle"),
        ("place_parking", "Place de parking", "Parking space"),
    ],
}
# Un garde-fou, pas une relecture : ces mots n'ont pas leur place dans une préférence.
HEALTH = re.compile(r"allerg|diab[eéè]t|intol[eé]ran|gluten|maladie|m[eé]dica|handicap", re.I)
DIET = re.compile(r"\b(halal|[ck]as?c?her|kosher)\b", re.I)


@dataclass(frozen=True)
class Taste:
    code: str
    family: str
    label: str
    label_en: str
    status: str = Status.ACTIVE
    client_only: bool = False
    provided: bool = True


def catalogue() -> dict[str, Taste]:
    """Valeurs fournies et valeurs de l'organisation, par code, dans l'ordre des familles."""
    found = {
        code: Taste(code, str(family), label, english)
        for family, rows in PROVIDED.items()
        for code, label, english in rows
    }
    for row in PreferenceType.objects.order_by("label"):
        found[row.code] = Taste(
            row.code,
            row.family,
            row.label,
            row.label_en or row.label,
            row.status,
            row.client_only,
            row.code in found,
        )
    order = {str(family): rank for rank, family in enumerate(Family)}
    return dict(sorted(found.items(), key=lambda item: order[item[1].family]))


def _taste(code) -> Taste:
    found = catalogue().get(code)
    if found is None:
        raise PreferenceType.DoesNotExist
    return found


def _changed(row, action, **after) -> None:
    audit.record(f"customer_preference.{action}", row, after=after)
    events.emit("crm.changed")


# Catalogue.


def propose(*, family, label, label_en="", client_only=False, user_id) -> PreferenceType:
    """Une valeur ajoutée attend sa relecture (RG-PRE-01)."""
    label, label_en = " ".join(label.split()), " ".join(label_en.split())
    if not label:
        raise Refused("Écrivez la préférence.", code="LIBELLE_OBLIGATOIRE")
    words = f"{label} {label_en}"
    if HEALTH.search(words):
        raise Refused(
            "Une donnée de santé n'est pas une préférence : notez-la dans les consignes de santé "
            "du client.",
            code="PREFERENCE_INTERDITE",
        )
    if DIET.search(words) and not client_only:
        raise Refused(
            "Un repas lié à une religion se note dans la réservation concernée. Pour le garder "
            "ici, réservez cette valeur à la demande du client.",
            code="PREFERENCE_INTERDITE",
        )
    if any(taste.label.casefold() == label.casefold() for taste in catalogue().values()):
        raise Refused("Cette préférence existe déjà.", code="PREFERENCE_EXISTANTE")
    with transaction.atomic():
        row = PreferenceType.objects.create(
            code=uuid4().hex,
            family=family,
            label=label,
            label_en=label_en,
            client_only=client_only,
            proposed_by_id=user_id,
        )
        _changed(row, "propose", family=family, label=label, client_only=client_only)
    return row


def review(code, *, approved, user_id) -> None:
    """Accepte une valeur proposée ou retirée, ou retire une valeur en service."""
    with transaction.atomic():
        taste = _taste(code)
        wanted = Status.ACTIVE if approved else Status.RETIRED
        if taste.status == wanted:
            return
        row, _ = PreferenceType.objects.select_for_update().get_or_create(
            code=code,
            defaults={
                "family": taste.family,
                "label": taste.label,
                "label_en": taste.label_en,
                "status": taste.status,
            },
        )
        row.status, row.reviewed_by_id = wanted, user_id
        row.save(update_fields=["status", "reviewed_by", "updated_at"])
        _changed(row, "review", status=wanted, label=row.label)


# Préférences d'un client.


def subject(customer_id) -> Customer:
    """Client dont on peut retenir quelque chose : connu, actif et majeur (RG-PRF-06)."""
    customer = customers.resolve(customer_id)
    if customer.status != Customer.Status.ACTIVE:
        raise Refused("Cette fiche client n'est plus active.", code="CLIENT_INACTIF")
    if customer.walk_in_establishment_id:
        raise Refused("Rien ne se retient d'un client de passage.", code="CLIENT_DE_PASSAGE")
    if customers.is_minor(customer, timezone.localdate()):
        raise Refused("Rien ne se retient d'un mineur.", code="CLIENT_MINEUR")
    return customer


def today(establishment_id) -> datetime.date:
    zone = Establishment.objects.values_list("timezone", flat=True).get(pk=establishment_id)
    return timezone.now().astimezone(ZoneInfo(zone or "UTC")).date()


def state(row) -> str:
    if row.confirmed_at:
        return STALE if row.confirmed_at < timezone.now() - CONFIRMED_FOR else DURABLE
    return TO_CONFIRM if row.observations >= TWICE else OBSERVED


def of(customer) -> list[dict]:
    """Ce qu'on sait d'un client, famille par famille ; la parole du client d'abord."""
    known = catalogue()
    order = {code: rank for rank, code in enumerate(known)}
    rows = CustomerPreference.objects.filter(customer=customer)
    return [
        {"row": row, "taste": known[row.code], "state": state(row)}
        for row in sorted(rows, key=lambda r: (r.source == Source.TEAM, order[r.code]))
    ]


def useful(customer, families, limit) -> list[dict]:
    """Pour l'accueil : les souhaits établis de ces familles, les plus sûrs d'abord."""
    kept = [
        found
        for found in of(customer)
        if found["taste"].family in families and found["row"].confirmed_at
    ]
    return sorted(kept, key=lambda found: found["state"] == STALE)[:limit]


def _locked(customer) -> None:
    Customer.objects.select_for_update().get(pk=customer.pk)


def record(customer_id, code, *, source, establishment_id, user_id=None) -> CustomerPreference:
    """Dite par le client, elle vaut tout de suite. Observée, elle attend une deuxième fois."""
    with transaction.atomic():
        customer, taste = subject(customer_id), _taste(code)
        _locked(customer)
        if taste.status != Status.ACTIVE:
            raise Refused("Cette préférence n'est pas en service.", code="PREFERENCE_RETIREE")
        if taste.client_only and source == Source.TEAM:
            raise Refused(
                "Cette préférence ne se note que si le client la demande.",
                code="PREFERENCE_DU_CLIENT",
            )
        row = CustomerPreference.objects.filter(customer=customer, code=code).first()
        if row is None:
            row = CustomerPreference(customer=customer, code=code, source=source)
        if source == Source.TEAM:
            day = today(establishment_id)
            if row.observed_on == day:
                raise Refused("Déjà observée aujourd'hui.", code="DEJA_OBSERVEE")
            row.observations, row.observed_on = row.observations + 1, day
            if row.confirmed_at:  # Vue à nouveau : elle est toujours vraie.
                row.confirmed_at = timezone.now()
        else:
            row.source, row.confirmed_at = source, timezone.now()
        row.establishment_id, row.author_id = establishment_id, user_id
        row.save()
        _changed(customer, "record", code=code, source=source)
    return row


def confirm(pk, *, user_id) -> None:
    with transaction.atomic():
        row = CustomerPreference.objects.select_for_update().get(pk=pk)
        if not row.confirmed_at and row.observations < TWICE:
            raise Refused(
                "Observée une seule fois : attendez de la revoir, ou demandez au client.",
                code="OBSERVATION_UNIQUE",
            )
        row.confirmed_at, row.author_id = timezone.now(), user_id
        row.save(update_fields=["confirmed_at", "author", "updated_at"])
        _changed(row.customer, "confirm", code=row.code)


def remove(pk) -> None:
    """Le client a changé d'avis, ou l'équipe s'est trompée."""
    with transaction.atomic():
        row = CustomerPreference.objects.select_for_update().get(pk=pk)
        _changed(row.customer, "remove", code=row.code)
        row.delete()


def merged(keep, drop) -> None:
    """La même des deux côtés n'en fait qu'une : la parole du client l'emporte."""
    ours = {row.code: row for row in CustomerPreference.objects.filter(customer=keep)}
    for row in CustomerPreference.objects.filter(customer=drop):
        twin = ours.get(row.code)
        if twin is None:
            row.customer = keep
            row.save(update_fields=["customer", "updated_at"])
            continue
        if twin.source == Source.TEAM:
            twin.source = row.source
        # Deux fiches observées le même jour : une seule observation.
        if row.observed_on and row.observed_on != twin.observed_on:
            twin.observations += row.observations
        twin.observations = max(twin.observations, row.observations)
        twin.observed_on = max(filter(None, (twin.observed_on, row.observed_on)), default=None)
        twin.confirmed_at = max(filter(None, (twin.confirmed_at, row.confirmed_at)), default=None)
        row.delete()
        twin.save()

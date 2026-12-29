"""Historique du client : les faits des autres modules, recopiés et rejouables (section 3).

Un message dit seulement quel objet a changé. L'historique redemande alors au module d'origine ce
que cet objet raconte aujourd'hui, et remplace ce qu'il en savait : un message rejoué, une
correction et une reconstruction suivent le même chemin, donc donnent le même résultat.
"""

import datetime
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from django.db import connection, transaction

from apps.core.context import tenant_context
from apps.core.services import events, modules
from apps.events.services import history as feasts
from apps.pms.services import history as hotel
from apps.pms.services.folios import FOLIO_ORIGIN
from apps.pos.services import history as restaurant
from apps.socle.models import Customer
from apps.socle.services import customers as customer_files
from apps.socle.services import history as pieces

from ..models import CustomerFact, CustomerMetric, CustomerProfile
from . import measures

Kind = CustomerFact.Kind
Status = Customer.Status
CRM = "crm"
BATCH = 200


@dataclass(frozen=True)
class Found:
    """Un fait raconté par son module."""

    kind: str
    customer_id: UUID
    establishment_id: UUID
    occurred_on: datetime.date
    starts_on: datetime.date | None = None
    ends_on: datetime.date | None = None
    reference: str = ""
    detail: str = ""
    origin: str = ""
    item_ref: str = ""
    done: bool = True
    main: bool = True
    nights: int = 0
    covers: int = 0
    amount: Decimal | None = None
    currency: str = ""
    base_amount: Decimal | None = None
    payer_id: UUID | None = None
    reverses: str = ""


COPIED = [name for name in Found.__dataclass_fields__ if name != "customer_id"]


def _of_piece(ref) -> list[dict]:
    """La facture compte pour son payeur ; le client logé voit ce qu'un autre a pris en charge."""
    rows = pieces.of_piece(ref)
    for row in list(rows):
        origin, origin_id = row.pop("origin_type"), row.pop("origin_id")
        guest = hotel.folio_guest(origin_id) if origin == FOLIO_ORIGIN else None
        if guest and guest != row["customer_id"]:
            rows.append(
                {**row, "kind": Kind.COVERED, "customer_id": guest, "payer_id": row["customer_id"]}
            )
    return rows


# Module d'origine : ses objets, et ce que chacun raconte.
SOURCES = {
    "pms": (hotel.reservation_ids, hotel.of_reservation),
    "pos": (restaurant.order_ids, restaurant.of_order),
    "events": (feasts.booking_ids, feasts.of_booking),
    "socle": (pieces.piece_ids, _of_piece),
}


def _active(establishment_id) -> bool:
    return modules.situation().state(establishment_id, CRM) == modules.State.ACTIVE


def _people(ids) -> dict:
    """La fiche qui porte aujourd'hui chaque client ; vide pour une personne anonymisée."""
    found = {}
    for pk in set(ids):
        customer = customer_files.resolve(pk)
        found[pk] = None if customer.status == Status.ANONYMISED else customer
    return found


def _told(module, ref) -> tuple[dict, list]:
    """Les faits de cet objet par client, puis ceux des personnes anonymisées. Un enfant n'a pas de
    profil (RG-PRF-06), une vente au client de passage non plus."""
    rows = [Found(**row) for row in SOURCES[module][1](ref)]
    people = _people([pk for row in rows for pk in (row.customer_id, row.payer_id) if pk])
    told, nameless = {}, []
    for row in rows:
        customer, payer = people[row.customer_id], people.get(row.payer_id)
        values = {name: getattr(row, name) for name in COPIED}
        values["payer_id"] = payer and payer.pk
        if customer is None:
            nameless.append(values)
        elif customer.walk_in_establishment_id or customer_files.is_minor(
            customer, row.occurred_on
        ):
            continue
        elif row.kind == Kind.COVERED and payer == customer:
            continue
        else:
            kept = told.get((row.kind, customer.pk))
            if kept is None or (values["main"] and not kept["main"]):
                told[row.kind, customer.pk] = values
    return told, nameless


def _shape(values) -> tuple:
    return tuple(values[name] for name in COPIED)


def _known(fact) -> tuple:
    return _shape({name: getattr(fact, name) for name in COPIED})


def lock(establishment_id) -> None:
    """Deux messages du même hôtel écrivent l'un après l'autre."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"crm:{establishment_id}"]
        )


def sync(module, ref) -> bool:
    """Aligne l'historique sur ce que cet objet raconte. Vrai si quelque chose a changé."""
    ref = str(ref)
    with transaction.atomic():
        before = CustomerFact.objects.filter(source_module=module, source_ref=ref)
        rows = SOURCES[module][1](ref)
        places = {row["establishment_id"] for row in rows} or set(
            before.values_list("establishment_id", flat=True)
        )
        if not places or not all(_active(pk) for pk in places):
            return False
        for pk in sorted(places, key=str):
            lock(pk)
        told, nameless = _told(module, ref)  # Relu après l'attente.
        old = list(before.select_related("profile"))
        same = Counter((f.profile and f.profile.customer_id, _known(f)) for f in old)
        now = Counter((pk, _shape(values)) for (_, pk), values in told.items())
        now.update((None, _shape(values)) for values in nameless)
        if same == now:
            return False
        touched = {(f.profile_id, f.establishment_id) for f in old if f.profile_id}
        before.delete()
        fresh = [CustomerFact(source_module=module, source_ref=ref, **v) for v in nameless]
        for (_, customer_id), values in told.items():
            profile, _ = CustomerProfile.objects.get_or_create(customer_id=customer_id)
            fresh.append(
                CustomerFact(source_module=module, source_ref=ref, profile=profile, **values)
            )
            touched.add((profile.pk, values["establishment_id"]))
        for fact in fresh:
            fact.save()
        measures.refresh(touched)
        events.emit("crm.changed")
    return True


# Messages des autres modules (13.3).


def on_reservation(event) -> None:
    sync("pms", event.payload["reservation_id"])


def on_order(event) -> None:
    sync("pos", event.payload["order_id"])


def on_booking(event) -> None:
    sync("events", event.payload["booking_id"])


def on_piece(event) -> None:
    sync("socle", event.payload["invoice_id"])
    # Addition refaite au nom d'un client : on sait maintenant qui est venu.
    if event.payload["origin_type"] == restaurant.BILL_ORIGIN:
        order_id = restaurant.order_of_bill(event.payload["origin_id"])
        if order_id:
            sync("pos", order_id)


# Reconstruction (RG-PRF-07).


def rebuild(organisation_id, establishment_id) -> int:
    """Refait l'historique d'un établissement depuis ses modules actifs, lot par lot. Un module
    éteint garde les faits déjà connus. Renvoie le nombre d'objets dont l'histoire a changé."""
    changed = 0
    with tenant_context(organisation_id=organisation_id):
        if not _active(establishment_id):
            return 0
        situation = modules.situation()
        todo = {
            module: [str(pk) for pk in listed(establishment_id)]
            for module, (listed, _) in SOURCES.items()
            if module == "socle" or situation.state(establishment_id, module) in modules.LIVE
        }
        for module, refs in todo.items():
            alive = set(refs)
            known = CustomerFact.objects.filter(
                establishment_id=establishment_id, source_module=module
            ).values_list("source_ref", flat=True)
            refs += sorted(set(known) - alive)
    for module, refs in todo.items():
        for start in range(0, len(refs), BATCH):
            with tenant_context(organisation_id=organisation_id):
                changed += sum(sync(module, ref) for ref in refs[start : start + BATCH])
    return changed


def start_rebuild(establishment_id) -> None:
    """Dès que la transaction en cours est validée."""
    from apps.core.context import current

    from ..tasks import rebuild_history

    organisation_id = str(current().organisation_id)
    transaction.on_commit(lambda: rebuild_history.delay(organisation_id, str(establishment_id)))


# Fusion et anonymisation, dans la transaction du Socle.


def merged(keep, drop) -> None:
    """Réunit les faits ; un séjour où les deux fiches logeaient n'en fait qu'un (RG-PRF-04)."""
    CustomerFact.objects.filter(payer=drop).update(payer=keep)
    old = CustomerProfile.objects.filter(customer=drop).first()
    if old is not None:
        profile, _ = CustomerProfile.objects.get_or_create(customer=keep)
        ours = {(f.source_module, f.source_ref, f.kind): f for f in profile.facts.all()}
        for fact in old.facts.all():
            twin = ours.get((fact.source_module, fact.source_ref, fact.kind))
            if twin is None:
                fact.profile = profile
                fact.save(update_fields=["profile", "updated_at"])
                continue
            if fact.main and not twin.main:
                twin.main = True
                twin.save(update_fields=["main", "updated_at"])
            fact.delete()
        old.delete()
    # Ce que l'une des fiches payait pour l'autre, elle le paie maintenant pour elle-même.
    CustomerFact.objects.filter(kind=Kind.COVERED, payer=keep, profile__customer=keep).delete()
    _refresh(keep)


def _refresh(customer) -> None:
    profile = CustomerProfile.objects.filter(customer=customer).first()
    if profile is not None:
        places = set(profile.facts.values_list("establishment_id", flat=True)) | set(
            CustomerMetric.objects.filter(profile=profile).values_list(
                "establishment_id", flat=True
            )
        )
        measures.refresh({(profile.pk, pk) for pk in places})


def anonymised(customer) -> None:
    """Les faits restent, sans lien avec la personne (RG-PRF-05)."""
    CustomerFact.objects.filter(payer=customer).update(payer=None)
    CustomerFact.objects.filter(profile__customer=customer).update(profile=None)
    CustomerProfile.objects.filter(customer=customer).delete()

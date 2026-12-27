"""Lots de lavage (EF-LAU-02, 6.3 et 12.3) : préparer, envoyer, recevoir, clore.

Le linge parti reste compté dans son lieu de lavage, et il appartient au lot : aucun autre geste
ne l'y reprend (`movements.held`). Un manquant y reste, à réclamer, jusqu'à son retour ou sa perte.
"""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, notifications, parameters, sequences
from apps.core.services.legal_entities import VersionConflict
from apps.socle.services import money

from ..models import Batch, BatchLine, Cause, Discard, LinenType, Movement, Place, PriceBasis, State
from . import common, discards, movements, programs

MANAGE = "laundry_batch.manage"
SEQUENCE = "laundry_batch"
Status = Batch.Status
# Fenêtre du taux de perte affiché au tableau.
WINDOW = 90
RETURNED, LOST = OUTCOMES = ("rendu", "perdu")


# Lecture.


def pending(establishment_id) -> list[str]:
    rows = Batch.objects.filter(establishment_id=establishment_id, status__in=Batch.OUT)
    return [
        f"Lot de lavage {row} ({row.carrier})"
        for row in rows.select_related("to_place").order_by("number")
    ]


def late(rows):
    """Partis, et pas revenus à la date prévue."""
    return rows.filter(status=Status.SENT, due_at__lt=timezone.now())


def is_late(batch) -> bool:
    return batch.status == Status.SENT and batch.due_at < timezone.now()


def loss(line) -> dict:
    """Ce que deviennent les manquants d'une ligne : revenus, perdus, en attente, à réclamer."""
    done = waiting = 0
    for row in line.discards.all():
        if row.cause == Cause.LOST:
            done += row.quantity if row.status == Discard.Status.DONE else 0
            waiting += row.quantity if row.status == Discard.Status.WAITING else 0
    missing = line.missing or 0
    return {
        "found": line.found,
        "lost": done,
        "waiting": waiting,
        "to_claim": missing - line.found - done - waiting,
    }


def expected_cost(batch, currency) -> Decimal | None:
    """Au prix convenu, sur ce qui est parti ; inconnu sans prix, ou sans poids au kilo."""
    if not batch.price_basis:
        return None
    if batch.price_basis == PriceBasis.KILO:
        base = batch.weight
    else:
        base = sum(line.sent for line in batch.lines.all())
    return None if base is None else money.quantize(base * batch.unit_price, currency)


def watch(establishment_id) -> dict:
    """Pour le tableau du linge : retards, pièces à réclamer, taux de perte par laveur."""
    rows = Batch.objects.filter(establishment_id=establishment_id)
    lines = BatchLine.objects.filter(batch__establishment_id=establishment_id)
    claimed = lines.filter(batch__status=Status.RECEIVED, missing__gt=0)
    totals = defaultdict(lambda: {"sent": 0, "missing": 0, "damaged": 0})
    since = timezone.now() - timedelta(days=WINDOW)
    for line in lines.filter(batch__received_at__gte=since).select_related("batch__to_place"):
        total = totals[line.batch.carrier]
        total["sent"] += line.sent
        total["missing"] += line.missing - line.found
        total["damaged"] += line.damaged
    limit = parameters.get(common.LOSS_ALERT, establishment_id)
    losses = []
    for name, total in sorted(totals.items()):
        percent = Decimal(100 * total["missing"]) / total["sent"]
        losses.append(
            {
                "name": name,
                **total,
                "percent": str(percent.quantize(Decimal("0.1"))),
                "high": bool(limit) and percent >= limit,
            }
        )
    return {
        "late_batches": late(rows).count(),
        "to_claim": sum(loss(line)["to_claim"] for line in claimed.prefetch_related("discards")),
        "losses": losses,
    }


# Préparation.


def _kind(establishment_id, pk, state, message) -> Place:
    place = common.known(Place, establishment_id, pk, "Lieu")
    if place.state != state:
        raise Refused(message, code="LIEU_INADAPTE")
    return place


def _write(batch, lines, values) -> None:
    wanted = {row["linen_type_id"]: row["quantity"] for row in lines}
    if not wanted:
        raise Refused("Indiquez au moins un type de linge.", code="LIGNES_OBLIGATOIRES")
    if len(wanted) != len(lines):
        raise Refused("Un type de linge est présent deux fois.", code="ELEMENT_EN_DOUBLE")
    here = batch.establishment_id
    batch.from_place = _kind(
        here, values["from_place_id"], State.DIRTY, "Un lot part d'un lieu de linge sale."
    )
    batch.to_place = _kind(
        here, values["to_place_id"], State.WASHING, "Un lot part vers un lieu de lavage."
    )
    batch.weight, batch.due_at = values.get("weight"), values.get("due_at")
    batch.note = common.text(values.get("note"))
    batch.save()
    batch.lines.all().delete()
    for pk, quantity in wanted.items():
        linen_type = common.known(LinenType, here, pk, "Type de linge")
        BatchLine.objects.create(batch=batch, linen_type=linen_type, sent=quantity)


def create(establishment_id, *, lines, **values) -> Batch:
    with transaction.atomic():
        batch = Batch(
            establishment_id=establishment_id,
            number=sequences.take(establishment_id, SEQUENCE)[0],
            created_by_id=current().user_id,
        )
        _write(batch, lines, values)
        audit.record("laundry_batch.create", batch, after=_trace(batch))
        common.changed()
    return batch


def _trace(batch) -> dict:
    return {
        "number": batch.number,
        "to": batch.to_place.name,
        "lines": [f"{row.sent} × {row.linen_type}" for row in _lines(batch)],
    }


def _lines(batch) -> list[BatchLine]:
    return list(batch.lines.select_related("linen_type").order_by("linen_type_id"))


def _at(batch_id, status, expected_version=None) -> Batch:
    """Le lot verrouillé, s'il est à cette étape."""
    batch = Batch.objects.select_for_update().get(pk=batch_id)
    if batch.status in (Status.CLOSED, Status.CANCELLED):
        raise Refused("Ce lot est clos ou annulé.", code="LOT_CLOS")
    if expected_version is not None and batch.version != expected_version:
        raise VersionConflict
    if batch.status != status:
        raise Refused("Ce lot n'est plus à cette étape. Rechargez la page.", code="LOT_AVANCE")
    return batch


def _with_types(batch_id) -> dict:
    """Les types se verrouillent avant le lot, comme dans chaque geste."""
    found = Batch.objects.get(pk=batch_id)
    ids = list(found.lines.values_list("linen_type_id", flat=True))
    return movements.lock_types(found.establishment_id, ids)


def update(batch_id, *, expected_version, lines, **values) -> Batch:
    with transaction.atomic():
        batch = _at(batch_id, Status.DRAFT, expected_version)
        before = _trace(batch)
        batch.version += 1
        _write(batch, lines, values)
        audit.record("laundry_batch.edit", batch, before=before, after=_trace(batch))
        common.changed()
    return batch


def cancel(batch_id, *, reason) -> Batch:
    """Avant le départ seulement : un lot parti se reçoit."""
    reason = common.needed(reason, "Indiquez pourquoi le lot est annulé.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        batch = _at(batch_id, Status.DRAFT)
        batch.status, batch.reason, batch.version = Status.CANCELLED, reason, batch.version + 1
        batch.save()
        audit.record("laundry_batch.cancel", batch, after={"reason": reason})
        common.changed()
    return batch


# Départ et retour.


def _move(batch, linen_type, quantity, *, source, target, **values) -> None:
    if quantity:
        movements.write(
            linen_type,
            kind=Movement.Kind.MOVE,
            quantity=quantity,
            from_place=source,
            to_place=target,
            owned=source.pk == batch.to_place_id,
            note=f"Lot {batch.number}",
            source_type=movements.BATCH,
            source_id=batch.pk,
            **values,
        )


def send(batch_id, *, expected_version) -> Batch:
    """Le linge quitte le sale ; le prestataire et son prix sont ceux de ce moment."""
    with transaction.atomic():
        types = _with_types(batch_id)
        batch = _at(batch_id, Status.DRAFT, expected_version)
        here = batch.establishment_id
        places = {
            pk: movements.lock_place(here, pk)
            for pk in sorted((batch.from_place_id, batch.to_place_id), key=str)
        }
        source, target = places[batch.from_place_id], places[batch.to_place_id]
        if source.state != State.DIRTY or target.state != State.WASHING:
            raise Refused(
                "Un lieu de ce lot a changé d'état : corrigez le lot.", code="LIEU_INADAPTE"
            )
        now = timezone.now()
        if batch.due_at is None or batch.due_at <= now:
            raise Refused(
                "Indiquez quand le linge doit revenir : une date à venir.",
                code="RETOUR_OBLIGATOIRE",
            )
        if target.price_basis == PriceBasis.KILO and batch.weight is None:
            raise Refused(
                f"« {target.provider_name} » facture au kilo : pesez le lot.",
                code="POIDS_OBLIGATOIRE",
            )
        for line in _lines(batch):
            common.known(LinenType, here, line.linen_type_id, "Type de linge")
            _move(batch, types[line.linen_type_id], line.sent, source=source, target=target)
        batch.provider_ref, batch.provider_name = target.provider_ref, target.provider_name
        batch.price_basis, batch.unit_price = target.price_basis, target.unit_price
        batch.status, batch.version = Status.SENT, batch.version + 1
        batch.sent_at, batch.sent_by_id = now, current().user_id
        batch.save()
        audit.record("laundry_batch.send", batch, after=_trace(batch))
        common.changed()
    return batch


RETURN_STATES = {
    "clean": (State.CLEAN, "Le linge propre se range dans un lieu de linge propre."),
    "rewash": (State.DIRTY, "Le linge à relaver retourne dans un lieu de linge sale."),
    "damaged": (State.REPAIR, "Le linge abîmé va dans un lieu de réparation."),
}


def _balanced(lines, rows) -> None:
    """RG-LIN-03 : ce qui revient et ce qui manque font ce qui est parti."""
    if set(rows) != {line.pk for line in lines}:
        raise Refused("Comptez chaque type de linge du lot.", code="LOT_INCOHERENT")
    for line in lines:
        row = rows[line.pk]
        total = row["clean"] + row["rewash"] + row["damaged"] + row["missing"]
        if total != line.sent or (row["extra"] and row["missing"]):
            raise Refused(
                f"{line.linen_type} : {line.sent} pièce(s) envoyée(s), {total} expliquée(s).",
                code="LOT_INCOHERENT",
            )


def receive(batch_id, *, expected_version, lines, scrap_damaged=True, **places) -> Batch:
    """`lines` : [{line_id, clean, rewash, damaged, missing, extra}] ; `places` : clean_place_id,
    rewash_place_id, damaged_place_id, chacun obligatoire s'il reçoit du linge.

    Le linge abîmé va en réparation ; `scrap_damaged` demande aussi sa sortie."""
    rows = {row["line_id"]: {"extra": 0, **row} for row in lines}
    with transaction.atomic():
        types = _with_types(batch_id)
        batch = _at(batch_id, Status.SENT, expected_version)
        found = _lines(batch)
        _balanced(found, rows)
        targets = _targets(batch, rows.values(), places)
        batch.status, batch.version = Status.RECEIVED, batch.version + 1
        batch.received_at, batch.received_by_id = timezone.now(), current().user_id
        for line in found:
            row, linen_type = rows[line.pk], types[line.linen_type_id]
            for kind in RETURN_STATES:
                _move(batch, linen_type, row[kind], source=batch.to_place, target=targets.get(kind))
            for field in (*RETURN_STATES, "missing", "extra"):
                setattr(line, field, row[field])
            line.save()
        batch.save()
        if scrap_damaged:
            _scrap(batch, found, targets)
        audit.record(
            "laundry_batch.receive",
            batch,
            after={
                "lines": [
                    f"{r.linen_type} : {r.clean} propre, {r.rewash} à relaver, {r.damaged} abîmé,"
                    f" {r.missing} manquant, {r.extra} en trop"
                    for r in found
                ]
            },
        )
        _tell(batch, found)
        common.changed()
    return batch


def _targets(batch, rows, places) -> dict:
    wanted = {}
    for kind, (state, message) in RETURN_STATES.items():
        if any(row[kind] for row in rows):
            pk = places.get(f"{kind}_place_id")
            if pk is None:
                raise Refused(message, code="LIEU_OBLIGATOIRE")
            wanted[kind] = _kind(batch.establishment_id, pk, state, message)
    locked = {
        pk: movements.lock_place(batch.establishment_id, pk)
        for pk in sorted({place.pk for place in wanted.values()}, key=str)
    }
    return {kind: locked[place.pk] for kind, place in wanted.items()}


def _scrap(batch, lines, targets) -> None:
    for line in lines:
        if line.damaged:
            discards.request(
                batch.establishment_id,
                gesture_id=uuid4(),
                linen_type_id=line.linen_type_id,
                place_id=targets["damaged"].pk,
                quantity=line.damaged,
                cause=Cause.WORN,
                reason=f"Abîmé au lavage, lot {batch.number}",
                batch_line=line,
            )


def _tell(batch, lines) -> None:
    """Manquants et excédent : un responsable le sait tout de suite."""
    missing, extra = sum(r.missing for r in lines), sum(r.extra for r in lines)
    for kind, quantity in (("missing", missing), ("extra", extra)):
        if quantity:
            notifications.notify_holders(
                discards.APPROVE,
                batch.establishment_id,
                f"laundry.batch_{kind}",
                number=batch.number,
                carrier=batch.carrier,
                quantity=quantity,
            )


def settle(
    batch_id, *, gesture_id, line_id, outcome, quantity, clean_place_id=None, reason=""
) -> Batch:
    """La réponse du laveur : des manquants reviennent, propres, ou passent en perte."""
    with transaction.atomic():
        types = _with_types(batch_id)
        if (
            Movement.objects.filter(gesture_id=gesture_id).exists()
            or Discard.objects.filter(gesture_id=gesture_id).exists()
        ):
            return Batch.objects.get(pk=batch_id)
        batch = _at(batch_id, Status.RECEIVED)
        line = batch.lines.select_related("linen_type").prefetch_related("discards").get(pk=line_id)
        left = loss(line)["to_claim"]
        if quantity > left:
            raise Refused(
                f"{line.linen_type} : il reste {left} pièce(s) à réclamer.", code="LOT_INCOHERENT"
            )
        if outcome == RETURNED:
            state, message = RETURN_STATES["clean"]
            if clean_place_id is None:
                raise Refused(message, code="LIEU_OBLIGATOIRE")
            place = _kind(batch.establishment_id, clean_place_id, state, message)
            _move(
                batch,
                types[line.linen_type_id],
                quantity,
                source=batch.to_place,
                target=movements.lock_place(batch.establishment_id, place.pk),
                gesture_id=gesture_id,
            )
            line.found += quantity
            line.save()
        else:
            discards.request(
                batch.establishment_id,
                gesture_id=gesture_id,
                linen_type_id=line.linen_type_id,
                place_id=batch.to_place_id,
                quantity=quantity,
                cause=Cause.LOST,
                reason=reason,
                batch_line=line,
            )
        batch.version += 1
        batch.save()
        audit.record(
            "laundry_batch.settle",
            batch,
            after={"linen": str(line.linen_type), "outcome": outcome, "quantity": quantity},
        )
        common.changed()
    return batch


def obstacles(batch) -> list[str]:
    """Ce qui empêche de clore : un manquant sans réponse, une sortie sans accord."""
    found = []
    for line in batch.lines.select_related("linen_type").prefetch_related("discards"):
        left = loss(line)["to_claim"]
        if left:
            found.append(f"{line.linen_type} : {left} pièce(s) à réclamer")
        waiting = sum(d.quantity for d in line.discards.all() if d.status == Discard.Status.WAITING)
        if waiting:
            found.append(f"{line.linen_type} : sortie de {waiting} pièce(s) à approuver")
    return found


def close(batch_id, *, expected_version, program_id=None, weight=None, **washing) -> Batch:
    """`washing` : cycles, warehouse_id et products du programme suivi (6.5)."""
    with transaction.atomic():
        batch = _at(batch_id, Status.RECEIVED, expected_version)
        if left := obstacles(batch):
            raise Refused(f"Réglez d'abord : {' ; '.join(left[:5])}.", code="LOT_INCOHERENT")
        if weight is not None and batch.weight is None:
            batch.weight = weight
        if program_id is not None:
            programs.consume(batch, program_id, **washing)
        batch.status, batch.version = Status.CLOSED, batch.version + 1
        batch.closed_at, batch.closed_by_id = timezone.now(), current().user_id
        batch.save()
        audit.record(
            "laundry_batch.close",
            batch,
            after={
                "program": batch.program_name,
                "products": [f"{p.used:f} {p.unit} {p.name}" for p in batch.products.all()],
            },
        )
        lines = [line for line in _lines(batch) if line.missing or line.damaged]
        domain_events.publish(
            "laundry.batch_closed",
            {
                "batch_id": str(batch.pk),
                "establishment_id": str(batch.establishment_id),
                "number": batch.number,
                "gaps": [
                    {
                        "linen": str(line.linen_type),
                        "missing": line.missing - line.found,
                        "damaged": line.damaged,
                    }
                    for line in lines
                ],
            },
            producer="laundry",
        )
        common.changed()
    return batch


def loss_cost(batch, currency) -> Decimal | None:
    """Coût de remplacement du linge perdu ou sorti ; inconnu si un type n'en a pas."""
    rows = Movement.objects.filter(
        pk__in=Discard.objects.filter(batch_line__batch=batch, movement__isnull=False).values(
            "movement_id"
        ),
        reversal=None,
    )
    if rows.filter(unit_cost=None).exists():
        return None
    total = sum((row.quantity * row.unit_cost for row in rows), Decimal(0))
    return money.quantize(total, currency)


def warn_late() -> int:
    """Prévient une fois qu'un lot n'est pas revenu à la date prévue."""
    count = 0
    with transaction.atomic():
        rows = late(Batch.objects.filter(late_warned_at=None)).select_related("to_place")
        for batch in rows.select_for_update(of=("self",), skip_locked=True):
            if not common.active(batch.establishment_id, "laundry"):
                continue
            notifications.notify_holders(
                MANAGE,
                batch.establishment_id,
                "laundry.batch_late",
                number=batch.number,
                carrier=batch.carrier,
            )
            batch.late_warned_at = timezone.now()
            batch.save(update_fields=["late_warned_at", "updated_at"])
            count += 1
    return count

"""Inventaire du linge, lieu par lieu (6.4).

Le linge ne s'arrête pas pendant qu'on le compte : chaque ligne garde ce que le lieu annonçait à
l'instant du comptage, et seul l'écart s'applique à la validation.
"""

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, notifications
from apps.core.services.legal_entities import VersionConflict

from ..models import Balance, Count, CountLine, LinenType, ListStatus, Movement, Place, State
from . import common, movements

APPROVE = "linen.approve_count"
SOURCE = "linen_count"
Status = Count.Status


def pending(establishment_id) -> list[str]:
    rows = Count.objects.filter(establishment_id=establishment_id, status__in=Count.ONGOING)
    return [f"{row} ({row.place})" for row in rows.select_related("place").order_by("number")]


def open_count(establishment_id, *, place_id) -> Count:
    """La feuille reprend le linge annoncé dans ce lieu ; un autre type s'ajoute en comptant."""
    with transaction.atomic():
        Establishment.objects.select_for_update().get(pk=establishment_id)
        place = common.known(Place, establishment_id, place_id, "Lieu")
        place = Place.objects.select_for_update().get(pk=place.pk)
        if place.counts.filter(status__in=Count.ONGOING).exists():
            raise Refused(
                f"Un inventaire est déjà en cours dans « {place} ».", code="INVENTAIRE_OUVERT"
            )
        last = Count.objects.filter(establishment_id=establishment_id).aggregate(n=Max("number"))
        count = Count.objects.create(
            establishment_id=establishment_id,
            place=place,
            number=(last["n"] or 0) + 1,
            opened_by_id=current().user_id,
        )
        for balance in Balance.objects.filter(place=place, quantity__gt=0):
            CountLine.objects.create(count=count, linen_type_id=balance.linen_type_id)
        audit.record("linen_count.open", count, after={"place": place.name})
        common.changed()
    return count


def _ongoing(count_id, *statuses, expected_version=None) -> Count:
    count = Count.objects.select_for_update().get(pk=count_id)
    if expected_version is not None and count.version != expected_version:
        raise VersionConflict
    if count.status not in statuses:
        raise Refused(
            "Cet inventaire n'est plus à cette étape. Rechargez la page.", code="INVENTAIRE_FIGE"
        )
    return count


def save_lines(count_id, lines) -> Count:
    """`lines` : [{linen_type_id, counted, note}]. `counted` vide : le type redevient non compté.

    Une fois le comptage fini, seuls les motifs se complètent.
    """
    ids = [row["linen_type_id"] for row in lines]
    if len(set(ids)) != len(ids):
        raise Refused("Un type de linge est présent deux fois.", code="ELEMENT_EN_DOUBLE")
    with transaction.atomic():
        found = Count.objects.get(pk=count_id)
        types = movements.lock_types(found.establishment_id, ids)
        count = _ongoing(count_id, *Count.ONGOING)
        known = {row.linen_type_id: row for row in count.lines.all()}
        for row in lines:
            pk = row["linen_type_id"]
            line = known.get(pk)
            if count.status == Status.SUBMITTED:
                if line is None or ("counted" in row and row["counted"] != line.counted):
                    raise Refused(
                        "Le comptage est fini : seul le motif se complète.", code="INVENTAIRE_FIGE"
                    )
            else:
                if line is None:
                    common.known(LinenType, count.establishment_id, pk, "Type de linge")
                    line = CountLine(count=count, linen_type_id=pk)
                if "counted" in row:
                    _count(line, row["counted"], types[pk], count.place)
            line.note = common.text(row.get("note", line.note))
            line.save()
        common.changed()
    return count


def _count(line, counted, linen_type, place) -> None:
    line.counted = counted
    if counted is None:
        line.expected = line.counted_by = line.counted_at = None
        return
    line.expected = movements.quantity_in(linen_type, place)
    if place.state == State.IN_SERVICE:
        # Les uniformes remis sont sur les personnes : ils ne se comptent pas ici.
        line.expected = movements.free(linen_type, place)
    line.counted_by_id, line.counted_at = current().user_id, timezone.now()


def submit(count_id) -> Count:
    """Fin du comptage : les écarts s'affichent et un responsable est prévenu."""
    with transaction.atomic():
        count = _ongoing(count_id, Status.OPEN)
        if not count.lines.exclude(counted=None).exists():
            raise Refused("Comptez au moins un type de linge.", code="COMPTAGE_VIDE")
        count.status, count.version = Status.SUBMITTED, count.version + 1
        count.submitted_at, count.submitted_by_id = timezone.now(), current().user_id
        count.save()
        audit.record("linen_count.submit", count)
        notifications.notify_holders(
            APPROVE,
            count.establishment_id,
            "laundry.count_ready",
            number=count.number,
            place=count.place.name,
        )
        common.changed()
    return count


def reopen(count_id, *, expected_version) -> Count:
    with transaction.atomic():
        count = _ongoing(count_id, Status.SUBMITTED, expected_version=expected_version)
        count.status, count.version = Status.OPEN, count.version + 1
        count.save()
        audit.record("linen_count.reopen", count)
        common.changed()
    return count


def _close(count, status, reason="") -> None:
    count.status, count.version, count.reason = status, count.version + 1, reason
    count.closed_at, count.closed_by_id = timezone.now(), current().user_id
    count.save()


def counted_by(count) -> set:
    """Qui a compté ou remis la feuille : ces personnes ne la valident pas (16.5)."""
    people = set(count.lines.values_list("counted_by_id", flat=True))
    return (people | {count.submitted_by_id}) - {None}


def approve(count_id, *, expected_version) -> Count:
    """Chaque écart devient un mouvement."""
    with transaction.atomic():
        found = Count.objects.get(pk=count_id)
        ids = list(found.lines.values_list("linen_type_id", flat=True))
        types = movements.lock_types(found.establishment_id, ids)
        count = _ongoing(count_id, Status.SUBMITTED, expected_version=expected_version)
        if current().user_id in counted_by(count):
            raise Refused(
                "Vous avez participé au comptage : une autre personne le valide.",
                code="AUTEUR_DE_LA_DEMANDE",
            )
        lines = [
            line
            for line in count.lines.exclude(counted=None).order_by("linen_type_id")
            if line.counted != line.expected
        ]
        limit = common.threshold(count.establishment_id)
        silent = [
            str(types[line.linen_type_id])
            for line in lines
            if abs(line.counted - line.expected) > limit and not line.note
        ]
        if silent:
            raise Refused(
                f"Expliquez l'écart de : {', '.join(silent[:5])}.", code="MOTIF_OBLIGATOIRE"
            )
        for line in lines:
            _adjust(count, line, types[line.linen_type_id])
        _close(count, Status.APPROVED)
        audit.record("linen_count.approve", count, after={"gaps": len(lines)})
        common.changed()
    return count


def _adjust(count, line, linen_type) -> None:
    gap = line.counted - line.expected
    if gap > 0 and linen_type.status != ListStatus.ACTIVE:
        raise Refused(f"« {linen_type} » est archivé : réactivez-le.", code="ELEMENT_INCONNU")
    movements.write(
        linen_type,
        kind=Movement.Kind.COUNT,
        quantity=abs(gap),
        from_place=count.place if gap < 0 else None,
        to_place=count.place if gap > 0 else None,
        note=line.note or str(count),
        unit_cost=linen_type.replacement_cost,
        source_type=SOURCE,
        source_id=count.pk,
    )


def cancel(count_id, *, reason) -> Count:
    reason = common.needed(
        reason, "Indiquez pourquoi l'inventaire est annulé.", "MOTIF_OBLIGATOIRE"
    )
    with transaction.atomic():
        count = _ongoing(count_id, *Count.ONGOING)
        _close(count, Status.CANCELLED, reason)
        audit.record("linen_count.cancel", count, after={"reason": reason})
        common.changed()
    return count

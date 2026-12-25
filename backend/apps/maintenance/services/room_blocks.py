"""Blocage d'une chambre pour un ordre (section 4.6).

Seul l'hébergement retire une chambre de la vente (M3). L'ordre demande ; l'hébergement accepte,
nomme les réservations à réaffecter, ou répond que la chambre est occupée. Il tient aussi la liste
de ceux qui retiennent la chambre : elle revient à la vente avec le dernier.
"""

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, modules, notifications

from ..models import BlockedPeriod, Location, RoomBlock, WorkOrder
from . import common

PMS = "pms"
# Reçoit la liste des réservations à réaffecter.
RECEPTION = "reservation.edit"
# Décide d'un changement de chambre ou d'une attente.
DECIDES = "room.block"
Status = RoomBlock.Status


def holder(order) -> str:
    return f"maintenance:{order.pk}"


def of_order(order) -> RoomBlock | None:
    return RoomBlock.objects.filter(order=order).first()


def wanted(order) -> bool:
    """L'ordre retient une chambre, ou attend de le faire."""
    row = of_order(order)
    return row is not None and row.status not in (Status.LIFTED, Status.EXPIRED)


def pending(establishment_id) -> list[str]:
    rows = RoomBlock.objects.filter(
        order__establishment_id=establishment_id, status=Status.BLOCKED
    ).select_related("order__location")
    return [f"{r.order.location.name} hors service pour {r.order.number}" for r in rows]


def day_of(establishment_id):
    """Journée de l'hébergement : elle n'avance qu'à sa clôture, et décide des nuits vendues."""
    from apps.pms.services import rooms

    return rooms.today(establishment_id)


def _facts(row) -> dict:
    return {"number": row.order.number, "place": row.order.location.name}


def ask(order_id, *, start_date=None, end_date=None) -> WorkOrder:
    """Demande le blocage, ou change ses dates. Rejouable : une seule mise hors service."""
    with transaction.atomic():
        order = common.locked(WorkOrder, order_id)
        if order.status not in (*WorkOrder.LIVE, WorkOrder.Status.DONE):
            raise Refused("Cet ordre est clos : créez un nouvel ordre lié.", code="ORDRE_FERME")
        place = order.location
        state = modules.situation().state(order.establishment_id, PMS)
        if not _is_room(place) or state == modules.State.INACTIVE:
            raise Refused(
                "Ce lieu n'est pas une chambre de l'hébergement : cochez « lieu indisponible ».",
                code="PAS_UNE_CHAMBRE",
            )
        today = day_of(order.establishment_id)
        row = of_order(order)
        begun = row is not None and row.status == Status.BLOCKED and row.start_date <= today
        start = row.start_date if begun else max(start_date or today, today)
        if end_date is not None and end_date <= max(start, today):
            raise Refused(
                "La fin est après le début, et après aujourd'hui.", code="PERIODE_INVALIDE"
            )
        before = _state(row) if row else None
        kept = row is not None and row.status == Status.BLOCKED
        row = row or RoomBlock(order=order)
        old_period = (row.start_date, row.end_date)
        row.room_ref = place.source_ref
        row.start_date, row.end_date = start, end_date
        row.asked_by_id, row.asked_at = current().user_id, timezone.now()
        row.lifted_at = None
        answer = _submit(row)
        if kept and answer is not None and answer.status != answer.ACCEPTED:
            # L'ancien blocage tient toujours : l'hébergement n'a rien changé.
            row.start_date, row.end_date = old_period
            raise Refused(answer.detail, code=_CODES[answer.status])
        row.save()
        _count(row)
        if not order.is_blocking:
            common.apply(order, {"is_blocking": True}, action="work_order.edit")
        audit.record("work_order.block_room", order, before=before, after=_state(row))
        if row.status in (Status.CONFLICT, Status.OCCUPIED):
            _warn(row)
        common.changed()
    return order


_CODES = {"conflit": "BLOCAGE_EN_CONFLIT", "occupee": "CHAMBRE_OCCUPEE"}


def _state(row) -> dict:
    return {
        "room": row.room_ref,
        "status": str(row.status),
        "from": row.start_date.isoformat(),
        "to": row.end_date.isoformat() if row.end_date else None,
    }


def _submit(row):
    """Transmet à l'hébergement ; s'il ne prend rien en ce moment, la demande attend."""
    from apps.pms.services import rooms

    order = row.order
    if not common.active(order.establishment_id, PMS):
        row.status, row.answer = Status.ASKED, ""
        return None
    answer = rooms.hold(
        row.room_ref,
        holder=holder(order),
        module="maintenance",
        reason=f"{order.number} : {order.title}",
        start_date=row.start_date,
        end_date=row.end_date,
    )
    row.status, row.answer = Status(answer.status), answer.detail
    return answer


def _count(row) -> None:
    """Tient la période vraiment bloquée, d'où viennent les nuits perdues (5.4)."""
    today = day_of(row.order.establishment_id)
    period = row.periods.filter(end_date=None).first()
    if row.status == Status.BLOCKED:
        starts = max(row.start_date, today)
        if period is None:
            BlockedPeriod.objects.create(block=row, start_date=starts)
        elif period.start_date > today:
            period.start_date = starts
            period.save()
    elif period is not None:
        ended = min(row.end_date or today, today)
        period.end_date = max(ended, period.start_date)
        period.save()


def _warn(row) -> None:
    place = row.order.establishment_id
    kind = "conflict" if row.status == Status.CONFLICT else "occupied"
    told = {m.pk for m in notifications.holders(RECEPTION, place)}
    if row.status == Status.OCCUPIED:
        told |= {m.pk for m in notifications.holders(DECIDES, place)}
    for member_id in told:
        notifications.notify(
            member_id, f"maintenance.room_{kind}", **_facts(row), answer=row.answer[:300]
        )


def withdraw(order_id) -> WorkOrder:
    """L'ordre continue sans retenir la chambre."""
    with transaction.atomic():
        order = common.locked(WorkOrder, order_id)
        if not wanted(order):
            raise Refused("Cet ordre ne bloque aucune chambre.", code="DEJA_LEVE")
        drop(order)
        common.apply(order, {"is_blocking": False}, action="work_order.edit")
    return order


def drop(order) -> None:
    """Ordre clôturé, annulé ou qui n'en a plus besoin : il ne retient plus la chambre. Elle
    revient à la vente, « sale », si aucun autre ne la retient (RG-ODT-04)."""
    from apps.pms.services import rooms

    row = of_order(order)
    if row is None or row.status == Status.LIFTED:
        return
    before = _state(row)
    rooms.free(row.room_ref, holder=holder(order), user_id=current().user_id)
    row.status, row.answer, row.lifted_at = Status.LIFTED, "", timezone.now()
    row.save()
    _count(row)
    audit.record("work_order.release_room", order, before=before, after=_state(row))


def follow() -> int:
    """Rejoue les demandes sans accord, et signale celles dont la fin est passée."""
    count = 0
    rows = RoomBlock.objects.filter(status__in=(*RoomBlock.WAITING, Status.BLOCKED))
    for pk, order_id in list(rows.values_list("pk", "order_id")):
        with transaction.atomic():
            order = WorkOrder.objects.select_for_update().get(pk=order_id)
            row = RoomBlock.objects.select_related("order__location").get(pk=pk)
            if row.status not in (*RoomBlock.WAITING, Status.BLOCKED):
                continue
            if not common.active(order.establishment_id, "maintenance"):
                continue
            count += _expire(row) or _replay(row)
    return count


def _expire(row) -> int:
    if row.end_date is None or row.end_date > day_of(row.order.establishment_id):
        return 0
    before = _state(row)
    blocked = row.status == Status.BLOCKED
    row.status, row.answer = Status.EXPIRED, ""
    row.save()
    _count(row)
    audit.record("work_order.room_block_expired", row.order, before=before, after=_state(row))
    if blocked:
        _tell(row, "room_back")
    common.changed()
    return 1


def _replay(row) -> int:
    from apps.pms.services import rooms

    if row.status == Status.BLOCKED and rooms.held(holder(row.order)):
        return 0
    # Demande sans accord, ou chambre remise en vente à la main pendant l'arrêt du module.
    before = _state(row)
    known = row.status, row.answer
    try:
        with transaction.atomic():
            _submit(row)
    except Refused as refused:
        # Chambre archivée depuis, par exemple : la demande reste, avec son motif.
        row.status, row.answer = Status.ASKED, str(refused.detail)
    if (row.status, row.answer) == known:
        return 0
    row.save()
    _count(row)
    audit.record("work_order.block_room", row.order, before=before, after=_state(row))
    if row.status == Status.BLOCKED:
        _tell(row, "room_blocked")
    elif row.status != Status.ASKED and row.status != known[0]:
        _warn(row)
    common.changed()
    return 1


def _tell(row, kind) -> None:
    from . import orders

    planners = {
        m.user_id for m in notifications.holders("work_order.plan", row.order.establishment_id)
    }
    told = {row.asked_by_id, *orders.workers(row.order), *planners}
    common.tell(told, f"maintenance.{kind}", **_facts(row))


def _is_room(place) -> bool:
    """Les bâtiments et les étages viennent aussi de l'hébergement, sans être des chambres."""
    return place.source_module == PMS and place.kind == Location.Kind.ROOM


def situation(establishment_id, locations) -> dict:
    """{lieu: ce qu'il faut savoir avant d'entrer}, pour les chambres de l'hébergement actif."""
    refs = {row.pk: row.source_ref for row in locations if _is_room(row)}
    if not refs or not common.active(establishment_id, PMS):
        return {}
    from apps.pms.services import rooms

    found = rooms.situation(establishment_id, set(refs.values()))
    return {pk: found[ref] for pk, ref in refs.items() if ref in found}

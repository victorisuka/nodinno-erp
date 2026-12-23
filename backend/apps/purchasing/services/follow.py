"""Suivi des commandes : ce qu'on attend, ce qui est en retard, ce qui bloque (EF-PUR-06)."""

from apps.core.models import Approval, Establishment, Membership
from apps.core.services import approvals, notifications
from apps.inventory.services import movements

from ..models import PurchaseOrder, PurchaseOrderSending
from . import credit_facts, invoice_facts, orders, progress, receipts, requests

Status = PurchaseOrder.Status


def _expected(rows) -> list[PurchaseOrder]:
    """Commandes qui attendent encore quelque chose, avec leur échéance et leur avancement."""
    found = list(
        receipts.with_due(rows.filter(status__in=PurchaseOrder.LIVE))
        .select_related("supplier")
        .prefetch_related("versions__lines")
        .order_by("due", "created_at", "pk")
    )
    got = progress.accepted([order.pk for order in found])
    kept = []
    for order in found:
        version = next(v for v in order.versions.all() if v.status == orders.Content.CURRENT)
        order.received = progress.state(version, got)
        # Tout est là, mais une nouvelle version ou un contrôle retient la commande.
        if order.received != progress.COMPLETE:
            kept.append(order)
    return kept


def due(order):
    return receipts.with_due(PurchaseOrder.objects.filter(pk=order.pk)).get().due


def overdue(order) -> bool:
    """En retard dès le lendemain de la date promise, s'il reste à recevoir (10.1)."""
    today = movements.day_of(order.establishment_id)
    rows = _expected(PurchaseOrder.objects.filter(pk=order.pk))
    return bool(rows and rows[0].due and rows[0].due < today)


def _sendings(rows) -> dict:
    """{(commande, sorte): dernier envoi}."""
    found = PurchaseOrderSending.objects.filter(order_version__order__in=rows)
    return {
        (row.order_version.order_id, row.kind): row
        for row in found.select_related("order_version").order_by("created_at")
    }


def _row(order, today, sendings) -> dict:
    Kind = PurchaseOrderSending.Kind
    sending, reminder = (sendings.get((order.pk, kind)) for kind in (Kind.ORDER, Kind.REMINDER))
    late = order.due is not None and order.due < today
    return {
        "id": order.pk,
        "number": order.number,
        "supplier": order.supplier.name,
        "due": order.due,
        "days": (today - order.due).days if late else 0,
        "received": order.received,
        "sending": sending.status if sending else "",
        "reminded_at": reminder.created_at if reminder else None,
    }


def _asked(establishment_id) -> list[dict]:
    """Étapes qui attendent une réponse, la plus ancienne d'abord."""
    rows = Approval.objects.filter(
        kind=orders.KIND, establishment_id=establishment_id, status=Approval.Status.PENDING
    ).prefetch_related("steps", "decisions")
    found = []
    for row in rows:
        step = approvals.open_step(row)
        if step is None:
            continue
        found.append(
            {
                "id": row.object_id,
                "number": row.reference,
                "title": row.title,
                "role": step.role_name,
                "asked_at": step.asked_at or row.created_at,
                "late": approvals.late(step),
            }
        )
    return sorted(found, key=lambda row: row["asked_at"])


def board(establishment_id) -> dict:
    today, asked = movements.day_of(establishment_id), requests.to_order(establishment_id)
    waiting = _expected(orders.of_place(establishment_id))
    sendings = _sendings(waiting)
    rows = [(order, _row(order, today, sendings)) for order in waiting]
    return {
        "day": today,
        "today": [row for _, row in rows if row["due"] == today],
        "late": [row for _, row in rows if row["days"]],
        "to_approve": _asked(establishment_id),
        # Lignes de demandes validées qui attendent une commande.
        "to_order": len(asked),
        "to_order_urgent": sum(1 for line in asked if line.request.urgent),
        "to_send": [row for order, row in rows if order.status == Status.APPROVED],
        # Sans date promise ni prévue, aucun retard ne se verra.
        "invoices": invoice_facts.in_gap(establishment_id),
        "credits": credit_facts.expected(Establishment.objects.get(pk=establishment_id)),
        "undated": [row for _, row in rows if row["due"] is None],
    }


def warn_late() -> int:
    """Une fois par commande et par date attendue ; une nouvelle date promise relance le suivi."""
    count, days = 0, {}
    for order in _expected(PurchaseOrder.objects.all()):
        place = order.establishment_id
        if place not in days:
            days[place] = movements.day_of(place)
        if order.due is None or order.due >= days[place] or order.late_notified_for == order.due:
            continue
        facts = {
            "number": order.number,
            "supplier": order.supplier.name,
            "date": order.due.isoformat(),
        }
        buyer = Membership.objects.filter(
            user_id=order.buyer_id, status=Membership.Status.ACTIVE
        ).first()
        if buyer:
            notifications.notify(buyer.pk, "order.late", **facts)
        else:  # L'acheteur est parti : quelqu'un doit quand même relancer.
            notifications.notify_holders("purchase_order.send", place, "order.late", **facts)
        PurchaseOrder.objects.filter(pk=order.pk).update(late_notified_for=order.due)
        count += 1
    return count

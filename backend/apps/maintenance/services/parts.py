"""Pièces d'un ordre : sorties du stock, saisies à la main ou demandées aux Achats (4.4)."""

from decimal import Decimal
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import OrderPart, OrderPurchase, WorkOrder
from . import common, orders

INVENTORY, PURCHASING = "inventory", "purchasing"
SOURCE = "work_order_part"
Status = WorkOrder.Status
# Du début du travail à la clôture, qui arrête les coûts.
OPEN = (Status.RUNNING, Status.WAITING, Status.DONE)
MAX_PARTS = 100


# Ce qui se prend.


def choices(establishment_id) -> list[dict]:
    """Articles présents, dépôt par dépôt ; sans aucun coût. Vide sans le module Stock."""
    if not common.active(establishment_id, INVENTORY):
        return []
    from apps.inventory.services import items

    return [
        {
            "id": item.pk,
            "code": item.code,
            "name": item.name,
            "unit": item.unit,
            "places": [
                {
                    "warehouse_id": level.warehouse_id,
                    "name": level.warehouse.name,
                    "quantity": level.quantity,
                }
                for level in sorted(item.levels.all(), key=lambda row: row.warehouse.name)
                if level.warehouse.status == "actif" and level.quantity > 0
            ],
        }
        for item in items.rows(establishment_id).filter(status="actif")
    ]


def take(
    order_id,
    *,
    operation_id,
    quantity,
    item_id=None,
    warehouse_id=None,
    label="",
    unit_cost=None,
    manager=False,
) -> OrderPart:
    """Valide une pièce : elle sort du stock une seule fois, même envoyée deux fois (RG-ODT-06).

    Sans article, c'est une pièce hors stock : son nom et, s'il est connu, son coût.
    """
    with transaction.atomic():
        order = common.locked(WorkOrder, order_id)
        orders.worker(order, manager)
        known = OrderPart.objects.filter(operation_id=operation_id).first()
        if known is not None:
            if known.order_id != order.pk:
                raise Refused("Cet envoi appartient à un autre ordre.", code="PIECE_INCONNUE")
            return known
        order = orders.opened(order_id, within=OPEN)
        if quantity <= 0:
            raise Refused("Une quantité est plus grande que zéro.", code="QUANTITE_INVALIDE")
        if order.parts.count() >= MAX_PARTS:
            raise Refused(f"Un ordre porte au plus {MAX_PARTS} pièces.", code="TROP_DE_PIECES")
        part = OrderPart(
            order=order,
            operation_id=operation_id,
            quantity=quantity,
            added_by_id=current().user_id,
        )
        if item_id is None:
            label = common.needed(label, "Nommez la pièce.", "NOM_OBLIGATOIRE")
            part.label, part.unit_cost = label[:150], unit_cost
        else:
            _issue(order, part, item_id, warehouse_id)
        part.save()
        audit.record("work_order.part", order, after=_facts(part))
        common.changed()
    return part


def _issue(order, part, item_id, warehouse_id) -> None:
    if not common.active(order.establishment_id, INVENTORY):
        raise Refused(
            "Le module Stock n'est pas actif ici : saisissez la pièce à la main.",
            code="STOCK_INACTIF",
        )
    from apps.inventory.services import movements

    moved = movements.issue(
        establishment_id=order.establishment_id,
        source_type=SOURCE,
        source_id=part.pk,
        item_id=item_id,
        warehouse_id=warehouse_id,
        quantity=part.quantity,
        reason=f"Ordre de travail {order.number}",
        reference=order.number,
    )
    part.item_ref, part.label, part.unit = moved.item_id, moved.item.name, moved.item.unit
    part.warehouse_ref, part.warehouse_name = moved.warehouse_id, moved.warehouse.name
    part.quantity, part.unit_cost = -moved.quantity, moved.unit_cost


def _facts(part) -> dict:
    return {
        "part": part.label,
        "quantity": str(part.quantity),
        "used": str(part.used),
        "warehouse": part.warehouse_name,
    }


def set_used(order_id, part_id, *, used, manager=False) -> OrderPart:
    """Quantité vraiment utilisée ; le reste revient au dépôt, à son coût de sortie. Dire deux fois
    la même quantité ne rend rien de plus."""
    with transaction.atomic():
        order = orders.opened(order_id, within=OPEN)
        orders.worker(order, manager)
        part = order.parts.select_for_update().get(pk=part_id)
        left = part.used - used
        if used < 0 or left < 0:
            raise Refused("Pour une pièce de plus, ajoutez une ligne.", code="QUANTITE_INVALIDE")
        if not left:
            return part
        before = _facts(part)
        if part.item_ref:
            if not common.active(order.establishment_id, INVENTORY):
                raise Refused(
                    "Le module Stock est arrêté : la pièce ne peut pas y revenir.",
                    code="STOCK_INACTIF",
                )
            from apps.inventory.services import movements

            movements.give_back(
                establishment_id=order.establishment_id,
                source_type=SOURCE,
                source_id=part.pk,
                quantity=left,
                reason=f"Pièce non utilisée, ordre {order.number}",
            )
        part.returned += left
        part.save()
        audit.record("work_order.part_returned", order, before=before, after=_facts(part))
        common.changed()
    return part


# Demander aux Achats.


def departments(establishment_id) -> list[dict]:
    if not common.active(establishment_id, PURCHASING):
        return []
    from apps.purchasing.services import requests

    return requests.departments(establishment_id)


def ask(
    order_id,
    *,
    operation_id,
    department_id,
    needed_on,
    lines,
    urgent=False,
    urgency_reason="",
    manager=False,
) -> WorkOrder:
    """Crée et envoie une demande d'achat pour cet ordre ; elle suit le circuit des Achats."""
    with transaction.atomic():
        order = common.locked(WorkOrder, order_id)
        orders.worker(order, manager)
        if OrderPurchase.objects.filter(order=order, operation_id=operation_id).exists():
            return order
        order = orders.opened(order_id)
        if not common.active(order.establishment_id, PURCHASING):
            raise Refused("Le module Achats n'est pas actif ici.", code="ACHATS_INACTIF")
        from apps.purchasing.services import requests

        request = requests.create(
            establishment_id=order.establishment_id,
            department_id=department_id,
            needed_on=needed_on,
            urgent=urgent,
            urgency_reason=urgency_reason,
            note=f"Ordre de travail {order.number} : {order.title}",
            lines=[
                {
                    "stock_item_id": row.get("item_id"),
                    "label": row.get("label", ""),
                    "quantity": row["quantity"],
                }
                for row in lines
            ],
        )
        request = requests.submit(request.pk, expected_version=request.version)
        labels = request.lines.order_by("position").values_list("label", flat=True)
        OrderPurchase.objects.create(
            order=order,
            operation_id=operation_id,
            request_ref=request.pk,
            number=request.number,
            label=", ".join(labels)[:200],
            asked_by_id=current().user_id,
        )
        audit.record("work_order.part_asked", order, after={"request": request.number})
        common.changed()
    return order


def statuses(establishment_id, purchases) -> dict:
    """{demande: état dans les Achats} ; vide quand le module est arrêté."""
    refs = {row.request_ref for row in purchases}
    if not refs or not common.active(establishment_id, PURCHASING):
        return {}
    from apps.purchasing.services import requests

    return requests.statuses(establishment_id, refs)


def on_goods(event) -> None:
    """Une livraison sert une demande née d'un ordre : l'exécutant sait que sa pièce est là
    (14.4). Le demandeur, lui, est déjà prévenu par les Achats."""
    place = UUID(event.payload["establishment_id"])
    if not common.active(place, PURCHASING):
        return
    from apps.purchasing.services import requests

    served = requests.served(event.payload["receipt_id"])
    rows = OrderPurchase.objects.filter(
        request_ref__in=served, order__establishment_id=place
    ).select_related("order")
    for row in rows:
        row.arrived_at = timezone.now()
        row.save(update_fields=["arrived_at"])
        if row.order.status in WorkOrder.LIVE:
            common.tell(
                orders.workers(row.order) - {row.asked_by_id},
                "maintenance.part_arrived",
                number=row.order.number,
                title=row.order.title,
                items=", ".join(served[row.request_ref])[:200],
            )
    if rows:
        common.changed()


def kept(order) -> Decimal:
    """Pièces du stock encore comptées sur l'ordre."""
    return sum((part.used for part in order.parts.all() if part.item_ref), Decimal(0))

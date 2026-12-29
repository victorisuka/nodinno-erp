"""Événements servis au point de vente (spécifications phase 6, 10.4).

Une commande se rattache à un événement. Chaque part se règle ensuite comme d'habitude, au compte
de l'organisateur, ou ne se paie pas parce que le forfait la comprend. Le module Événements tient
la limite et la facture ; rien n'est appelé tant qu'il n'est pas actif.
"""

from collections import defaultdict
from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, domain_events, modules

from ..models import Bill, EventCharge, Inclusion, MenuItem, Order, RecordStatus
from . import bills, orders, recipes, rooms
from .clock import today

ZERO = Decimal(0)


def _tabs():
    from apps.events.services import tabs

    return tabs


# L'établissement des événements.


def place(establishment_id) -> Establishment | None:
    """Comme pour l'hôtel : l'établissement lui-même, ou celui auquel il est rattaché."""
    return rooms.linked(establishment_id, "events")


def _place(establishment_id) -> Establishment:
    found = place(establishment_id)
    if found is None:
        raise Refused("Aucun événement n'est tenu ici.", code="EVENEMENTS_ABSENTS")
    return found


def places(events_place_id) -> list:
    """Établissements dont le point de vente sert ces événements."""
    owner = Establishment.objects.get(pk=events_place_id)
    now = modules.situation()
    near = Establishment.objects.filter(parent_id=owner.pk, legal_entity_id=owner.legal_entity_id)
    return [
        row.pk
        for row in (owner, *near)
        if now.state(row.pk, "pos") == modules.State.ACTIVE
        and (row.pk == owner.pk or rooms.linked(row.pk, "events") == owner)
    ]


def menu(events_place_id) -> list[dict]:
    """Articles à mettre dans un forfait ; un menu composé se compte plat par plat."""
    rows = MenuItem.objects.filter(
        establishment_id__in=places(events_place_id), status=RecordStatus.ACTIVE, is_menu=False
    ).select_related("category", "establishment")
    return [
        {
            "id": row.pk,
            "name": row.name,
            "category": row.category.name,
            "place": row.establishment.name,
        }
        for row in rows.order_by("establishment__name", "category__name", "name")
    ]


def names(events_place_id, item_ids) -> dict:
    rows = MenuItem.objects.filter(
        pk__in=item_ids, establishment_id__in=places(events_place_id), is_menu=False
    )
    return dict(rows.values_list("pk", "name"))


# Rattachement d'une commande.


def listed(establishment_id) -> list[dict]:
    return _tabs().listed(_place(establishment_id).pk)


def _engaged(order) -> bool:
    return (
        order.bills.filter(status=Bill.Status.SETTLED, charged_to_event=True).exists()
        or Inclusion.objects.filter(
            line__order=order, withdrawn_at=None, event_ref__isnull=False
        ).exists()
    )


def attach(order_id, *, actor, expected_version, booking_id) -> Order:
    """`booking_id` vide : la commande n'est finalement pas pour un événement."""
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        if order.event_ref == booking_id:
            return orders.orders().get(pk=order.pk)
        if _engaged(order):
            raise Refused(
                "Une partie est déjà au compte de l'événement : retirez-la d'abord.",
                code="EVENEMENT_ENGAGE",
            )
        before = order.event_number
        found = {"number": "", "title": ""}
        if booking_id:
            found = _tabs().join(booking_id, _place(order.establishment_id).pk)
        order.event_ref = booking_id
        order.event_number, order.event_title = found["number"], found["title"]
        audit.record(
            "order.event", order, before={"event": before}, after={"event": order.event_number}
        )
        return orders.changed(order)


def merged(source, target) -> None:
    """Deux commandes réunies suivent le même événement, si une seule en avait un."""
    if source.event_ref and target.event_ref and source.event_ref != target.event_ref:
        raise Refused(
            "Ces deux commandes ne sont pas pour le même événement.", code="COMMANDES_DIFFERENTES"
        )
    if source.event_ref and not target.event_ref:
        for field in ("event_ref", "event_number", "event_title"):
            setattr(target, field, getattr(source, field))


def _left(order) -> Decimal:
    return sum((row["total"] for row in bills.unsettled(order)), ZERO)


def _linked(booking_id):
    rows = Order.objects.filter(event_ref=booking_id, status=Order.Status.OPEN)
    return rows.select_related("outlet").order_by("opened_at")


def open_orders(booking_id) -> list[dict]:
    """Commandes de l'événement encore ouvertes : elles retiennent sa facture (RG-EXE-05)."""
    return [
        {"number": row.number, "outlet": row.outlet.name, "opened_at": row.opened_at}
        for row in _linked(booking_id)
    ]


def situation(order_id, actor) -> dict | None:
    """Limite, reste et forfait ; ce que les commandes ouvertes doivent encore y compte."""
    order = orders.orders().get(pk=order_id)
    orders._allow(order, actor)
    owner = place(order.establishment_id)
    if order.event_ref is None or owner is None:
        return None
    waiting = [(_left(row), row.currency) for row in _linked(order.event_ref)]
    return _tabs().situation(order.event_ref, owner.pk, waiting)


# Au compte de l'organisateur.


def charge(bill_id, *, actor, key, accept=False, approver_id=None, agreed_name="") -> Bill:
    """Porte une part entière au compte de l'événement : tout réussit ensemble, ou rien.

    `accept` : la personne, elle-même responsable, accepte de dépasser la limite.
    """
    if not key:
        raise Refused("En-tête Idempotency-Key obligatoire.", code="CLE_OBLIGATOIRE")
    with transaction.atomic():
        bill = bills.locked_bill(bill_id, actor)
        order = bill.order
        if bills.already_settled(bill, key):
            return bills.bills().get(pk=bill.pk)
        if order.event_ref is None:
            raise Refused("Choisissez d'abord l'événement servi.", code="EVENEMENT_ABSENT")
        bills.refuse_unsent(order)
        bills.refuse_loyalty(bill)
        if bill.total <= 0:
            raise Refused(
                "Cette part est à zéro : rien à mettre au compte de l'événement.",
                code="RIEN_A_PAYER",
            )
        session = orders.held_open(order.session)
        _tabs().charge(
            order.event_ref,
            _place(order.establishment_id).pk,
            bill_ref=bill.pk,
            order_number=order.number,
            outlet=order.outlet.name,
            on_date=today(order.establishment_id),
            currency=bill.currency,
            lines=[
                {
                    "label": line.label,
                    "family": line.line.sales_family,
                    "quantity": line.quantity,
                    "unit_ht": line.unit_ht,
                    "total_ht": line.total_ht,
                    "total": line.total,
                    "discount_ht": line.discount_ht,
                    "taxes": line.taxes,
                    "cost": recipes.cost_of(line.line, line.quantity, bill.currency),
                }
                for line in bill.lines.select_related(
                    "line__order", "line__item", "line__ticket"
                ).order_by("position")
            ],
            user_id=actor.user_id,
            approved_by_id=approver_id or (actor.user_id if accept and actor.may_cancel else None),
            agreed_name=agreed_name,
        )
        EventCharge.objects.create(
            bill=bill,
            event_ref=order.event_ref,
            event_number=order.event_number,
            event_title=order.event_title,
        )
        bill.charged_to_event = True
        bills.mark_settled(bill, session=session, actor=actor, key=key)
        audit.record(
            "bill.charge_to_event",
            bill,
            after={
                "order": order.number,
                "total": str(bill.total),
                "currency": bill.currency,
                "event": order.event_number,
            },
        )
        domain_events.publish(
            "bill.charged_to_event",
            {**bills.payload(bill), "booking_id": str(order.event_ref)},
            producer="pos",
        )
        bills.after_settlement(order, actor)
        return bills.bills().get(pk=bill.pk)


def reverse(bill_id, *, actor, reason) -> Order:
    """Portée par erreur : la part redevient à payer, tant que l'événement n'est pas facturé."""
    reason = rooms.reversal(actor, reason)
    with transaction.atomic():
        bill = bills.locked_bill(bill_id, actor)
        if bill.status != Bill.Status.SETTLED or not bill.charged_to_event:
            raise Refused(
                "Cette addition n'est pas au compte d'un événement.", code="IMPUTATION_ABSENTE"
            )
        done = EventCharge.objects.select_for_update().get(bill=bill)
        _tabs().cancel(bill.pk, user_id=actor.user_id, reason=reason)
        order = rooms.reopen(bill, done, actor=actor, reason=reason)
        audit.record(
            "bill.reverse_event_charge",
            bill,
            before={"event": done.event_number, "total": str(bill.total)},
            after={"reason": reason},
        )
        return orders.changed(order)


# Compris dans le forfait.


def include(order_id, *, actor, expected_version, items) -> Order:
    """Sort à prix nul ce que le forfait comprend : [{"line_id", "quantity"}]."""
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        if order.event_ref is None:
            raise Refused("Choisissez d'abord l'événement servi.", code="EVENEMENT_ABSENT")
        owner = _place(order.establishment_id)
        chosen = rooms.chosen_units(order, items)
        counts = defaultdict(int)
        for line, quantity in chosen:
            counts[line.item_id] += quantity
        found = _tabs().take(order.event_ref, owner.pk, counts)
        for line, quantity in chosen:
            Inclusion.objects.create(
                line=line,
                quantity=quantity,
                hotel=owner,
                event_ref=order.event_ref,
                event_number=found["number"],
                guest=found["title"],
                session_id=order.session_id,
                business_date=today(order.establishment_id),
            )
        audit.record(
            "order.include",
            order,
            after={"event": found["number"], "quantity": sum(counts.values())},
        )
        return orders.amended(order)


def release(row) -> None:
    _tabs().give_back(row.event_ref, {row.line.item_id: row.quantity})

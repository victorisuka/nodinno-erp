"""Chambre du client : imputation d'une addition et repas compris (section 7 ; lot V-L6).

Le PMS tient le séjour, le plafond et les charges ; ce module tient l'addition. Rien n'est
importé tant que le PMS n'est pas actif : un restaurant peut vivre sans lui.
"""

from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.models import Establishment
from apps.core.services import audit, domain_events, modules
from apps.socle.models import CashSession

from ..models import Bill, BillLine, Inclusion, Order, OrderLine, RoomCharge
from . import bills, orders, preparation
from .clock import today

Status = Bill.Status


def _dining():
    from apps.pms.services import dining

    return dining


# L'hôtel.


def hotel(establishment_id) -> Establishment | None:
    """L'établissement lui-même, sinon l'hôtel auquel il est rattaché, si le PMS y est actif.

    D'une autre société, l'hôtel facturerait la vente du restaurant : tant qu'aucune
    refacturation n'est validée par un comptable, il n'est pas proposé (7.3).
    """
    place = Establishment.objects.select_related("parent").get(pk=establishment_id)
    now = modules.situation()
    for candidate in (place, place.parent):
        if candidate is None or now.state(candidate.pk, "pms") != modules.State.ACTIVE:
            continue
        return candidate if candidate.legal_entity_id == place.legal_entity_id else None
    return None


def _hotel(establishment_id) -> Establishment:
    found = hotel(establishment_id)
    if found is None:
        raise Refused("Aucun hôtel n'est relié à ce point de vente.", code="HOTEL_ABSENT")
    return found


def find(establishment_id, query) -> list[dict]:
    return _dining().find(_hotel(establishment_id).pk, query)


# Imputation (7.1).


def charge(bill_id, *, actor, key, stay_id) -> Bill:
    """Porte une part entière sur le folio : tout réussit ensemble, ou rien (RG-IMP-02 et 03)."""
    if not key:
        raise Refused("En-tête Idempotency-Key obligatoire.", code="CLE_OBLIGATOIRE")
    with transaction.atomic():
        bill = bills.locked_bill(bill_id, actor)
        order = bill.order
        if bills.already_settled(bill, key):
            return bills.bills().get(pk=bill.pk)
        bills.refuse_unsent(order)
        if bill.total <= 0:
            raise Refused(
                "Cette part est à zéro : rien à mettre sur la chambre.", code="RIEN_A_PAYER"
            )
        # Aucun argent n'entre : la caisse de la commande suffit, le serveur n'en tient pas.
        session = orders.held_open(order.session)
        place = _hotel(order.establishment_id)
        where = f"{order.outlet.name}, commande {order.number}"
        posted = _dining().post(
            stay_id,
            hotel_id=place.pk,
            currency=bill.currency,
            lines=[
                {
                    "reference": str(line.pk),
                    "label": f"{line.label[: 197 - len(where)]} ({where})",
                    "family": line.line.sales_family,
                    "quantity": line.quantity,
                    "unit_ht": line.unit_ht,
                    "total_ht": line.total_ht,
                    "total": line.total,
                    "taxes": line.taxes,
                }
                for line in bill.lines.select_related("line").order_by("position")
            ],
        )
        RoomCharge.objects.create(
            bill=bill,
            hotel=place,
            stay_id=stay_id,
            room=posted["room"],
            guest=posted["names"][:300],
            hotel_date=posted["day"],
        )
        bill.charged_to_room = True
        bills.mark_settled(bill, session=session, actor=actor, key=key)
        audit.record(
            "bill.charge_to_room",
            bill,
            after={
                "order": order.number,
                "total": str(bill.total),
                "currency": bill.currency,
                "room": posted["room"],
            },
        )
        domain_events.publish(
            "bill.charged_to_room",
            {**bills.payload(bill), "stay_id": str(stay_id), "hotel_id": str(place.pk)},
            producer="pos",
        )
        bills.after_settlement(order, actor)
        return bills.bills().get(pk=bill.pk)


def _reopened_session(order, actor) -> CashSession:
    """La commande close revient dans une caisse ouverte du lieu."""
    if order.status == Order.Status.OPEN:
        return orders.held_open(order.session)
    return orders.held_open(orders.chosen_session(order.outlet, actor.user_id, None))


def reverse(bill_id, *, actor, reason) -> Order:
    """Annule l'imputation avant la facture du folio : la part redevient à payer (7.4).

    La part annulée reste dans l'histoire, une copie la remplace : le rapport du jour de la
    vente ne change pas, l'annulation compte le jour où elle est faite.
    """
    reason = (reason or "").strip()
    if not actor.may_refund:
        raise PermissionRefused("Seul un responsable annule une imputation.")
    if not reason:
        raise Refused("Indiquez pourquoi l'imputation est annulée.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        bill = bills.locked_bill(bill_id, actor)
        order = bill.order
        if bill.status != Status.SETTLED or not bill.charged_to_room:
            raise Refused("Cette addition n'est pas sur une chambre.", code="IMPUTATION_ABSENTE")
        done = RoomCharge.objects.select_for_update().get(bill=bill)
        lines = list(bill.lines.order_by("position"))
        _dining().reverse(done.stay_id, references=[str(row.pk) for row in lines], reason=reason)
        session = _reopened_session(order, actor)
        bill.status = Status.ROOM_REVERSED
        bill.save(update_fields=["status"])
        done.reversed_at, done.reversed_by_id = timezone.now(), actor.user_id
        done.reversal_reason, done.reversal_date = reason, today(order.establishment_id)
        done.reversal_session = session
        done.save()
        again = Bill.objects.create(
            establishment_id=bill.establishment_id,
            order=order,
            part=bills.next_part(order),
            guest=bill.guest,
            currency=bill.currency,
            total_ht=bill.total_ht,
            total=bill.total,
            created_by_id=actor.user_id,
        )
        for row in lines:
            BillLine.objects.create(
                bill=again,
                **{
                    field: getattr(row, field)
                    for field in (
                        "line_id",
                        "position",
                        "label",
                        "quantity",
                        "unit_ht",
                        "total_ht",
                        "total",
                        "taxes",
                    )
                },
            )
        order.session = session
        if order.status != Order.Status.OPEN:
            order.status, order.closed_at = Order.Status.OPEN, None
        audit.record(
            "bill.reverse_room_charge",
            bill,
            before={"room": done.room, "total": str(bill.total)},
            after={"reason": reason},
        )
        domain_events.publish(
            "bill.room_charge_reversed",
            {
                "bill_id": str(bill.pk),
                "replaced_by": str(again.pk),
                "order_id": str(order.pk),
                "establishment_id": str(bill.establishment_id),
            },
            producer="pos",
        )
        return orders.changed(order)


# Repas compris (7.5).


def include(order_id, *, actor, expected_version, stay_id, items) -> Order:
    """Coche au passage du client ce que son séjour comprend : [{"line_id", "quantity"}].

    Une unité d'un article marqué « petit-déjeuner » consomme un petit-déjeuner du jour.
    """
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        place = _hotel(order.establishment_id)
        dining = _dining()
        stay = dining.describe(dining.installed(stay_id, place.pk))
        payable = {row["line"].pk: row for row in bills.unsettled(order)}
        by_meal = defaultdict(list)
        for row in items:
            found = payable.get(row["line_id"])
            if found is None:
                raise Refused("Ligne inconnue, déjà réglée ou déjà comprise.", code="LIGNE_REGLEE")
            line = found["line"]
            if line.status == OrderLine.Status.ENTERED and not bills.pays_first(order):
                raise Refused(
                    "Des lignes ne sont pas envoyées : envoyez-les ou retirez-les.",
                    code="LIGNES_NON_ENVOYEES",
                )
            if not line.item.meal:
                raise Refused(
                    f"{line.name} n'est compris dans aucun séjour.", code="ARTICLE_NON_COMPRIS"
                )
            if row["quantity"] > found["quantity"]:
                raise Refused(
                    f"« {found['label']} » : il ne reste que "
                    f"{found['quantity'].normalize():f} à payer.",
                    code="QUANTITE_INVALIDE",
                )
            found["quantity"] -= row["quantity"]
            by_meal[line.item.meal].append((line, row["quantity"]))
        for meal, chosen in by_meal.items():
            count = sum(quantity for _, quantity in chosen)
            uses = dining.use(stay_id, hotel_id=place.pk, meal=meal, count=count)
            for line, quantity in chosen:
                taken, uses = uses[:quantity], uses[quantity:]
                Inclusion.objects.create(
                    line=line,
                    quantity=quantity,
                    meal=meal,
                    hotel=place,
                    stay_id=stay_id,
                    room=stay["room"],
                    guest=stay["names"][:300],
                    uses=taken,
                    session_id=order.session_id,
                    business_date=today(order.establishment_id),
                )
        audit.record(
            "order.include",
            order,
            after={
                "room": stay["room"],
                "meals": {
                    meal: sum(quantity for _, quantity in rows) for meal, rows in by_meal.items()
                },
            },
        )
        return orders.amended(order)


def _withdraw(row, actor) -> None:
    row.withdrawn_at, row.withdrawn_by_id = timezone.now(), actor.user_id
    row.save(update_fields=["withdrawn_at", "withdrawn_by"])
    _dining().release(row.uses)
    audit.record(
        "order.exclude", row.line.order, before={"room": row.room, "quantity": row.quantity}
    )


def withdraw(inclusion_id, *, actor, expected_version) -> Order:
    """Coché par erreur : la ligne redevient à payer et le droit est rendu au client."""
    order_id = Inclusion.objects.values_list("line__order_id", flat=True).get(pk=inclusion_id)
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        row = Inclusion.objects.select_related("line__order").get(pk=inclusion_id)
        if row.withdrawn_at is None:
            _withdraw(row, actor)
        return orders.amended(order)


def withdraw_all(order, actor) -> None:
    """La commande est annulée : le client garde ses repas du jour."""
    rows = Inclusion.objects.filter(line__order=order, withdrawn_at=None)
    for row in rows.select_related("line__order"):
        _withdraw(row, actor)


def finish(order_id, *, actor, expected_version) -> Order:
    """Clôt une commande où tout est compris : il n'y a rien à encaisser."""
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        bills.refuse_unsent(order)
        if not orders.included_quantities(order) or bills.unsettled(order):
            raise Refused("Il reste quelque chose à payer.", code="RESTE_A_PAYER")
        if bills.pays_first(order):
            preparation.send_paid(order, actor)
        bills.close(order)
        return orders.changed(order)

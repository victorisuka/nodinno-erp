"""Remise de fidélité sur une part à payer (CRM, 8.4).

Le point de vente ne connaît pas le programme : il inscrit la remise qu'on lui confie, avec sa
référence, et prévient quand la part qui la portait disparaît.
"""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.services import money, taxes

from ..models import Bill, Order
from . import bills, discounts, orders

# f(référence) : la part a changé ou a été annulée, la réservation de points ne sert plus.
DROPPED = []


def dropped(refs) -> None:
    for ref in refs:
        for tell in DROPPED:
            tell(ref)


def describe(bill_id, establishment_id) -> dict:
    """Ce que la part permet : la remise laisse toujours quelque chose à facturer."""
    bill = Bill.objects.select_related("customer").get(
        pk=bill_id, establishment_id=establishment_id
    )
    if bill.status != Bill.Status.OPEN:
        raise Refused("Cette part n'est plus à payer.", code="ADDITION_DEJA_REGLEE")
    payable = bill.total + bill.loyalty_discount
    return {
        "currency": bill.currency,
        "payable": payable,
        "highest": payable - money.smallest(bill.currency),
        "customer_id": bill.customer_id,
        "fixed_customer": False,
        "ref": bill.loyalty_ref,
    }


def put(bill_id, *, actor, ref, points, amount, customer_id) -> None:
    """Écrit la remise après celle du responsable, s'il y en a une."""
    order_id = Bill.objects.values_list("order_id", flat=True).get(pk=bill_id)
    with transaction.atomic():
        order = orders.locked(order_id, actor)
        waiting = discounts.waiting(order)
        bill = next((row for row in waiting if row.pk == bill_id), None)
        if bill is None:
            raise Refused(
                "L'addition a changé : rouvrez-la, puis recommencez.", code="ADDITION_MODIFIEE"
            )
        if bill.loyalty_ref:
            raise Refused(
                "Cette part porte déjà une remise de fidélité.", code="REMISE_FIDELITE_PRESENTE"
            )
        if amount >= bill.total:
            raise Refused("La remise dépasse ce qui est à payer.", code="REMISE_INVALIDE")
        _write(
            order,
            waiting,
            bill,
            {
                "loyalty_ref": ref,
                "loyalty_points": points,
                "loyalty_discount": amount,
                "customer_id": customer_id,
            },
        )


def take_off(ref) -> None:
    """La remise s'en va ; sans effet si la part ne la porte plus."""
    order_id = Bill.objects.filter(loyalty_ref=ref, status=Bill.Status.OPEN).values("order_id")
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk__in=order_id).first()
        waiting = discounts.waiting(order) if order else []
        bill = next((row for row in waiting if row.loyalty_ref == ref), None)
        if bill is not None:
            _write(order, waiting, bill, NONE)


NONE = {"loyalty_ref": "", "loyalty_points": 0, "loyalty_discount": 0, "customer_id": None}


def _write(order, waiting, bill, loyalty) -> None:
    amount = loyalty["loyalty_discount"]
    copies = {row.pk: bills.copied(row) for row in waiting}
    mine = copies[bill.pk]
    lines = discounts.reduced(
        mine["lines"], bill.discount + amount, order.currency, discounts.lowered(order)
    )
    # Ce que la fidélité prend sur chaque ligne : un avoir en rendra les points.
    shares = taxes.shares([line["discount"] for line in lines], amount, order.currency)
    lines = [{**line, "loyalty": share} for line, share in zip(lines, shares, strict=True)]
    copies[bill.pk] = {**mine, **loyalty, "lines": lines}
    discounts.rewrite(order, waiting, copies)
    audit.record(
        "bill.loyalty",
        order,
        before={"discount": str(bill.loyalty_discount), "points": bill.loyalty_points},
        after={"discount": str(amount), "points": loyalty["loyalty_points"]},
    )
    orders.changed(order)

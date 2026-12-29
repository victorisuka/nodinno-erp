"""Visites au restaurant et au bar, pour la relation client (spécifications du CRM, 3.2).

Une vente au client de passage reste anonyme. Un client n'est reconnu que par sa table réservée,
par une addition à son nom ou par sa chambre. Aucun montant ici.
"""

from apps.socle.models import Customer

from ..models import Bill, Order, Outlet, RoomCharge, TableReservation
from . import bills


def order_ids(establishment_id):
    return Order.objects.filter(
        establishment_id=establishment_id, status=Order.Status.CLOSED
    ).values_list("pk", flat=True)


def order_of_bill(bill_id):
    return Bill.objects.filter(pk=bill_id).values_list("order_id", flat=True).first()


BILL_ORIGIN = bills.ORIGIN


def outlets(establishment_ids) -> list[dict]:
    rows = Outlet.objects.filter(establishment_id__in=establishment_ids)
    return list(
        rows.order_by("establishment__name", "name").values("id", "name", "establishment__name")
    )


def _guests(order) -> list:
    from apps.pms.services import history as hotel

    found = list(
        TableReservation.objects.filter(order=order, customer__isnull=False).values_list(
            "customer_id", flat=True
        )
    )
    # Une société paie, elle ne dîne pas.
    found += order.bills.filter(
        status=Bill.Status.SETTLED,
        customer__kind=Customer.Kind.PERSON,
        customer__walk_in_establishment=None,
    ).values_list("customer_id", flat=True)
    stays = RoomCharge.objects.filter(bill__order=order, reversed_at=None)
    found += [hotel.stay_guest(pk) for pk in stays.values_list("stay_id", flat=True)]
    return [pk for pk in dict.fromkeys(found) if pk]


def of_order(order_id) -> list[dict]:
    order = Order.objects.filter(pk=order_id, status=Order.Status.CLOSED).first()
    # Le banquet d'un événement est raconté par l'événement.
    if order is None or order.event_ref:
        return []
    return [
        {
            "kind": "visit",
            "customer_id": customer_id,
            "establishment_id": order.establishment_id,
            "occurred_on": order.business_date,
            "reference": str(order.number),
            "covers": order.covers or 0,
            "item_ref": str(order.outlet_id),
        }
        for customer_id in _guests(order)
    ]

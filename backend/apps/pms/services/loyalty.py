"""Remise de fidélité sur un folio (CRM, 8.4).

Elle s'écrit comme toute correction d'un folio : des charges négatives, une par famille et par
jeu de taxes, que la facture reprend telles quelles (décision B4). Le PMS ne connaît pas le
programme ; il garde la référence qu'on lui confie.
"""

from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.services import money, taxes

from ..models import Charge, Folio, Reservation, RoomType
from . import availability, folios, pricing, rooms

ZERO = Decimal(0)
LIVE = (Reservation.Status.CONFIRMED, Reservation.Status.CHECKED_IN)


def describe(folio_id, establishment_id) -> dict:
    folio = Folio.objects.select_related("stay__reservation").get(
        pk=folio_id, stay__establishment_id=establishment_id
    )
    if folio.status != Folio.Status.OPEN:
        raise Refused("Ce folio est déjà facturé.", code="FOLIO_FACTURE")
    code = folio.stay.reservation.currency
    charged = folios.charged(folio)
    return {
        "currency": code,
        "payable": charged,
        # Jamais plus que ce qui reste dû : des points ne deviennent pas un remboursement.
        "highest": max(min(charged - money.smallest(code), folios.balance(folio)), ZERO),
        "customer_id": folio.payer_id,
        "fixed_customer": True,
        "ref": ref_of(folio),
    }


def put(folio_id, *, ref, points, amount, **_) -> None:
    with transaction.atomic():
        folio = folios._open_folio(folio_id)
        if ref_of(folio):
            raise Refused(
                "Ce folio porte déjà une remise de fidélité.", code="REMISE_FIDELITE_PRESENTE"
            )
        code = folio.stay.reservation.currency
        groups = [row for row in _groups(folio) if row["total"] > 0]
        if amount > min(folios.balance(folio), sum((g["total"] for g in groups), ZERO)):
            raise Refused("La remise dépasse ce qui est à payer.", code="REMISE_INVALIDE")
        cuts = taxes.shares([row["total"] for row in groups], amount, code)
        for rank, (row, cut) in enumerate(zip(groups, cuts, strict=True), start=1):
            if not cut:
                continue
            left = taxes.reduced(row["taxes"], row["total"], row["total"] - cut, code)
            less = [
                {**tax, "amount": str(Decimal(new["amount"]) - Decimal(tax["amount"]))}
                for tax, new in zip(row["taxes"], left, strict=True)
            ]
            total_ht = -cut - sum((Decimal(tax["amount"]) for tax in less), ZERO)
            folios._post(
                folio.stay,
                folio,
                kind=Charge.Kind.ADJUSTMENT,
                origin=Charge.Origin.LOYALTY,
                reference=f"{ref}:{rank}",
                label=folios.LOYALTY_LABEL.format(points),
                family=row["family"],
                quantity=Decimal(1),
                unit_price=total_ht,
                total_ht=total_ht,
                total=-cut,
                taxes=less,
            )
        audit.record("folio.loyalty", folio, after={"discount": str(amount), "points": points})


def take_off(ref) -> None:
    """Charges inverses ; sans effet si le folio est facturé ou ne porte plus la remise."""
    with transaction.atomic():
        rows = Charge.objects.filter(
            origin=Charge.Origin.LOYALTY, reference__startswith=f"{ref}:", reversals=None
        )
        folio = Folio.objects.select_for_update().filter(charges__in=rows.values("pk")).first()
        if folio is None or folio.status != Folio.Status.OPEN:
            return
        for charge in rows.select_related("stay", "folio"):
            folios._reverse(
                charge,
                folio,
                origin=Charge.Origin.CORRECTION,
                reason="Remise de fidélité retirée",
            )
        audit.record("folio.loyalty", folio, after={"discount": "0", "points": 0})


def _live(folio):
    return folio.charges.filter(origin=Charge.Origin.LOYALTY, reversals=None)


def ref_of(folio) -> str:
    """La réservation de points que ce folio porte."""
    found = _live(folio).values_list("reference", flat=True).first()
    return found.partition(":")[0] if found else ""


def _groups(folio) -> list[dict]:
    """Ce qui reste facturable, par famille et jeu de taxes : même taux, même code."""
    found = {}
    for line in folios._lines(folio):
        key = (line["family"], *((t["code"], str(t["rate"]), t["mode"]) for t in line["taxes"]))
        row = found.setdefault(
            key,
            {
                "family": line["family"],
                "total": ZERO,
                "taxes": [{**tax, "amount": ZERO} for tax in line["taxes"]],
            },
        )
        row["total"] += line["total"]
        for kept, tax in zip(row["taxes"], line["taxes"], strict=True):
            kept["amount"] += Decimal(tax["amount"])
    return list(found.values())


def upgrades(reservation) -> list[dict]:
    """Types plus chers, au même plan, encore libres à la vente chaque nuit (RG-FID-10)."""
    today = rooms.today(reservation.establishment_id)
    start = max(reservation.arrival, today)
    if reservation.status not in LIVE or start >= reservation.departure:
        return []

    def price(room_type) -> Decimal | None:
        try:
            return pricing.quote(
                establishment_id=reservation.establishment_id,
                room_type_id=room_type.pk,
                plan_id=reservation.plan_id,
                arrival=start,
                departure=reservation.departure,
                adults=reservation.adults,
                children_ages=reservation.children_ages,
            ).total
        except Refused:
            return None  # Aucun tarif : ce type ne se vend pas à ces dates.

    paid = price(reservation.room_type)
    if paid is None:
        return []
    guests = reservation.adults + len(reservation.children_ages)
    types = RoomType.objects.filter(
        establishment_id=reservation.establishment_id,
        status=RoomType.Status.ACTIVE,
        max_adults__gte=reservation.adults,
        max_occupancy__gte=guests,
    ).exclude(pk=reservation.room_type_id)
    found = []
    for room_type in types.order_by("display_order", "code"):
        nightly = availability.nightly(room_type, start, reservation.departure)
        free = min(row["free"] for row in nightly)
        if free <= 0:
            continue
        other = price(room_type)
        if other is not None and other > paid:
            found.append({"id": room_type.pk, "name": room_type.name, "free": free, "price": other})
    return [
        {"id": row["id"], "name": row["name"], "free": row["free"]}
        for row in sorted(found, key=lambda row: row["price"])
    ]

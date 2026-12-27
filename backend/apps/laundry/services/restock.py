"""Linge à racheter : alerte de manque et demande aux Achats (6.1, 14.3)."""

from django.db import transaction
from django.db.models import Sum

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, notifications

from ..models import Balance, LinenPurchase, LinenType
from . import common
from .types import Needs

PURCHASING = "purchasing"
# Demandes des Achats qui peuvent encore livrer du linge.
LIVE = ("soumise", "validee", "en_commande")


def watch(linen_type, left) -> None:
    """Du linge vient de sortir : prévient une fois, quand le total passe sous le besoin."""
    need = Needs(linen_type.establishment_id).of(linen_type.allotments.all())
    if need is None:
        return
    total = Balance.objects.filter(linen_type=linen_type).aggregate(n=Sum("quantity"))["n"] or 0
    if not total < need <= total + left:
        return
    domain_events.publish(
        "laundry.linen_shortage",
        {
            "establishment_id": str(linen_type.establishment_id),
            "linen_type_id": str(linen_type.pk),
            "linen": str(linen_type),
            "total": total,
            "need": need,
        },
        producer="laundry",
    )
    notifications.notify_holders(
        "linen.discard",
        linen_type.establishment_id,
        "laundry.linen_shortage",
        linen=str(linen_type),
        total=total,
        need=need,
    )


def departments(establishment_id) -> list[dict]:
    """Services qui peuvent demander un achat ; vide sans le module Achats."""
    if not common.active(establishment_id, PURCHASING):
        return []
    from apps.purchasing.services import requests

    return requests.departments(establishment_id)


def ask(establishment_id, *, operation_id, department_id, needed_on, lines) -> str:
    """Crée et envoie une demande d'achat ; elle suit le circuit des Achats. Rend son numéro.

    `lines` : [{linen_type_id, quantity}]. Renvoyée, elle ne demande rien de plus."""
    wanted = {row["linen_type_id"]: row["quantity"] for row in lines}
    if not wanted:
        raise Refused("Indiquez au moins un type de linge.", code="LIGNES_OBLIGATOIRES")
    if len(wanted) != len(lines):
        raise Refused("Un type de linge est présent deux fois.", code="ELEMENT_EN_DOUBLE")
    with transaction.atomic():
        rows = LinenType.objects.select_for_update().filter(
            establishment_id=establishment_id, pk__in=wanted
        )
        types = list(rows.order_by("pk"))
        known = LinenPurchase.objects.filter(operation_id=operation_id).first()
        if known is not None:
            return known.number
        for pk in wanted:
            common.known(LinenType, establishment_id, pk, "Type de linge")
        if not common.active(establishment_id, PURCHASING):
            raise Refused("Le module Achats n'est pas actif ici.", code="ACHATS_INACTIF")
        from apps.purchasing.services import requests

        request = requests.create(
            establishment_id=establishment_id,
            department_id=department_id,
            needed_on=needed_on,
            note="Linge à racheter",
            lines=[
                {
                    "stock_item_id": row.stock_item_ref,
                    "label": str(row),
                    "quantity": wanted[row.pk],
                }
                for row in types
            ],
        )
        request = requests.submit(request.pk, expected_version=request.version)
        for row in types:
            LinenPurchase.objects.create(
                establishment_id=establishment_id,
                linen_type=row,
                quantity=wanted[row.pk],
                operation_id=operation_id,
                request_ref=request.pk,
                number=request.number,
                created_by_id=current().user_id,
            )
        audit.record(
            "linen.purchase",
            types[0],
            after={
                "request": request.number,
                "lines": [f"{wanted[row.pk]} × {row}" for row in types],
            },
        )
        common.changed()
    return request.number


def asked(establishment_id) -> dict:
    """{type: [{number, quantity}]} des demandes qui n'ont pas encore livré."""
    if not common.active(establishment_id, PURCHASING):
        return {}
    from apps.purchasing.services import requests

    rows = list(LinenPurchase.objects.filter(establishment_id=establishment_id))
    states = requests.statuses(establishment_id, {row.request_ref for row in rows})
    found = {}
    for row in sorted(rows, key=lambda r: r.number):
        if states.get(row.request_ref) in LIVE:
            found.setdefault(row.linen_type_id, []).append(
                {"number": row.number, "quantity": row.quantity}
            )
    return found

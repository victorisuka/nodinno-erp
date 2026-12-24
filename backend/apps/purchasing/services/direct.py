"""Achat direct, au marché : commande, réception et paiement en un geste (spécifications, 5.6).

La marchandise et l'argent ont déjà changé de mains. Le circuit d'approbation passe donc après :
un refus n'annule rien de lui-même, il renvoie l'achat à la personne qui l'a fait.
"""

from decimal import Decimal

from django.db import IntegrityError, transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, parameters
from apps.inventory.services import movements
from apps.socle.models import CashMovement
from apps.socle.services import cash, money

from ..models import PurchaseOrder, PurchaseReceipt
from . import booked, common, orders, papers, receipts

BUY = "purchase_order.buy_direct"


def limit(establishment_id) -> Decimal:
    """Plafond dans la devise de l'établissement ; zéro : achat direct fermé."""
    return Decimal(parameters.get("purchasing.direct_purchase_limit", establishment_id))


def _known(establishment_id, operation_id) -> PurchaseOrder | None:
    found = receipts.of_place(establishment_id).filter(operation_id=operation_id)
    receipt = found.select_related("order").first()
    if receipt is None:
        return None
    if not receipt.order.direct:
        raise Refused("Cet envoi a déjà servi à une réception.", code="ACHAT_DIRECT")
    return receipt.order


def buy(*, establishment_id, operation_id, photo, **values) -> PurchaseOrder:
    """`photo` : contenu du reçu. Tout s'écrit, ou rien. Un envoi répété ne compte qu'une fois."""
    known = _known(establishment_id, operation_id)
    if known:
        return known
    highest = limit(establishment_id)
    if not highest:
        raise Refused(
            "L'achat direct n'est pas ouvert dans cet établissement.", code="ACHAT_DIRECT_FERME"
        )
    if not photo:
        raise Refused("Joignez la photo du reçu.", code="RECU_OBLIGATOIRE")
    made = papers.checked(photo)
    try:
        with transaction.atomic():
            return _buy(establishment_id, operation_id, made, highest, **values)
    except IntegrityError:
        # Le même envoi, enregistré pendant celui-ci.
        known = _known(establishment_id, operation_id)
        if known is None:
            raise
        return known


def _buy(
    establishment_id,
    operation_id,
    photo,
    highest,
    *,
    lines,
    bought_on=None,
    receipt_number="",
    from_cash=False,
    confirm_expiry=False,
    **values,
) -> PurchaseOrder:
    today = movements.day_of(establishment_id)
    day = bought_on or today
    if day > today:
        raise Refused("L'achat ne peut pas être à venir.", code="DATE_INVALIDE")
    order = orders.create(
        establishment_id=establishment_id,
        lines=lines,
        direct=True,
        expected_on=None,
        payment_term_id=None,
        **values,
    )
    order = orders.submit(order.pk, expected_version=order.version)
    version = orders.open_of(order)
    if version.base_total > highest:
        most = money.quantize(highest, version.base_currency)
        raise Refused(
            f"Un achat direct ne dépasse pas {most} {version.base_currency} ici : "
            "préparez une commande.",
            code="PLAFOND_DEPASSE",
        )
    receipts.record(
        order,
        version,
        [
            {
                "line_key": line.line_key,
                "delivered": line.quantity,
                **{name: row.get(name) for name in ("lot", "expires_on", "temperature")},
            }
            for line, row in zip(version.lines.order_by("position"), lines, strict=True)
        ],
        operation_id=operation_id,
        received_on=day,
        delivery_note=receipt_number,
        photo=photo,
        confirm_expiry=confirm_expiry,
    )
    if from_cash:
        _pay(order, version)
    audit.record(
        "purchase_order.buy_direct",
        order,
        after={
            "number": order.number,
            "total": str(version.total),
            "currency": order.currency,
            "from_cash": from_cash,
        },
    )
    return order


def _key(order) -> str:
    return f"purchasing.direct:{order.pk}"


def _pay(order, version) -> None:
    """Sortie de la caisse ouverte par la personne elle-même (Socle, 7)."""
    user_id = current().user_id
    session = cash.current(order.establishment_id, user_id)
    if session is None:
        raise Refused(
            "Ouvrez d'abord votre caisse, ou indiquez un autre paiement.", code="CAISSE_FERMEE"
        )
    cash.add_movement(
        session.pk,
        user_id=user_id,
        kind=cash.Move.EXPENSE,
        amount=money.quantize(version.total, order.currency),
        currency=order.currency,
        reason=f"Achat direct : {order.supplier.name}"[:300],
        reference=order.number,
        key=_key(order),
        origin=_origin(order),
    )


def _origin(order) -> dict:
    """La dépense règle cet achat : la comptabilité solde le fournisseur au lieu d'une charge."""
    return {
        "type": "purchasing.direct",
        "id": str(order.pk),
        "module": "purchasing",
        **booked.supplier(order.supplier),
    }


def payment(order) -> dict | None:
    """Caisse d'où l'argent est sorti ; `returned` : il y est revenu à l'annulation."""
    keys = [_key(order), f"{_key(order)}:retour"]
    rows = CashMovement.objects.filter(idempotency_key__in=keys).select_related("session__register")
    found = {row.idempotency_key: row for row in rows}
    if not order.direct or keys[0] not in found:
        return None
    return {"register": found[keys[0]].session.register.name, "returned": keys[1] in found}


def cancel(order_id, *, expected_version, reason) -> PurchaseOrder:
    """Achat rendu au vendeur, mal saisi ou refusé : le stock ressort, et l'argent revient dans la
    caisse si elle est encore ouverte."""
    reason = orders._reason(reason)
    with transaction.atomic():
        order = common.locked(PurchaseOrder, order_id, expected_version)
        if not order.direct:
            raise Refused("Ce n'est pas un achat direct.", code="ACHAT_DIRECT")
        if order.status == PurchaseOrder.Status.CANCELLED:
            raise Refused("Cet achat est déjà annulé.", code="COMMANDE_FIGEE")
        receipt = common.locked(PurchaseReceipt, order.receipts.get().pk)
        receipts.withdraw(receipt, order, reason)
        cash.give_back(_key(order), reason=reason, origin=_origin(order))
        version = orders.open_of(order)
        if version:
            orders._drop(order, version)
        orders._finish(order, PurchaseOrder.Status.CANCELLED, reason, "cancelled")
    return order

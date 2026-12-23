"""Remises et offerts (6.3) : motif, plafond du rôle, accord d'une autre personne au-delà.

Une remise de ligne suit la ligne ; une remise de part est écrite sur la part et disparaît avec
elle. Un article offert reste sur la commande et au rapport, mais ne se paie pas.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import Tax
from apps.socle.services import money

from ..models import Bill, LineDiscount, Order, OrderLine
from . import bills, orders
from .clock import today
from .preparation import ApprovalRequired

ZERO, HUNDRED = Decimal(0), Decimal(100)
Kind = LineDiscount.Kind


# Droit et plafond (RG-ADD-05).


def _exceeds(cap, reduction, base, currency) -> bool:
    """Un centime d'arrondi ne fait pas dépasser un plafond ; un plafond nul n'autorise rien."""
    if cap is None or not reduction:
        return False
    if cap <= 0:
        return True
    unit = Decimal(1).scaleb(-money.currency(currency).decimals)
    return reduction - base * cap / HUNDRED > unit


def _authorise(actor, approver, reduction, base, currency):
    """Identité de la personne qui a donné son accord, ou None s'il n'en fallait pas."""
    if not _exceeds(actor.discount_cap, reduction, base, currency):
        return None
    if approver is None:
        raise ApprovalRequired("L'accord d'un responsable est nécessaire pour cette remise.")
    if _exceeds(approver.discount_cap, reduction, base, currency):
        raise Refused(
            "Cette remise dépasse aussi le plafond de ce responsable.",
            code="REMISE_AU_DELA_PLAFOND",
        )
    return approver.user_id


def _reason(reason) -> str:
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Indiquez le motif.", code="MOTIF_OBLIGATOIRE")
    return reason


def _amount(percent, amount, base, currency) -> Decimal:
    """Montant de la remise, jamais au-dessus de ce qu'elle réduit."""
    if (percent is None) == (amount is None):
        raise Refused("Une remise est un pourcentage ou un montant.", code="REMISE_INVALIDE")
    if percent is not None:
        if not 0 < percent <= HUNDRED:
            raise Refused("Un pourcentage va de 0 à 100.", code="REMISE_INVALIDE")
        return money.quantize(base * percent / HUNDRED, currency)
    if amount <= 0 or money.quantize(amount, currency) != amount:
        raise Refused("Montant de remise invalide.", code="REMISE_INVALIDE")
    if amount > base:
        raise Refused("La remise dépasse le montant.", code="REMISE_INVALIDE")
    return amount


# Sur une ligne.


def _line(line_id, actor, expected_version):
    order_id = OrderLine.objects.values_list("order_id", flat=True).get(pk=line_id)
    order = orders.locked(order_id, actor, expected_version)
    row = next((r for r in orders.priced(order) if r["line"].pk == line_id), None)
    if row is None:
        raise VersionConflict
    if row["discount"]:
        raise Refused(
            "Cette ligne a déjà une remise ou un offert : retirez-le d'abord.",
            code="LIGNE_REMISEE",
        )
    if row["payable"] <= 0:
        raise Refused("Rien à payer sur cette ligne.", code="RIEN_A_PAYER")
    if line_id in orders.settled_quantities(order):
        raise Refused(
            "Cette ligne est déjà réglée, au moins en partie : passez par un remboursement.",
            code="LIGNE_REGLEE",
        )
    return order, row


def _record(order, row, actor, *, kind, quantity, amount, reason, approved_by, percent=None):
    line = row["line"]
    done = LineDiscount.objects.create(
        line=line,
        kind=kind,
        quantity=quantity,
        percent=percent,
        amount=amount,
        reason=reason,
        requested_by_id=actor.user_id,
        approved_by_id=approved_by,
        session_id=order.session_id,
        business_date=today(order.establishment_id),
    )
    audit.record(
        "order_line.offer" if kind == Kind.OFFERED else "order_line.discount",
        order,
        after={
            "item": line.name,
            "quantity": quantity,
            "percent": str(percent) if percent is not None else None,
            "amount": str(amount),
            "reason": reason,
            "approved_by": str(approved_by) if approved_by else None,
        },
    )
    return done


def discount_line(
    line_id, *, actor, expected_version, reason, percent=None, amount=None, approver=None
) -> Order:
    with transaction.atomic():
        order, row = _line(line_id, actor, expected_version)
        base = row["unit"] * row["payable"]
        reduction = _amount(percent, amount, base, order.currency)
        if not reduction:
            raise Refused("Cette remise ne change pas le prix.", code="REMISE_INVALIDE")
        reason = _reason(reason)
        approved_by = _authorise(actor, approver, reduction, base, order.currency)
        _record(
            order,
            row,
            actor,
            kind=Kind.DISCOUNT,
            quantity=row["payable"],
            percent=percent,
            amount=reduction,
            reason=reason,
            approved_by=approved_by,
        )
        return orders.amended(order)


def offer(line_id, *, actor, expected_version, reason, quantity=None, approver=None) -> Order:
    """L'article sort des stocks et figure au rapport ; il n'entre pas dans les ventes."""
    with transaction.atomic():
        order, row = _line(line_id, actor, expected_version)
        quantity = quantity or row["payable"]
        if quantity > row["payable"]:
            raise Refused(f"Il ne reste que {row['payable']} à offrir.", code="QUANTITE_INVALIDE")
        reason = _reason(reason)
        approved_by = None
        if not actor.may_offer:
            if approver is None:
                raise ApprovalRequired("L'accord d'un responsable est nécessaire pour offrir.")
            if not approver.may_offer:
                raise Refused("Cette personne ne peut pas offrir un article.", code="OFFERT_REFUSE")
            approved_by = approver.user_id
        _record(
            order,
            row,
            actor,
            kind=Kind.OFFERED,
            quantity=quantity,
            amount=money.quantize(row["unit"] * quantity, order.currency),
            reason=reason,
            approved_by=approved_by,
        )
        if not order.lines.filter(status=OrderLine.Status.ENTERED).exists():
            bills.close_if_settled(order)  # Le reste offert, tout est payé.
        return orders.amended(order)


def _withdraw(row, actor) -> None:
    row.withdrawn_at, row.withdrawn_by_id = timezone.now(), actor.user_id
    row.save(update_fields=["withdrawn_at", "withdrawn_by"])
    audit.record(
        "order_line.discount_withdraw",
        row.line.order,
        before={"item": row.line.name, "kind": row.kind, "amount": str(row.amount)},
    )


def withdraw(discount_id, *, actor, expected_version) -> Order:
    order_id = LineDiscount.objects.values_list("line__order_id", flat=True).get(pk=discount_id)
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        row = LineDiscount.objects.select_related("line__order").get(pk=discount_id)
        if row.withdrawn_at is None:
            if row.line_id in orders.settled_quantities(order):
                raise Refused("Cette ligne est déjà réglée.", code="LIGNE_REGLEE")
            _withdraw(row, actor)
        return orders.amended(order)


def withdraw_all(order, actor) -> None:
    """La commande est annulée : rien n'a été offert ni remisé."""
    rows = LineDiscount.objects.filter(line__order=order, withdrawn_at=None)
    for row in rows.select_related("line__order"):
        _withdraw(row, actor)


# Sur une part.


def _reduced_taxes(taxes, before, after, currency) -> list[dict]:
    """Taxes d'une ligne ramenée de `before` à `after`, taxes comprises.

    Une taxe d'un montant fixe ne suit pas le prix ; les autres suivent ce qui reste.
    """
    fulls = [Decimal(tax.get("full", tax["amount"])) for tax in taxes]
    pairs = list(zip(taxes, fulls, strict=True))
    fixed = sum((full for tax, full in pairs if tax["kind"] == Tax.Kind.FIXED), ZERO)
    result = []
    for tax, full in pairs:
        if not after or before == fixed:
            left = ZERO
        elif tax["kind"] == Tax.Kind.FIXED:
            left = min(full, after)
        else:
            left = money.quantize(full * max(after - fixed, ZERO) / (before - fixed), currency)
        result.append({**tax, "amount": str(left), "full": str(full)})
    return result


def _reduced(lines, reduction, currency, lowered) -> list[dict]:
    """Répartit la remise au prorata des lignes ; la somme est exacte, au centime près.

    `lowered` : lignes qui portent déjà leur propre remise.
    """
    whole = sum((line["total"] + line["discount"] for line in lines), ZERO)
    reached = given = ZERO
    result = []
    for line in lines:
        before = line["total"] + line["discount"]
        reached += before
        until = reduction if reached == whole else reduction * reached / whole
        until = money.quantize(until, currency)
        cut, given = until - given, until
        total = before - cut
        if cut or line["discount"]:
            taxes = _reduced_taxes(line["taxes"], before, total, currency)
        else:
            taxes = line["taxes"]
        total_ht = total - sum((Decimal(tax["amount"]) for tax in taxes), ZERO)
        # Hors taxe : l'ancienne remise de part s'en va, la nouvelle s'ajoute à celle de la ligne.
        gross_ht = money.quantize(line["unit_ht"] * line["quantity"], currency)
        hidden = max(gross_ht - total_ht, ZERO) if cut or line["line_id"] in lowered else ZERO
        result.append(
            {
                **line,
                "total": total,
                "total_ht": total_ht,
                "taxes": taxes,
                "discount": cut,
                "discount_ht": hidden,
            }
        )
    return result


def discount_bill(
    bill_id, *, actor, expected_version, reason="", percent=None, amount=None, approver=None
) -> Order:
    """Remise sur une part à payer ; une nouvelle remplace la précédente, zéro la retire.

    Les parts ouvertes sont réécrites, pas modifiées : une note déjà imprimée ne vaut plus.
    """
    order_id = Bill.objects.values_list("order_id", flat=True).get(pk=bill_id)
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        waiting = list(
            order.bills.select_for_update().filter(status=Bill.Status.OPEN).order_by("part")
        )
        bill = next((row for row in waiting if row.pk == bill_id), None)
        if bill is None:
            raise VersionConflict
        full = bill.total + bill.discount
        copies = {row.pk: bills.copied(row) for row in waiting}
        priced = [row for row in orders.priced(order) if row["payable"]]
        lowered = {row["line"].pk for row in priced if row["less"]}
        mine = copies[bill.pk]
        fields = dict.fromkeys(bills.DISCOUNT_FIELDS)
        fields |= {"discount": ZERO, "discount_reason": ""}
        removing = percent == 0 or amount == 0
        if removing:
            reduction, reason, approved_by = ZERO, "", None
        else:
            reduction = _amount(percent, amount, full, order.currency)
            if not reduction:
                raise Refused("Cette remise ne change pas le total.", code="REMISE_INVALIDE")
            reason = _reason(reason)
            # Au prix de la carte : deux remises ne s'ajoutent pas pour passer sous le plafond.
            already = ZERO
            if any(line["line_id"] in lowered for line in mine["lines"]):
                units = {row["line"].pk: row["full_total"] / row["payable"] for row in priced}
                card = sum(units[line["line_id"]] * line["quantity"] for line in mine["lines"])
                already = max(card - full, ZERO)
            approved_by = _authorise(
                actor, approver, reduction + already, full + already, order.currency
            )
            fields = {
                "discount": reduction,
                "discount_percent": percent,
                "discount_reason": reason,
                "discounted_by_id": actor.user_id,
                "discount_approved_by_id": approved_by,
            }
        copies[bill.pk] = {
            **mine,
            **fields,
            "lines": _reduced(mine["lines"], reduction, order.currency, lowered),
        }
        Bill.objects.filter(pk__in=copies).update(status=Bill.Status.CANCELLED)
        number = bills.next_part(order)
        for rank, row in enumerate(waiting):
            bills.write(
                order, part=number + rank, created_by_id=row.created_by_id, **copies[row.pk]
            )
        audit.record(
            "bill.discount",
            order,
            before={"total": str(bill.total), "discount": str(bill.discount)},
            after={
                "total": str(full - reduction),
                "discount": str(reduction),
                "percent": str(percent) if percent else None,
                "reason": reason,
                "approved_by": str(approved_by) if approved_by else None,
            },
        )
        return orders.changed(order)

"""Retours au fournisseur (spécifications, 9.1 ; RG-RET-01, 02 et 05).

La marchandise ressort au coût de son entrée. Ce qui n'était pas facturé ne se facture plus ; ce
qui l'était attend un avoir. Un remplacement redevient attendu sur la commande.
Verrous : la commande d'abord, puis le retour, comme les réceptions et les factures.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import approvals, audit, domain_events, notifications, sequences
from apps.inventory.models import StockLevel
from apps.inventory.services import movements, warehouses
from apps.inventory.services.units import PRECISION, label, plain
from apps.socle.services import documents, money

from .. import pdf
from ..models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnCredit,
    PurchaseReturnLine,
)
from . import common, invoice_facts, invoices, orders, progress

SEQUENCE = SOURCE = "supplier_return"
Status, Outcome = PurchaseReturn.Status, PurchaseReturn.Outcome
Gap = PurchaseInvoiceLine.Gap
ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
DUST = invoice_facts.DUST


# Lecture.


def of_place(establishment_id):
    return PurchaseReturn.objects.filter(establishment_id=establishment_id)


def pending(establishment_id) -> list[str]:
    found = of_place(establishment_id).filter(status=Status.DRAFT).count()
    return [f"{found} retour(s) fournisseur à valider"] if found else []


def place_uses(warehouse) -> list[str]:
    found = PurchaseReturnLine.objects.filter(
        warehouse=warehouse, purchase_return__status=Status.DRAFT
    )
    return ["un retour au fournisseur doit en partir"] if found.exists() else []


def _in_stock_unit(line) -> Decimal:
    return (line.quantity * line.factor).quantize(PRECISION)


def left_of(receipt) -> dict:
    """{ligne de réception: ce qui peut encore être rendu}, en unité de stock (RG-RET-01)."""
    left = {
        line.pk: (line.accepted * line.factor).quantize(PRECISION)
        for line in receipt.lines.filter(stock_item__isnull=False, accepted__gt=0)
    }
    for row in PurchaseReturnLine.objects.filter(
        purchase_return__receipt=receipt, purchase_return__status=Status.VALIDATED
    ):
        left[row.receipt_line_id] -= _in_stock_unit(row)
    return {pk: max(quantity, ZERO) for pk, quantity in left.items()}


def returnable(receipt) -> bool:
    return (
        receipt.status == PurchaseReceipt.Status.VALIDATED
        and not receipt.order.direct
        and any(left_of(receipt).values())
    )


def offered(receipt) -> list[dict]:
    """Lignes de la réception qui peuvent encore repartir, et ce que chaque dépôt en garde."""
    left, found = left_of(receipt), []
    lines = list(
        receipt.lines.filter(pk__in=left).select_related("stock_item").order_by("position")
    )
    levels = {}
    for row in StockLevel.objects.filter(
        item__in=[line.stock_item_id for line in lines], quantity__gt=0
    ).select_related("warehouse"):
        levels.setdefault(row.item_id, []).append(
            {"id": row.warehouse_id, "name": row.warehouse.name, "quantity": row.quantity}
        )
    for line in lines:
        if left[line.pk]:
            found.append(
                {
                    "receipt_line_id": line.pk,
                    "label": line.label,
                    "unit": line.unit,
                    "factor": line.factor,
                    "stock_unit": line.stock_item.unit,
                    "lot": line.lot,
                    "expires_on": line.expires_on,
                    "warehouse_id": line.warehouse_id,
                    "left": (left[line.pk] / line.factor).quantize(PRECISION),
                    "stocks": sorted(levels.get(line.stock_item_id, []), key=lambda r: r["name"]),
                }
            )
    return found


# Saisie.


def _open(return_id, expected_version=None) -> PurchaseReturn:
    row = common.locked(PurchaseReturn, return_id, expected_version)
    if row.status != Status.DRAFT:
        raise Refused(
            "Un retour validé ne se modifie pas : contrepassez-le si la marchandise n'est pas "
            "partie.",
            code="RETOUR_FIGE",
        )
    return row


def _source(receipt) -> None:
    if receipt.order.direct:
        raise Refused(
            "Un achat direct s'annule depuis sa fiche : le stock et la caisse suivent.",
            code="ACHAT_DIRECT",
        )
    if receipt.status != PurchaseReceipt.Status.VALIDATED:
        raise Refused(
            "Un retour part d'une réception validée ; ce qui est refusé à la livraison repart "
            "avec le livreur.",
            code="RECEPTION_NON_VALIDEE",
        )


def _day(row, day) -> None:
    if day > movements.day_of(row.establishment_id):
        raise Refused("Le retour ne peut pas être à venir.", code="DATE_INVALIDE")
    if day < row.receipt.received_on:
        raise Refused("Le retour ne peut pas précéder la réception.", code="DATE_INVALIDE")


def create(*, establishment_id, receipt_id, operation_id) -> PurchaseReturn:
    with transaction.atomic():
        receipt = PurchaseReceipt.objects.select_related("order").get(
            pk=receipt_id, establishment_id=establishment_id
        )
        common.locked(PurchaseOrder, receipt.order_id)
        known = of_place(establishment_id).filter(operation_id=operation_id).first()
        if known:
            return known
        _source(receipt)
        if not any(left_of(receipt).values()):
            raise Refused("Il ne reste rien à rendre de cette réception.", code="RETOUR_VIDE")
        made = PurchaseReturn.objects.create(
            establishment_id=establishment_id,
            receipt=receipt,
            operation_id=operation_id,
            returned_on=movements.day_of(establishment_id),
        )
        audit.record("supplier_return.create", made, after={"receipt": receipt.number})
        common.changed()
    return made


def _write(row, rows) -> None:
    known = {
        str(line.pk): line
        for line in row.receipt.lines.filter(stock_item__isnull=False, accepted__gt=0)
    }
    made = []
    for position, asked in enumerate(rows, start=1):
        source = known.pop(str(asked["receipt_line_id"]), None)
        if source is None:
            raise Refused("Une ligne n'est pas dans la réception.", code="LIGNE_INCONNUE")
        quantity = Decimal(asked["quantity"]).quantize(PRECISION)
        if quantity <= 0:
            raise Refused("Une quantité est plus grande que zéro.", code="QUANTITE_INVALIDE")
        place = asked.get("warehouse_id") or source.warehouse_id
        warehouses.known(row.establishment_id, place)
        loose = bool(asked.get("by_stock_unit") and source.factor != 1)
        made.append(
            PurchaseReturnLine(
                purchase_return=row,
                position=position,
                receipt_line=source,
                warehouse_id=place,
                unit="" if loose else source.unit,
                factor=ONE if loose else source.factor,
                by_stock_unit=loose,
                quantity=quantity,
                reason=asked.get("reason") or "",
            )
        )
    row.lines.all().delete()
    for line in made:
        line.save()


def update(return_id, *, expected_version, lines=None, **values) -> PurchaseReturn:
    """Garde la saisie, même incomplète ; rien ne sort du stock."""
    with transaction.atomic():
        row = _open(return_id, expected_version)
        if values.get("returned_on"):
            _day(row, values["returned_on"])
            row.returned_on = values["returned_on"]
        if values.get("outcome"):
            row.outcome = values["outcome"]
        if "note" in values:
            row.note = values["note"].strip()
        if lines is not None:
            _write(row, lines)
        row.version += 1
        row.save()
        common.changed()
    return row


def delete(return_id) -> None:
    """Un retour abandonné n'a rien produit : il disparaît."""
    with transaction.atomic():
        row = _open(return_id)
        audit.record("supplier_return.delete", row, before={"receipt": row.receipt.number})
        row.lines.all().delete()
        row.delete()
        common.changed()


# Validation.


def _checked(row) -> list[PurchaseReturnLine]:
    lines = list(
        row.lines.select_related(
            "receipt_line__stock_item", "receipt_line__stock_movement", "warehouse"
        ).order_by("position")
    )
    if not lines:
        raise Refused("Indiquez ce qui est rendu.", code="RETOUR_VIDE")
    silent = [line.receipt_line.label for line in lines if not line.reason]
    if silent:
        raise Refused(f"Dites pourquoi vous rendez : {', '.join(silent)}.", code="MOTIF_REQUIS")
    left = left_of(row.receipt)
    for line in lines:
        source = line.receipt_line
        if _in_stock_unit(line) > left[source.pk]:
            unit = line.unit or label(source.stock_item.unit)
            raise Refused(
                f"{source.label} : au plus {plain(left[source.pk] / line.factor)} {unit} de cette "
                "réception peuvent encore être rendus.",
                code="QUANTITE_DEPASSEE",
            )
    return lines


def _not_invoiced(order) -> dict:
    """{ligne de réception: ce qu'aucune facture contrôlée ne couvre}, en unité de stock."""
    gone, found = invoice_facts.taken([order.pk], settled=True), {}
    for key, parts in invoice_facts.arrived(invoice_facts.valid_receipts([order.pk])).items():
        for part, quantity in invoice_facts.after(parts, gone[key]):
            found[part.line.pk] = quantity
    return found


def _paid_price(line) -> Decimal:
    """Prix d'une unité de stock, taxes comprises, sans ce qu'un avoir doit déjà corriger."""
    price = line.expected_price if Gap.PRICE in line.credit else line.unit_price
    rate = line.expected_tax_rate if Gap.TAX in line.credit else line.tax_rate
    return price * (1 + rate / HUNDRED) / line.factor


def _allocate(order, line, quantity) -> None:
    """Rattache ce qui est rendu aux factures qui l'ont couvert : d'abord celles de sa livraison,
    la plus récente en premier."""
    key = (order.pk, line.receipt_line.line_key)
    covering = list(
        PurchaseInvoiceLine.objects.filter(
            order=order,
            line_key=key[1],
            matched__gt=0,
            invoice__status__in=PurchaseInvoice.SETTLED,
        )
        .select_related("invoice")
        .order_by("invoice__approved_at", "invoice_id", "position")
    )
    gone = dict(
        PurchaseReturnCredit.objects.filter(invoice_line__in=covering)
        .exclude(return_line__purchase_return__status=Status.REVERSED)
        .values_list("invoice_line_id")
        .annotate(n=Sum("quantity"))
    )
    start = end = ZERO
    for part in invoice_facts.arrived(invoice_facts.valid_receipts([order.pk])).get(key, []):
        start, end = end, end + part.quantity
        if part.line.pk == line.receipt_line_id:
            break
    else:
        start = end = ZERO
    spans, seen = {}, ZERO
    for row in covering:
        spans[row.pk] = max(min(end, seen + row.matched) - max(start, seen), ZERO)
        seen += row.matched
    taken = {}
    for near in (True, False):
        for row in reversed(covering):
            room = row.matched - gone.get(row.pk, ZERO) - taken.get(row.pk, ZERO)
            if near:
                room = min(room, spans[row.pk])
            part = min(room, quantity)
            if part > 0:
                taken[row.pk] = taken.get(row.pk, ZERO) + part
                quantity -= part
    for row in covering:
        if part := taken.get(row.pk):
            PurchaseReturnCredit.objects.create(
                return_line=line,
                invoice_line=row,
                quantity=part,
                amount=money.quantize(part * _paid_price(row), row.invoice.currency),
            )


def validate(return_id, *, expected_version) -> PurchaseReturn:
    """Sortie de stock, effet sur la commande et les factures, numéro (12.6). Tout, ou rien."""
    with transaction.atomic():
        found = PurchaseReturn.objects.select_related("receipt").get(pk=return_id)
        order = common.locked(PurchaseOrder, found.receipt.order_id)
        row = common.locked(PurchaseReturn, return_id)
        if row.status == Status.VALIDATED:
            return row  # Le même envoi, reçu deux fois.
        row = _open(return_id, expected_version)
        _source(row.receipt)
        _day(row, row.returned_on)
        lines, free = _checked(row), _not_invoiced(order)
        row.number = sequences.take(row.establishment_id, SEQUENCE)[0]
        _leave(row, lines)
        if row.outcome == Outcome.CREDIT:
            for line in lines:
                billed = _in_stock_unit(line) - free.get(line.receipt_line_id, ZERO)
                if billed > DUST:
                    _allocate(order, line, billed)
        row.base_currency = row.receipt.base_currency
        row.status, row.validated_at = Status.VALIDATED, timezone.now()
        row.validated_by_id = current().user_id
        row.version += 1
        row.save()
        audit.record(
            "supplier_return.validate",
            row,
            after={
                "number": row.number,
                "receipt": row.receipt.number,
                "outcome": row.outcome,
                "lines": len(lines),
            },
        )
        if row.outcome == Outcome.REPLACEMENT:
            _expect_again(order, row)
        invoices.refresh(order)
        _publish("goods_returned", row, order, lines)
        _tell(row, order)
        common.changed()
    return row


def _leave(row, lines) -> None:
    written = movements.send_back(
        establishment_id=row.establishment_id,
        source_type=SOURCE,
        source_id=row.pk,
        business_date=row.returned_on,
        reference=row.number,
        lines=[
            {
                "warehouse": line.warehouse,
                "quantity": _in_stock_unit(line),
                "entry": line.receipt_line.stock_movement,
                "reason": f"Retour au fournisseur : {pdf.REFUSALS[line.reason]}",
            }
            for line in lines
        ],
    )
    for line, movement in zip(lines, written, strict=True):
        line.stock_movement, line.unit_cost = movement, movement.unit_cost
        line.value = (_in_stock_unit(line) * line.unit_cost).quantize(
            Decimal("0.0001"), ROUND_HALF_UP
        )
        line.save()


def _expect_again(order, row) -> None:
    """La quantité redevient attendue ; une commande soldée se rouvre (9.1)."""
    if order.status == PurchaseOrder.Status.CLOSED:
        version = orders.current_of(order)
        if progress.state(version, progress.accepted([order.pk])) == progress.COMPLETE:
            no_longer_replaced(order)  # Un surplus : la commande a déjà tout ce qu'elle demande.
            return
        order.status, order.closing_reason = PurchaseOrder.Status.SENT, ""
        audit.record("purchase_order.reopen", order, after={"return": row.number})
    orders._touch(order)


def no_longer_replaced(order) -> None:
    """La commande est soldée : ce qui était facturé et devait être remplacé attend un avoir."""
    lines = (
        PurchaseReturnLine.objects.filter(
            purchase_return__receipt__order=order,
            purchase_return__status=Status.VALIDATED,
            purchase_return__outcome=Outcome.REPLACEMENT,
        )
        .select_related("receipt_line")
        .order_by("-purchase_return__validated_at", "position")
    )
    for line in lines:
        key = (order.pk, line.receipt_line.line_key)
        parts = invoice_facts.arrived(invoice_facts.valid_receipts([order.pk])).get(key, [])
        short = invoice_facts.taken([order.pk], settled=True)[key] - sum(
            (part.quantity for part in parts), ZERO
        )
        settled = line.credits.aggregate(n=Sum("quantity", default=ZERO))["n"]
        billed = min(short, _in_stock_unit(line) - settled)
        if billed > DUST and not settled:
            _allocate(order, line, billed)


def reverse(return_id, *, expected_version, reason) -> PurchaseReturn:
    """La marchandise n'est finalement pas partie : elle rentre au même coût (RG-RET-05)."""
    reason = orders._reason(reason)
    with transaction.atomic():
        found = PurchaseReturn.objects.select_related("receipt").get(pk=return_id)
        order = common.locked(PurchaseOrder, found.receipt.order_id)
        row = common.locked(PurchaseReturn, return_id, expected_version)
        if row.status != Status.VALIDATED:
            raise Refused("Seul un retour validé se contrepasse.", code="RETOUR_FIGE")
        if row.credit_notes.exists():
            raise Refused(
                "Un avoir est déjà enregistré pour ce retour : la marchandise est partie.",
                code="AVOIR_ENREGISTRE",
            )
        _not_replaced(order, row)
        movements.withdraw(
            establishment_id=row.establishment_id,
            source_type=SOURCE,
            source_id=row.pk,
            reason=reason,
        )
        row.status, row.reversal_reason = Status.REVERSED, reason
        row.reversed_at, row.reversed_by_id = timezone.now(), current().user_id
        row.version += 1
        row.save()
        audit.record(
            "supplier_return.reverse",
            row,
            before={"status": Status.VALIDATED},
            after={"number": row.number, "status": Status.REVERSED, "reason": reason},
        )
        if row.outcome == Outcome.REPLACEMENT:
            orders._touch(order)
            orders.close_if_received(order)
        invoices.refresh(order)
        _publish("return_reversed", row, order, list(row.lines.all()))
        common.changed()
    return row


def _not_replaced(order, row) -> None:
    if row.outcome != Outcome.REPLACEMENT:
        return
    keys = {line.receipt_line.line_key for line in row.lines.select_related("receipt_line")}
    since = PurchaseReceiptLine.objects.filter(
        receipt__order=order,
        receipt__status=PurchaseReceipt.Status.VALIDATED,
        receipt__validated_at__gt=row.validated_at,
        line_key__in=keys,
        accepted__gt=0,
    )
    arrived = set(since.values_list("line_key", flat=True))
    got, back = progress.accepted([order.pk]), {}
    for line in progress.returned(purchase_return=row):
        key = line.receipt_line.line_key
        back[key] = back.get(key, ZERO) + line.gone
    for source in orders.current_of(order).lines.filter(line_key__in=arrived):
        whole = got.get((order.pk, source.line_key), ZERO) + back.get(source.line_key, ZERO)
        if whole > progress.ordered(source):
            raise Refused(
                f"{source.label} : le remplacement est déjà arrivé.", code="REMPLACEMENT_RECU"
            )


# Prévenir et imprimer.


def _publish(kind, row, order, lines) -> None:
    domain_events.publish(
        f"purchasing.{kind}",
        {
            "return_id": str(row.pk),
            "number": row.number,
            "receipt_id": str(row.receipt_id),
            "establishment_id": str(row.establishment_id),
            "order_id": str(order.pk),
            "supplier_id": str(order.supplier_id),
            "outcome": row.outcome,
            "returned_on": row.returned_on.isoformat(),
            "currency": row.base_currency,
            "value": str(
                money.quantize(sum((line.value for line in lines), ZERO), row.base_currency)
            ),
        },
        producer="purchasing",
    )


def _tell(row, order) -> None:
    """Le comptable attend un avoir ; l'acheteur, un remplacement."""
    facts = {"number": row.number, "supplier": order.supplier.name, "order": order.number}
    if PurchaseReturnCredit.objects.filter(return_line__purchase_return=row).exists():
        notifications.notify_holders(
            "supplier_invoice.create",
            row.establishment_id,
            "supplier_return.credit_expected",
            **facts,
        )
    if row.outcome != Outcome.REPLACEMENT or order.buyer_id == current().user_id:
        return
    member = Membership.objects.filter(
        user_id=order.buyer_id, status=Membership.Status.ACTIVE
    ).first()
    if member:
        notifications.notify(member.pk, "supplier_return.replacement", **facts)


def document(row) -> dict:
    """Bon de retour, sans aucun prix : le livreur l'emporte signé."""
    hotel, receipt = row.establishment, row.receipt
    people = approvals.names([row.validated_by_id])
    lines = row.lines.select_related("receipt_line__stock_item", "warehouse").order_by("position")
    content = {
        "hotel": {"name": hotel.name, "address": hotel.address},
        "number": row.number,
        "returned_on": row.returned_on.isoformat(),
        "supplier": receipt.order.supplier.name,
        "order": receipt.order.number,
        "receipt": receipt.number,
        "delivery_note": receipt.delivery_note,
        "outcome": row.outcome,
        "note": row.note,
        "validated_by": people.get(row.validated_by_id, ""),
        "reversal_reason": row.reversal_reason,
        "lines": [
            {
                "label": line.receipt_line.label,
                "unit": {
                    "name": line.unit,
                    "factor": str(line.factor),
                    "stock": line.receipt_line.stock_item.unit,
                },
                "quantity": str(line.quantity),
                "reason": line.reason,
                "lot": line.receipt_line.lot,
                "expires_on": (
                    line.receipt_line.expires_on.isoformat() if line.receipt_line.expires_on else ""
                ),
                "warehouse": line.warehouse.name,
            }
            for line in lines
        ],
    }
    letterhead = documents.letterhead(hotel, documents.SUPPLIER_RETURN, fallback=("color",))
    return {
        "name": f"{row.number or 'retour-provisoire'}.pdf",
        "pdf": pdf.render_return(content, letterhead, mention=row.status),
    }

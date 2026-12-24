"""Ce qui est reçu, ce qui est facturé, et la différence (spécifications, 8.2 et 10.3).

Une facture se compare à la ligne de commande, toutes livraisons confondues : une livraison qui
arrive plus tard comble d'elle-même un écart de quantité. Les livraisons servent dans l'ordre où
elles sont arrivées ; chacune garde le prix de la version reçue et le taux de son jour.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Prefetch, Q

from apps.core.errors_identity import Refused
from apps.core.services import approvals, parameters, sequences
from apps.inventory.services import movements
from apps.inventory.services.units import PRECISION
from apps.socle.services import money

from ..models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
)
from . import common, credit_facts, orders, progress

Status, Gap = PurchaseInvoice.Status, PurchaseInvoiceLine.Gap
ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
# Une quantité facturée au sac puis ramenée au kilo perd quelques millionièmes.
DUST = Decimal("0.0005")
# Un avoir est la seule réponse : on ne paie que ce qui est reçu, sur commande approuvée (8.4).
CREDIT_ONLY = (Gap.QUANTITY, Gap.ALONE)


# Reçu.


@dataclass
class Slice:
    """Une quantité acceptée, en unité de stock, à son prix d'achat net."""

    receipt: PurchaseReceipt
    line: PurchaseReceiptLine
    source: PurchaseOrderLine
    quantity: Decimal

    @property
    def price(self) -> Decimal:
        return net_price(self.source) / self.source.factor


def _gone(rows) -> dict:
    found = defaultdict(Decimal)
    for row in rows:
        found[row.receipt_line_id] += row.gone
    return found


def arrived(rows, returned=None) -> dict:
    """{(commande, clé): [`Slice`]}, la livraison la plus ancienne d'abord.

    Ce qui est reparti sans avoir été facturé ne se facture plus (9.1). `returned` : lignes rendues
    à regarder ; vide, tous les retours valides.
    """
    lines = list(
        rows.filter(accepted__gt=0)
        .select_related("receipt__order__supplier")
        .order_by("receipt__received_on", "receipt__validated_at", "position")
    )
    versions = {line.receipt.order_version_id for line in lines}
    sources = {
        (row.version_id, row.line_key): row
        for row in PurchaseOrderLine.objects.filter(version__in=versions).select_related(
            "stock_item"
        )
    }
    if returned is None:
        returned = progress.returned(
            receipt_line__in=lines, purchase_return__status=PurchaseReturn.Status.VALIDATED
        )
    found, gone = defaultdict(list), _gone(returned)
    for line in lines:
        source = sources[(line.receipt.order_version_id, line.line_key)]
        quantity = (line.accepted * line.factor).quantize(PRECISION) - gone[line.pk]
        if quantity <= 0:
            continue
        found[(line.receipt.order_id, line.line_key)].append(
            Slice(line.receipt, line, source, quantity)
        )
    return found


def valid_receipts(order_ids):
    return PurchaseReceiptLine.objects.filter(
        receipt__order__in=order_ids, receipt__status=PurchaseReceipt.Status.VALIDATED
    )


def after(parts, start, quantity=None) -> list[tuple]:
    """[(livraison, quantité)] au-delà de `start`, sur `quantity` au plus."""
    found = []
    for part in parts:
        left = part.quantity - start
        if left <= 0:
            start = -left
            continue
        start = ZERO
        taken = left if quantity is None else min(left, quantity)
        if taken > 0:
            found.append((part, taken))
        if quantity is not None:
            quantity -= taken
    return found


# Facturé.


def fee(kind) -> str:
    return f"frais:{kind}"


def _key(line) -> tuple:
    return (line.order_id, line.line_key or fee(line.fee_kind))


def _billed(line) -> Decimal:
    if line.fee_kind:
        return line.quantity * line.unit_price
    return (line.quantity * line.factor).quantize(PRECISION)


def taken(order_ids, *, but=None, until=None, settled=False) -> dict:
    """{(commande, clé): quantité déjà facturée}, en unité de stock ; un montant pour des frais.

    Une facture bonne à payer compte pour sa part justifiée. Une facture encore ouverte compte en
    entier, sauf devant `but` si celle-ci est arrivée avant elle (RG-FFO-02).
    """
    rows = PurchaseInvoiceLine.objects.filter(order__in=order_ids).select_related("invoice")
    if settled:
        rows = rows.filter(invoice__status__in=PurchaseInvoice.SETTLED)
    else:
        rows = rows.exclude(invoice__status=Status.REJECTED)
    if until:
        rows = rows.filter(invoice__invoiced_on__lte=until)
    if but is not None:
        rows = rows.exclude(invoice=but).exclude(
            Q(invoice__created_at__gt=but.created_at)
            | Q(invoice__created_at=but.created_at, invoice__pk__gt=but.pk),
            invoice__status__in=PurchaseInvoice.OPEN,
        )
    found = defaultdict(Decimal)
    for line in rows:
        settled_line = line.invoice.status in PurchaseInvoice.SETTLED
        found[_key(line)] += line.matched if settled_line else _billed(line)
    return found


# Comparer.


@dataclass
class Check:
    """Une ligne facturée, face à ce qui est attendu."""

    line: PurchaseInvoiceLine
    quantity: Decimal | None = None
    price: Decimal | None = None
    rate: Decimal | None = None
    matched: Decimal = ZERO
    gaps: dict = field(default_factory=dict)
    parts: list = field(default_factory=list)
    # Toutes les livraisons de la ligne, et où cette facture commence.
    whole: list = field(default_factory=list)
    start: Decimal = ZERO

    def note(self, kind, net, gross, currency) -> None:
        net, gross = money.quantize(net, currency), money.quantize(gross, currency)
        if net or gross:
            self.gaps[str(kind)] = {"net": net, "gross": gross, "over": kind in CREDIT_ONLY}

    @property
    def over(self) -> list[str]:
        return [kind for kind, gap in self.gaps.items() if gap["over"]]


def version_lines(order_ids) -> tuple[dict, dict]:
    """{(commande, clé): ligne} et {(commande, clé): (montant, frais)} des versions en vigueur."""
    lines, fees = {}, {}
    versions = PurchaseOrderVersion.objects.filter(
        order__in=order_ids, status=orders.Content.CURRENT
    ).prefetch_related("lines__stock_item", "fees")
    for version in versions:
        for line in version.lines.all():
            lines[(version.order_id, line.line_key)] = line
        for row in version.fees.all():
            key = (version.order_id, fee(row.kind))
            amount, _ = fees.get(key, (ZERO, None))
            fees[key] = (amount + row.amount, row)
    return lines, fees


def net_price(line) -> Decimal:
    """Prix d'une unité d'achat, remise déduite."""
    return line.unit_price * (1 - line.discount_percent / HUNDRED)


def compare(invoice) -> list[Check]:
    """Chaque ligne est comparée seule : deux erreurs ne se compensent pas (décision A8)."""
    lines = list(invoice.lines.order_by("position"))
    order_ids = {line.order_id for line in lines if line.order_id}
    known, fees = version_lines(order_ids)
    got, gone = arrived(valid_receipts(order_ids)), taken(order_ids, but=invoice)
    found = []
    for line in lines:
        check, tax = Check(line), ONE + line.tax_rate / HUNDRED
        found.append(check)
        amount = line.quantity * line.unit_price
        if line.order_id is None:
            check.note(Gap.ALONE, amount, amount * tax, invoice.currency)
            continue
        key = _key(line)
        if line.fee_kind:
            asked, row = fees.get(key, (ZERO, None))
            check.rate = row.tax_rate if row else line.tax_rate
            check.quantity, check.price = ONE, max(asked - gone[key], ZERO)
            check.matched = justified = min(amount, check.price)
            excess = amount - justified
            check.note(Gap.FEE, excess, excess * tax, invoice.currency)
        else:
            justified = _article(check, invoice, known.get(key), got.get(key, []), gone[key], tax)
        gone[key] += _billed(line)
        drift = justified * (line.tax_rate - check.rate) / HUNDRED
        check.note(Gap.TAX, drift, drift, invoice.currency)
    _tolerate(invoice, found)
    return found


def _article(check, invoice, source, parts, start, tax) -> Decimal:
    """Quantité et prix d'un article ; rend sa valeur justifiée, au prix de la commande."""
    line, asked = check.line, _billed(check.line)
    available = max(sum((part.quantity for part in parts), ZERO) - start, ZERO)
    whole = abs(asked - available) < DUST
    matched = available if whole else min(asked, available)
    check.parts, check.whole, check.start = after(parts, start, matched), parts, start
    check.quantity = (available / line.factor).quantize(PRECISION)
    check.matched = matched
    check.price = net_price(source) if source else line.unit_price
    check.rate = source.tax_rate if source else line.tax_rate
    if matched:
        # Une commande modifiée entre deux livraisons a deux prix : chacune garde le sien.
        value = sum((part.price * quantity for part, quantity in check.parts), ZERO)
        check.price = value / matched * line.factor
    good = line.quantity if whole else matched / line.factor
    excess = (line.quantity - good) * line.unit_price
    check.note(Gap.QUANTITY, excess, excess * tax, invoice.currency)
    rise = good * (line.unit_price - check.price)
    check.note(Gap.PRICE, rise, rise * tax, invoice.currency)
    return good * check.price


def _tolerate(invoice, checks) -> None:
    """Un écart passe s'il respecte le pourcentage et si leur somme reste sous le montant fixé
    (RG-FFO-06). Payer moins que prévu n'a pas besoin d'accord."""
    percent, most = (
        Decimal(parameters.get(f"purchasing.invoice_tolerance_{name}", invoice.establishment_id))
        for name in ("percent", "amount")
    )
    small, whole = [], ZERO
    for check in checks:
        for kind, gap in check.gaps.items():
            if gap["over"] or (kind != Gap.TAX and gap["net"] < 0):
                continue
            if kind == Gap.PRICE:
                base, part = check.price, check.line.unit_price - check.price
            elif kind == Gap.FEE:
                base, part = check.price, gap["net"]
            else:
                base, part = check.rate, abs(check.line.tax_rate - check.rate)
            whole += abs(gap["net"])
            if part * HUNDRED > percent * base:
                gap["over"] = True
            else:
                small.append(gap)
    if small and not _under(invoice, whole, most):
        for gap in small:
            gap["over"] = True


def _under(invoice, amount, most) -> bool:
    try:
        rate, _ = common.rate_on(invoice.establishment, invoice.currency, invoice.invoiced_on)
    except Refused:
        return False  # Sans taux, le montant ne se vérifie pas.
    return amount * rate <= most


def exchange_gap(checks, rate) -> Decimal:
    """Effet du change entre la réception et la facture, sur la part justifiée (RG-FFO-07)."""
    return sum(
        (
            quantity * part.price * (rate - part.receipt.exchange_rate)
            for check in checks
            for part, quantity in check.parts
        ),
        ZERO,
    )


def disputed(lines, currency) -> Decimal:
    """Avoirs attendus, taxes comprises."""
    found = sum((Decimal(line.gaps[kind]["gross"]) for line in lines for kind in line.credit), ZERO)
    return money.quantize(max(found, ZERO), currency)


# Avancement d'une commande (décision A5).


def progress_of(order) -> str:
    version = orders.current_of(order)
    if version is None:
        return progress.NONE
    billed = taken([order.pk])
    got = arrived(valid_receipts([order.pk])) if order.status == PurchaseOrder.Status.CLOSED else {}
    have = whole = 0
    lines = list(version.lines.all())
    for line in lines:
        key = (order.pk, line.line_key)
        target = progress.ordered(line)
        if order.status == PurchaseOrder.Status.CLOSED:
            target = sum((part.quantity for part in got.get(key, [])), ZERO)
        have += billed[key] > 0
        whole += billed[key] >= target - DUST
    if not have:
        return progress.NONE
    return progress.COMPLETE if whole == len(lines) else progress.PARTIAL


# À facturer.


def billable(establishment_id):
    """Un achat direct est déjà payé, reçu à l'appui (5.6)."""
    return orders.of_place(establishment_id).filter(
        status__in=(*PurchaseOrder.LIVE, PurchaseOrder.Status.CLOSED), direct=False
    )


def offered(establishment_id, *, supplier_id, currency, but=None) -> dict:
    """Commandes de ce fournisseur et livraisons pas encore facturées (8.1)."""
    found = {
        order.pk: order
        for order in billable(establishment_id)
        .filter(supplier_id=supplier_id, currency=currency)
        .order_by("created_at", "pk")
    }
    known, fees = version_lines(found)
    got, gone = arrived(valid_receipts(found)), taken(found, but=but)
    receipts, contents = {}, defaultdict(list)
    for key, line in known.items():
        left = after(got.get(key, []), gone[key])
        contents[key[0]].append(
            {
                "source": line,
                "price": net_price(line),
                "ordered": line.quantity,
                "left": _in_unit(sum((n for _, n in left), ZERO), line),
            }
        )
        for part, quantity in left:
            if quantity > DUST:
                row = receipts.setdefault(part.receipt.pk, {"receipt": part.receipt, "lines": []})
                row["lines"].append(
                    {"line_key": key[1], "quantity": _in_unit(quantity, line), "label": line.label}
                )
    charges = defaultdict(list)
    for (order_id, key), (amount, row) in fees.items():
        left = max(amount - gone[(order_id, key)], ZERO)
        charges[order_id].append({"kind": row.kind, "left": left, "tax_id": row.tax_id})
    live = [
        {"order": order, "lines": contents[pk], "fees": charges[pk]}
        for pk, order in found.items()
        # Une commande soldée et toute facturée n'a plus rien à proposer.
        if order.status in PurchaseOrder.LIVE or any(row["left"] > 0 for row in contents[pk])
    ]
    return {
        "receipts": sorted(receipts.values(), key=lambda row: row["receipt"].received_on),
        "orders": live,
    }


def _in_unit(quantity, line) -> Decimal:
    return (quantity / line.factor).quantize(PRECISION)


# Rapports.


def not_invoiced(place, day) -> list[dict]:
    """Livraisons reçues à cette date et pas encore couvertes par une facture contrôlée, au taux
    de leur jour. Une contrepassation faite après la date n'y change rien."""
    Receipt, Return = PurchaseReceipt.Status, PurchaseReturn.Status
    ids = billable(place.pk).values("pk")
    rows = PurchaseReceiptLine.objects.filter(
        receipt__order__in=ids,
        receipt__received_on__lte=day,
        receipt__status__in=(Receipt.VALIDATED, Receipt.REVERSED),
    )
    undone = [
        receipt.pk
        for receipt in PurchaseReceipt.objects.filter(order__in=ids, status=Receipt.REVERSED)
        if sequences.operating_date(place, receipt.reversed_at) <= day
    ]
    back = [
        row
        for row in progress.returned(
            receipt_line__receipt__order__in=ids,
            purchase_return__returned_on__lte=day,
            purchase_return__status__in=(Return.VALIDATED, Return.REVERSED),
        )
        if row.purchase_return.status == Return.VALIDATED
        or sequences.operating_date(place, row.purchase_return.reversed_at) > day
    ]
    got = arrived(rows.exclude(receipt__in=undone), back)
    gone, found = taken({pk for pk, _ in got}, until=day, settled=True), []
    waiting = set(
        PurchaseInvoiceLine.objects.filter(
            order__in=ids, invoice__status__in=PurchaseInvoice.OPEN, line_key__isnull=False
        ).values_list("order_id", "line_key")
    )
    for key, parts in got.items():
        for part, quantity in after(parts, gone[key]):
            if quantity <= DUST:
                continue
            source = part.source
            found.append(
                {
                    "receipt_id": part.receipt.pk,
                    "order_id": key[0],
                    "day": part.receipt.received_on,
                    "number": part.receipt.number,
                    "supplier": part.receipt.order.supplier.name,
                    "label": part.line.label,
                    "unit": source.unit or (source.stock_item.unit if source.stock_item_id else ""),
                    "quantity": _in_unit(quantity, source),
                    "value": (quantity * part.price * part.receipt.exchange_rate).quantize(
                        Decimal("0.01")
                    ),
                    # Une facture est saisie, mais pas encore bonne à payer.
                    "checking": key in waiting,
                }
            )
    return sorted(found, key=lambda row: (row["day"], row["number"]))


ACCEPTED, TOLERATED, CREDITED, OPEN = OUTCOMES = ("accepte", "tolere", "avoir", "en_litige")


def variances(place, start, end) -> list[dict]:
    """Écarts des factures de la période, et qui les a acceptés. Une facture rejetée n'en a plus."""
    rows = list(
        PurchaseInvoice.objects.filter(
            establishment=place, invoiced_on__gte=start, invoiced_on__lte=end
        )
        .exclude(status=Status.REJECTED)
        .select_related("supplier")
        .prefetch_related("lines")
        .order_by("-invoiced_on", "supplier_number")
    )
    people, found = approvals.names({row.variance_by_id for row in rows} - {None}), []
    for invoice in rows:
        for line in sorted(invoice.lines.all(), key=lambda row: row.position):
            for kind, gap in line.gaps.items():
                over = gap["over"]
                if kind in line.credit:
                    outcome = CREDITED
                elif invoice.status in PurchaseInvoice.OPEN:
                    outcome = OPEN if over else TOLERATED
                else:
                    outcome = ACCEPTED if over else TOLERATED
                accepted = outcome == ACCEPTED
                found.append(
                    {
                        "invoice_id": invoice.pk,
                        "day": invoice.invoiced_on,
                        "number": invoice.supplier_number,
                        "supplier": invoice.supplier.name,
                        "label": line.label,
                        "kind": kind,
                        "amount": Decimal(gap["net"]),
                        "currency": invoice.currency,
                        "outcome": outcome,
                        "accepted_by": people.get(invoice.variance_by_id, "") if accepted else "",
                        "reason": invoice.variance_reason if accepted else "",
                    }
                )
    return found


def schedule(place) -> dict:
    """Échéancier : ce qui reste à payer aujourd'hui, la plus proche échéance d'abord."""
    today, rows, totals = movements.day_of(place.pk), [], defaultdict(Decimal)
    late = defaultdict(Decimal)
    payable = (
        PurchaseInvoice.objects.filter(establishment=place, status=Status.PAYABLE)
        .select_related("supplier")
        .order_by("due_on", "invoiced_on", "pk")
    )
    for balance in credit_facts.balances(payable).values():
        invoice, amount = balance.invoice, balance.due
        if not amount:
            continue  # Des avoirs la couvrent toute.
        days = max((today - invoice.due_on).days, 0)
        totals[invoice.currency] += amount
        late[invoice.currency] += amount if days else ZERO
        rows.append(
            {
                "invoice_id": invoice.pk,
                "number": invoice.supplier_number,
                "supplier": invoice.supplier.name,
                "invoiced_on": invoice.invoiced_on,
                "due_on": invoice.due_on,
                "days": days,
                "amount": amount,
                "currency": invoice.currency,
            }
        )
    return {
        "rows": rows,
        "totals": [
            {"currency": code, "amount": amount, "late": late[code]}
            for code, amount in sorted(totals.items())
        ],
    }


def in_gap(establishment_id) -> list[dict]:
    """Factures en écart, la plus ancienne d'abord (10.1)."""
    today = movements.day_of(establishment_id)
    rows = (
        PurchaseInvoice.objects.filter(establishment_id=establishment_id, status=Status.GAP)
        .select_related("supplier")
        .prefetch_related(Prefetch("lines", to_attr="content"))
        .order_by("invoiced_on", "pk")
    )
    return [
        {
            "id": row.pk,
            "number": row.supplier_number,
            "supplier": row.supplier.name,
            "days": max((today - row.invoiced_on).days, 0),
            "amount": sum(
                (
                    abs(Decimal(gap["gross"]))
                    for line in row.content
                    for gap in line.gaps.values()
                    if gap["over"]
                ),
                ZERO,
            ),
            "currency": row.currency,
            "asked": row.asked_at is not None,
        }
        for row in rows
    ]

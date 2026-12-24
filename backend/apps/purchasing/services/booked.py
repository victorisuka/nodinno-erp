"""Ce que les Achats racontent à la comptabilité (Comptabilité, 7.4, 7.5 et 15.6).

Une livraison vaut son prix de commande, taxes à part : c'est une facture à recevoir. La facture
reprend exactement ce que chaque livraison avait compté, au taux de cette livraison ; le reste est
un écart de prix, un litige qui attend un avoir, ou un arrondi. Chaque montant est donné ici, à la
précision de sa devise : la comptabilité ne relit aucune table des achats.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from apps.core.models import DomainEvent
from apps.core.services import domain_events
from apps.inventory.services import movements
from apps.socle.services import money

from ..models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnCredit,
)
from . import credit_facts, invoice_facts, progress

PRODUCER = "purchasing"
VERSION = 2
Gap = PurchaseInvoiceLine.Gap
ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
DUST = invoice_facts.DUST


@dataclass(frozen=True)
class Sum:
    """Un montant et sa taxe récupérable ; une taxe perdue fait partie du montant."""

    net: Decimal = ZERO
    tax: Decimal = ZERO

    def __add__(self, other):
        return Sum(self.net + other.net, self.tax + other.tax)

    def __sub__(self, other):
        return Sum(self.net - other.net, self.tax - other.tax)

    def __bool__(self):
        return bool(self.net or self.tax)

    @property
    def gross(self) -> Decimal:
        return self.net + self.tax


NOTHING = Sum()


def _unit(currency) -> Decimal:
    return ONE.scaleb(-money.currency(currency).decimals)


def _round(value, currency) -> Decimal:
    return value.quantize(_unit(currency), ROUND_HALF_UP)


def publish(kind, payload) -> None:
    domain_events.publish(f"purchasing.{kind}", payload, producer=PRODUCER, version=VERSION)


def supplier(row) -> dict:
    return {"supplier_id": str(row.pk), "supplier_code": row.code, "supplier_name": row.name}


# Marchandises : la valeur de commande d'une ligne reçue.


def _taxed(value, rate, recoverable, currency) -> Sum:
    tax = value * rate / HUNDRED
    if recoverable:
        return Sum(_round(value, currency), _round(tax, currency))
    return Sum(_round(value + tax, currency))


def _whole(line) -> Decimal:
    return line.accepted * line.factor


def _upto(line, source, quantity, currency) -> Sum:
    """Valeur des premières unités d'une ligne reçue, sans les frais. Une part est la différence
    de deux de ces valeurs : la somme des parts retombe juste."""
    whole = _whole(line)
    if whole - quantity < DUST:
        quantity = whole
    value = quantity * invoice_facts.net_price(source) / source.factor
    return _taxed(value, source.tax_rate, source.tax_recoverable, currency)


def _part(line, source, start, quantity, currency) -> Sum:
    return _upto(line, source, start + quantity, currency) - _upto(line, source, start, currency)


def _nature(line) -> dict:
    """Famille de l'article, dont dépend le compte ; vide et non stocké pour une prestation."""
    item = line.stock_item if line.stock_item_id else None
    return {"family": item.family.strip() if item else "", "stocked": item is not None}


class Lines:
    """Montants cumulés par famille et par ce qui les distingue."""

    def __init__(self):
        self.rows = {}

    def add(self, amount, **key) -> None:
        if amount:
            key = tuple(key.items())
            self.rows[key] = self.rows.get(key, NOTHING) + amount

    def shown(self) -> list[dict]:
        return [
            {**dict(key), "net": str(amount.net), "tax": str(amount.tax)}
            for key, amount in self.rows.items()
            if amount
        ]


class Taxes:
    """Taxe récupérable d'un document, par taxe et par taux, avec sa base."""

    def __init__(self):
        self.rows = {}

    def add(self, line, net, tax) -> None:
        if line.tax_recoverable and tax:
            key = (line.tax_name, line.tax_rate)
            base, amount = self.rows.get(key, (ZERO, ZERO))
            self.rows[key] = (base + net, amount + tax)

    def shown(self) -> list[dict]:
        return [
            {"code": name, "rate": str(rate), "base": str(base), "amount": str(amount)}
            for (name, rate), (base, amount) in sorted(self.rows.items())
        ]


def _billed_taxes(row) -> Taxes:
    found = Taxes()
    for line in row.lines.all():
        found.add(line, line.total_ht, line.total_tax)
    return found


# Frais d'approche : comptés avec les livraisons, facturés à leur rythme.


def _fee_part(row, currency) -> Decimal:
    """Frais repartis avec ce qui doit être remplacé : la livraison suivante les reprendra."""
    source = row.receipt_line
    return _round(source.fees * row.gone / _whole(source), currency)


def _fees_waiting(order, change=ZERO) -> Decimal:
    """Frais comptés à la livraison et pas encore facturés, taxe perdue comprise. `change` : ce
    qu'il faut ajouter aux frais livrés pour revenir avant le fait raconté."""
    counted = sum(
        PurchaseReceiptLine.objects.filter(
            receipt__order=order, receipt__status=PurchaseReceipt.Status.VALIDATED
        ).values_list("fees", flat=True),
        ZERO,
    )
    counted -= sum((_fee_part(row, order.currency) for row in progress.replaced([order.pk])), ZERO)
    billed = PurchaseInvoiceLine.objects.filter(
        order=order, invoice__status__in=PurchaseInvoice.SETTLED
    ).exclude(fee_kind="")
    counted -= sum((_fee(line).net for line in billed), ZERO)
    return max(counted + change, ZERO)


def _fee(line) -> Sum:
    """Part justifiée de frais facturés."""
    currency = line.invoice.currency
    return _taxed(line.matched, line.expected_tax_rate or ZERO, line.tax_recoverable, currency)


def _share(lines, total, weights, currency) -> list[tuple]:
    """[(ligne, montant)] : `total` réparti selon ces poids, sans reste."""
    whole, seen, given, found = sum(weights, ZERO), ZERO, ZERO, []
    for line, weight in zip(lines, weights, strict=True):
        if not whole or not weight:
            continue
        seen += weight
        upto = _round(total * seen / whole, currency)
        found.append((line, upto - given))
        given = upto
    return found


# Réceptions.


def _sources(receipt) -> dict:
    return {line.line_key: line for line in receipt.order_version.lines.all()}


def receipt(kind, row, order) -> None:
    """Réception validée, ou contrepassée : les mêmes montants, que la comptabilité retire."""
    currency, goods = order.currency, Lines()
    lines = list(row.lines.filter(accepted__gt=0).select_related("stock_item").order_by("position"))
    sources = _sources(row)
    taxes = Taxes()
    for line in lines:
        value = _upto(line, sources[line.line_key], _whole(line), currency)
        goods.add(value, **_nature(line))
        taxes.add(sources[line.line_key], value.net, value.tax)
    fees = sum((line.fees for line in lines), ZERO)
    validated = row.status == PurchaseReceipt.Status.VALIDATED
    change = abs(_fees_waiting(order) - _fees_waiting(order, -fees if validated else fees))
    for line, amount in _share(lines, change, [line.fees for line in lines], currency):
        goods.add(Sum(amount), **_nature(line))
    direct_tax = ZERO
    if order.direct:
        direct_tax = _direct_fees(row, goods, fees, currency)
        for fee in row.order_version.fees.all():
            taxes.add(fee, fee.total_ht, fee.total_tax)
    found = goods.shown()
    total = sum((Decimal(r["net"]) + Decimal(r["tax"]) for r in found), direct_tax)
    paid = money.quantize(row.order_version.total, currency) if order.direct else total
    publish(
        kind,
        {
            "receipt_id": str(row.pk),
            "establishment_id": str(row.establishment_id),
            "number": row.number,
            "delivery_note": row.delivery_note,
            "order_id": str(order.pk),
            "order_number": order.number,
            **supplier(order.supplier),
            "received_on": row.received_on.isoformat(),
            "business_date": _day_of(row, validated),
            # Achat au marché : le reçu vaut facture, il n'y aura rien à recevoir (5.6).
            "direct_purchase": order.direct,
            "currency": currency,
            "exchange_rate": str(row.exchange_rate),
            "base_currency": row.base_currency,
            "lines": found,
            "direct_tax": str(direct_tax),
            # Le reçu vaut facture : sa taxe se déclare.
            "taxes": taxes.shown() if order.direct else [],
            "total": str(paid),
            # Coût d'entrée du stock, dans la devise de l'établissement.
            "value": str(
                money.quantize(sum((line.value or ZERO for line in lines), ZERO), row.base_currency)
            ),
        },
    )


def _day_of(row, validated) -> str:
    """Une contrepassation se compte le jour où elle est faite."""
    if validated:
        return (getattr(row, "received_on", None) or row.returned_on).isoformat()
    return movements.day_of(row.establishment_id, row.reversed_at).isoformat()


def _direct_fees(row, goods, counted, currency) -> Decimal:
    """Aucune facture ne viendra : les frais qu'aucun article n'a pris se comptent tout de suite.
    Rend leur taxe récupérable."""
    fees = list(row.order_version.fees.all())
    kept = [fee for fee in fees if not fee.tax_recoverable]
    net = sum((fee.total_ht for fee in fees), ZERO) + sum((fee.total_tax for fee in kept), ZERO)
    goods.add(Sum(_round(net, currency) - counted), family="", stocked=False)
    tax = sum((fee.total_tax for fee in fees if fee.tax_recoverable), ZERO)
    return _round(tax, currency)


# Factures.


def _extra(check) -> tuple[Sum, Sum]:
    """(écart accepté, avoir attendu) d'une ligne, taxe récupérable à part."""
    line, accepted, awaited = check.line, NOTHING, NOTHING
    for kind, gap in line.gaps.items():
        net, gross = Decimal(gap["net"]), Decimal(gap["gross"])
        tax = gross if kind == Gap.TAX else gross - net
        amount = Sum(gross - tax, tax) if line.tax_recoverable else Sum(gross)
        if kind in line.credit:
            awaited += amount
        else:
            accepted += amount
    return accepted, awaited


def _awaited(lines, currency) -> tuple[Decimal, Decimal, Decimal]:
    """Avoir attendu pour les écarts d'une facture : total, taxe récupérable, toute taxe."""
    gross = tax = every = ZERO
    for line in lines:
        for kind in line.credit:
            gap = line.gaps[kind]
            whole = Decimal(gap["gross"])
            part = whole if kind == Gap.TAX else whole - Decimal(gap["net"])
            gross, every = gross + whole, every + part
            tax += part if line.tax_recoverable else ZERO
    return tuple(max(money.quantize(value, currency), ZERO) for value in (gross, tax, every))


def _cleared(check, currency):
    """[(livraison, montant)] : ce que cette ligne reprend de chaque livraison."""
    start, left = check.start, check.matched
    for part in check.whole:
        if start >= part.quantity:
            start -= part.quantity
            continue
        quantity = min(part.quantity - start, left)
        if quantity <= 0:
            return
        yield part, _part(part.line, part.source, start, quantity, currency)
        start, left = ZERO, left - quantity


def invoice(row, checks, facts) -> None:
    """Facture bonne à payer."""
    currency = row.currency
    unit = _unit(currency)
    cleared, direct, gaps = Lines(), Lines(), Lines()
    direct_tax, fees, parts = ZERO, {}, 0
    for check in checks:
        line = check.line
        accepted, _ = _extra(check)
        nature = {"family": "", "stocked": False}
        if line.fee_kind:
            fees.setdefault(line.order_id, []).append(_fee(line))
        for part, amount in _cleared(check, currency):
            nature, parts = _nature(part.line), parts + 1
            cleared.add(
                amount,
                piece_id=str(line.order_id),
                rate=str(part.receipt.exchange_rate),
                base_currency=part.receipt.base_currency,
                day=part.receipt.received_on.isoformat(),
            )
        gaps.add(Sum(accepted.net), **nature)
        direct_tax += accepted.tax
    for order_id, amounts in fees.items():
        whole = sum(amounts, NOTHING)
        known, extra = _fees_billed(order_id, whole.net)
        if known:
            last = _last_receipt(order_id)
            cleared.add(
                Sum(known),
                piece_id=str(order_id),
                rate=str(last.exchange_rate),
                base_currency=last.base_currency,
                day=last.received_on.isoformat(),
            )
        direct.add(Sum(extra), family="", stocked=False)
        direct_tax += whole.tax
    waiting, waiting_tax, _ = _awaited([check.line for check in checks], currency)
    counted = direct_tax + waiting
    for lines in (cleared, direct, gaps):
        counted += sum((amount.gross for amount in lines.rows.values()), ZERO)
    rounding = row.total - counted
    if abs(rounding) > unit * (len(checks) * 2 + parts + 1):
        # Trop pour un arrondi : quelqu'un doit le voir.
        gaps.add(Sum(rounding), family="", stocked=False)
        rounding = ZERO
    publish(
        "supplier_invoice_approved",
        {
            **facts,
            "invoice_id": str(row.pk),
            "establishment_id": str(row.establishment_id),
            **supplier(row.supplier),
            "invoiced_on": row.invoiced_on.isoformat(),
            "due_on": row.due_on.isoformat(),
            "exchange_rate": str(row.exchange_rate),
            "base_currency": row.base_currency,
            "exchange_gap": str(
                money.quantize(
                    invoice_facts.exchange_gap(checks, row.exchange_rate), row.base_currency
                )
            ),
            # Reprise des livraisons, chacune au taux de son jour.
            "cleared": cleared.shown(),
            # Frais facturés sans être passés par une livraison.
            "direct": direct.shown(),
            "variances": gaps.shown(),
            "direct_tax": str(direct_tax),
            "awaited": str(waiting),
            "awaited_tax": str(waiting_tax),
            "taxes": _billed_taxes(row).shown(),
            "rounding": str(money.quantize(rounding, currency)),
        },
    )


def _fees_billed(order_id, net) -> tuple[Decimal, Decimal]:
    """(déjà compté avec une livraison, compté maintenant). La facture est déjà enregistrée."""
    order = PurchaseOrder.objects.get(pk=order_id)
    known = min(_fees_waiting(order, net) - _fees_waiting(order), net)
    return known, net - known


def _last_receipt(order_id) -> PurchaseReceipt:
    rows = PurchaseReceipt.objects.filter(
        order_id=order_id, status=PurchaseReceipt.Status.VALIDATED
    )
    return rows.order_by("-received_on", "-validated_at").first()


# Retours.


def _credit(credit) -> tuple[Sum, Decimal]:
    """Avoir attendu pour ce qui était déjà facturé, et toute sa taxe."""
    line = credit.invoice_line
    rate = line.expected_tax_rate if Gap.TAX in line.credit else line.tax_rate
    tax = _round(credit.amount * rate / (HUNDRED + rate), line.invoice.currency)
    if line.tax_recoverable:
        return Sum(credit.amount - tax, tax), tax
    return Sum(credit.amount), tax


def _published(kind, key, pk) -> DomainEvent | None:
    return DomainEvent.objects.filter(
        kind=f"purchasing.{kind}", schema_version=VERSION, payload__contains={key: str(pk)}
    ).first()


def _given_back(row, order) -> list[dict]:
    """La valeur de la réception pour ce qui n'était pas facturé, celle de la facture pour le
    reste : l'avoir la soldera."""
    receipt_, goods, sources = row.receipt, Lines(), _sources(row.receipt)
    earlier = {}
    for other in progress.returned(
        receipt_line__receipt=receipt_, purchase_return__status=PurchaseReturn.Status.VALIDATED
    ):
        if other.purchase_return_id != row.pk:
            earlier[other.receipt_line_id] = earlier.get(other.receipt_line_id, ZERO) + other.gone
    for line in progress.returned(purchase_return=row):
        source = line.receipt_line
        if line.gone > 0:
            end = _whole(source) - earlier.get(source.pk, ZERO)
            goods.add(
                _part(source, sources[source.line_key], end - line.gone, line.gone, order.currency),
                **_nature(source),
                piece_id=str(order.pk),
                rate=str(receipt_.exchange_rate),
                base_currency=receipt_.base_currency,
                day=receipt_.received_on.isoformat(),
            )
        for credit in line.credits.select_related("invoice_line__invoice"):
            invoice_ = credit.invoice_line.invoice
            goods.add(
                _credit(credit)[0],
                **_nature(source),
                piece_id=str(invoice_.pk),
                rate=str(invoice_.exchange_rate),
                base_currency=invoice_.base_currency,
                day=invoice_.invoiced_on.isoformat(),
            )
    return goods.shown()


def goods_return(kind, row, order) -> None:
    validated = row.status == PurchaseReturn.Status.VALIDATED
    # Annulé, un retour rend exactement ce qu'il avait repris.
    before = None if validated else _published("goods_returned", "return_id", row.pk)
    found = before.payload["lines"] if before else _given_back(row, order)
    fees = Lines()
    if row.outcome == PurchaseReturn.Outcome.REPLACEMENT:
        lines = progress.returned(purchase_return=row)
        parts = [_fee_part(line, order.currency) for line in lines]
        moved = sum(parts, ZERO)
        change = abs(_fees_waiting(order) - _fees_waiting(order, moved if validated else -moved))
        for line, amount in _share(lines, change, parts, order.currency):
            fees.add(
                Sum(amount),
                **_nature(line.receipt_line),
                piece_id=str(order.pk),
                rate=str(row.receipt.exchange_rate),
                base_currency=row.receipt.base_currency,
                day=row.receipt.received_on.isoformat(),
            )
    fees = fees.shown()
    publish(
        kind,
        {
            "return_id": str(row.pk),
            "number": row.number,
            "receipt_id": str(row.receipt_id),
            "receipt_number": row.receipt.number,
            "establishment_id": str(row.establishment_id),
            "order_id": str(order.pk),
            **supplier(order.supplier),
            "outcome": row.outcome,
            "returned_on": row.returned_on.isoformat(),
            "business_date": _day_of(row, validated),
            "currency": order.currency,
            "lines": found,
            "fees": fees,
            "total": str(
                sum((Decimal(r["net"]) + Decimal(r["tax"]) for r in [*found, *fees]), ZERO)
            ),
            "base_currency": row.base_currency,
            "value": str(
                money.quantize(
                    sum((line.value for line in row.lines.all()), ZERO), row.base_currency
                )
            ),
        },
    )


# Avoirs.


def _expected(note) -> tuple:
    """(attente, son total, sa taxe récupérable, toute sa taxe), avant que cet avoir compte."""
    invoice_ = note.invoice
    entry = next(
        (
            entry
            for entry in credit_facts.balance(invoice_).expected
            if entry.kind == note.kind
            and (entry.source.pk if entry.source else None) == note.purchase_return_id
        ),
        None,
    )
    if entry is None:
        return None, ZERO, ZERO, ZERO
    if note.kind == note.Kind.GAP:
        return entry, *_awaited(invoice_.lines.all(), invoice_.currency)
    found = [
        _credit(credit)
        for credit in PurchaseReturnCredit.objects.filter(
            invoice_line__invoice=invoice_, return_line__purchase_return=note.purchase_return_id
        ).select_related("invoice_line__invoice")
    ]
    whole = sum((amount for amount, _ in found), NOTHING)
    return entry, whole.gross, whole.tax, sum((tax for _, tax in found), ZERO)


def _credited_taxes(row, tax) -> list[dict]:
    """Un avoir ne donne que sa taxe totale : son taux n'est sûr que si la facture n'en a qu'un."""
    found = _billed_taxes(row).rows
    if len(found) != 1 or not tax:
        return []
    ((name, rate), _) = next(iter(found.items()))
    base = money.quantize(tax * HUNDRED / rate, row.currency)
    return [{"code": name, "rate": str(rate), "base": str(base), "amount": str(tax)}]


def credit_note(note) -> dict:
    """Ce qu'un avoir solde, à demander avant de l'enregistrer comme contrôlé : ce qui était
    attendu, puis une remise pour ce qui dépasse."""
    row, currency = note.invoice, note.invoice.currency
    entry, whole, tax, every = _expected(note)
    received = entry.received if entry else ZERO
    waiting = max(whole - received, ZERO)
    cleared = min(note.total, waiting)
    allowed = _unit(currency) * max(row.lines.count(), 1)
    if 0 < waiting - cleared <= allowed:
        cleared = waiting  # Le fournisseur arrondit à sa façon.
    rounding = cleared - note.total if cleared > note.total else ZERO

    def upto(value):
        return _round(tax * value / whole, currency) if whole else ZERO

    cleared_tax = upto(received + cleared) - upto(received)
    if not every:
        lines = row.lines.all()
        every = sum((line.total_tax for line in lines), ZERO)
        tax = sum((line.total_tax for line in lines if line.tax_recoverable), ZERO)
    written = _round(note.total_tax * tax / every, currency) if every else ZERO
    beyond, gap = max(note.total - cleared, ZERO), written - cleared_tax
    if not beyond and abs(gap) <= allowed:
        gap = ZERO
    return {
        "cleared": str(money.quantize(cleared, currency)),
        "cleared_tax": str(cleared_tax),
        # Au-delà de l'attente : geste commercial, taxe à part.
        "discount": str(money.quantize(beyond - gap if beyond else ZERO, currency)),
        # Taxe reprise en plus, ou en moins, de celle qui était attendue.
        "direct_tax": str(gap),
        "variance": str(ZERO if beyond else gap),
        "rounding": str(money.quantize(rounding, currency)),
        "taxes": _credited_taxes(row, written),
        "invoice_rate": str(row.exchange_rate),
        "invoiced_on": row.invoiced_on.isoformat(),
        "invoice_number": row.supplier_number,
    }

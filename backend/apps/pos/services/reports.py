"""Rapport de fin de service (8.4) : par caisse, par service, par point de vente et par jour.

Il lit ce qui est réglé et figé, sans rien recalculer : montants des additions, encaissements et
avoirs du Socle. Le chiffre est rangé par devise ; un pourboire n'y entre jamais (RG-ADD-06).
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Min
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, spreadsheet
from apps.core.services.spreadsheet import MONEY, NUMBER, TEXT, Sheet
from apps.socle.models import CashSession, Payment
from apps.socle.services import documents, money

from ..models import (
    Bill,
    BillLine,
    BillRefund,
    Cancellation,
    EventCharge,
    Inclusion,
    LineDiscount,
    Meal,
    Order,
    Outlet,
    OutletRegister,
    RoomCharge,
    SessionReport,
)
from .bills import ORIGIN
from .clock import minutes, zone
from .orders import names, reduction

ZERO = Decimal(0)
MAX_DAYS = 31
LISTED = 50
# Une imputation annulée reste une vente du jour où elle a eu lieu (7.4).
SOLD = (Bill.Status.SETTLED, Bill.Status.ROOM_REVERSED)
CLOSED = (CashSession.Status.CLOSED, CashSession.Status.VALIDATED)


def _text(value, currency) -> str:
    return str(money.quantize(value, currency))


def _in_service(period, tz):
    """Le service d'une vente est celui de l'ouverture de la commande : un déjeuner payé tard
    reste un déjeuner."""
    if period is None:
        return lambda order: True
    start, end = minutes(period["start"]), minutes(period["end"])

    def inside(order):
        local = timezone.localtime(order.opened_at, tz)
        now = local.hour * 60 + local.minute
        return start <= now < end if start < end else now >= start or now < end

    return inside


class _Scope:
    """Ce que le rapport couvre : une caisse, ou des jours, avec un lieu et un service."""

    def __init__(
        self, establishment, *, session=None, start=None, end=None, outlet=None, service=""
    ):
        self.establishment, self.session, self.outlet = establishment, session, outlet
        self.start, self.end, self.service = start, end, service
        self.zone = zone(establishment.pk)
        period = None
        if service:
            if outlet is None:
                raise Refused("Choisissez d'abord un point de vente.", code="SERVICE_SANS_LIEU")
            period = next((row for row in outlet.services if row["name"] == service), None)
            if period is None:
                raise Refused("Service inconnu dans ce point de vente.", code="SERVICE_INCONNU")
        self.inside = _in_service(period, self.zone)

    def pick(self, rows, *, session, day, order="order"):
        """Lignes du périmètre ; `session`, `day` et `order` sont les chemins des champs."""
        rows = rows.filter(**{f"{order}__establishment_id": self.establishment.pk})
        if self.session:
            return list(rows.filter(**{session: self.session}))
        rows = rows.filter(**{f"{day}__gte": self.start, f"{day}__lte": self.end})
        if self.outlet:
            rows = rows.filter(**{f"{order}__outlet": self.outlet})
        return list(rows)

    def time(self, value) -> str:
        return timezone.localtime(value, self.zone).isoformat(timespec="minutes")


def _opening(bills) -> set:
    """Couverts et commandes ne comptent qu'une fois, avec la première part réglée."""
    ids = {bill.order_id for bill in bills}
    first = dict(
        Bill.objects.filter(order_id__in=ids, status__in=SOLD)
        .values_list("order_id")
        .annotate(at=Min("settled_at"))
    )
    # Deux parts réglées au même instant : une seule ouvre la commande.
    chosen = {}
    for bill in sorted(bills, key=lambda b: str(b.pk)):
        if bill.settled_at == first[bill.order_id]:
            chosen.setdefault(bill.order_id, bill.pk)
    return set(chosen.values())


def _sales(currency, bills, refunds, reversals, opening, people) -> dict:
    """Une devise : total, taxes, familles, articles et serveurs."""
    taxes, families, items = defaultdict(Decimal), {}, {}
    servers, orders_seen, covers = {}, 0, 0
    for bill in bills:
        order = bill.order
        row = servers.setdefault(order.server_id, {"orders": 0, "covers": 0, "total": ZERO})
        row["total"] += bill.total
        if bill.pk in opening:
            orders_seen, covers = orders_seen + 1, covers + (order.covers or 0)
            row["orders"] += 1
            row["covers"] += order.covers or 0
    lines = BillLine.objects.filter(bill__in=[b.pk for b in bills]).select_related(
        "line__item__category"
    )
    for line in lines:
        category = line.line.item.category
        for tax in line.taxes:
            taxes[tax["name"]] += Decimal(tax["amount"])
        for found, key, name in (
            (families, category.pk, category.name),
            (items, line.line.item_id, line.line.name),
        ):
            row = found.setdefault(
                key, {"name": name, "quantity": ZERO, "total_ht": ZERO, "total": ZERO}
            )
            row["quantity"] += line.quantity
            row["total_ht"] += line.total_ht
            row["total"] += line.total
        items[line.line.item_id]["family"] = category.name

    def text(value):
        return _text(value, currency)

    def shown(rows):
        ranked = sorted(rows.values(), key=lambda row: (-row["total"], row["name"]))
        return [
            {
                **row,
                "quantity": f"{row['quantity'].normalize():f}",
                "total_ht": text(row["total_ht"]),
                "total": text(row["total"]),
            }
            for row in ranked
        ]

    def average(total, count):
        return text(total / count) if count else None

    total = sum((bill.total for bill in bills), ZERO)
    back = sum((refund.credit_note.total for refund in refunds), ZERO)
    undone = sum((row.bill.total for row in reversals), ZERO)
    return {
        "currency": currency,
        "bills": len(bills),
        "orders": orders_seen,
        "covers": covers,
        "average": average(total, orders_seen),
        "total_ht": text(sum((bill.total_ht for bill in bills), ZERO)),
        "taxes": [{"name": name, "amount": text(taxes[name])} for name in sorted(taxes)],
        "total": text(total),
        "refunded": text(back),
        "room_reversed": text(undone),
        "net": text(total - back - undone),
        "families": shown(families),
        "items": shown(items),
        "servers": [
            {
                "name": people.get(pk, ""),
                **row,
                "total": text(row["total"]),
                "average": average(row["total"], row["orders"]),
            }
            for pk, row in sorted(servers.items(), key=lambda kv: -kv[1]["total"])
        ],
    }


def _payments(bills, people) -> tuple[list, list]:
    """Encaissements des additions par moyen, et pourboires par serveur."""
    servers = {str(bill.pk): bill.order.server_id for bill in bills}
    methods, tips = {}, defaultdict(Decimal)
    rows = Payment.objects.filter(origin_type=ORIGIN, origin_id__in=list(servers)).exclude(
        status=Payment.Status.REVERSED
    )
    for payment in rows.select_related("method"):
        row = methods.setdefault(
            (payment.method.name, payment.currency), {"count": 0, "amount": ZERO, "tips": ZERO}
        )
        row["count"] += 1
        row["amount"] += payment.amount
        row["tips"] += payment.tip
        if payment.tip:
            tips[(servers[payment.origin_id], payment.currency)] += payment.tip
    return (
        [
            {
                "method": method,
                "currency": currency,
                "count": row["count"],
                "amount": _text(row["amount"], currency),
                "tips": _text(row["tips"], currency),
            }
            for (method, currency), row in sorted(methods.items())
        ],
        sorted(
            (
                {
                    "server": people.get(pk, ""),
                    "currency": currency,
                    "amount": _text(amount, currency),
                }
                for (pk, currency), amount in tips.items()
            ),
            key=lambda row: (row["server"], row["currency"]),
        ),
    )


def _unpaid(bills, people) -> list[dict]:
    """Parts closes sans être payées en entier : reste dû, ou total nul (14.3)."""
    wanted = [bill for bill in bills if bill.left_due or bill.total == 0]
    paid = defaultdict(Decimal)
    rows = Payment.objects.filter(
        origin_type=ORIGIN, origin_id__in=[str(bill.pk) for bill in wanted]
    ).exclude(status=Payment.Status.REVERSED)
    for payment in rows.prefetch_related("allocations"):
        # Dû au moment du départ : un règlement venu plus tard ne réécrit pas ce service.
        paid[payment.origin_id] += sum(
            (a.invoice_amount for a in payment.allocations.all() if a.release_of_id is None), ZERO
        )
    result = []
    for bill in wanted:
        customer = bill.customer
        walk_in = customer is None or customer.walk_in_establishment_id
        due = max(bill.total - paid[str(bill.pk)], ZERO)
        result.append(
            {
                "order": bill.order.number,
                "invoice": bill.invoice.number if bill.invoice_id else "",
                "customer": "" if walk_in else customer.display_name,
                "currency": bill.currency,
                "amount": _text(due, bill.currency),
                "reason": bill.reason,
                "by": people.get(bill.settled_by_id, ""),
            }
        )
    return result


def _rooms(charges, reversals, scope, people) -> list[dict]:
    """Imputations du périmètre, puis celles qu'on y a annulées, en moins (8.4)."""

    def row(done, *, at, amount, by, reason=""):
        order = done.bill.order
        return {
            "at": scope.time(at),
            "order": order.number,
            "outlet": order.outlet.name,
            "room": done.room,
            "guest": done.guest,
            "currency": done.bill.currency,
            "amount": _text(amount, done.bill.currency),
            "reversed": bool(reason),
            "reason": reason,
            "by": people.get(by, ""),
        }

    return [
        row(c, at=c.bill.settled_at, amount=c.bill.total, by=c.bill.settled_by_id) for c in charges
    ] + [
        row(
            c,
            at=c.reversed_at,
            amount=-c.bill.total,
            by=c.reversed_by_id,
            reason=c.reversal_reason,
        )
        for c in reversals
    ]


def _events(charges, reversals, scope, people) -> list[dict]:
    """Additions au compte d'un événement, puis celles qu'on a annulées, en moins (10.4)."""

    def row(done, *, at, amount, by, reason=""):
        order = done.bill.order
        return {
            "at": scope.time(at),
            "order": order.number,
            "outlet": order.outlet.name,
            "event": done.event_number,
            "title": done.event_title,
            "currency": done.bill.currency,
            "amount": _text(amount, done.bill.currency),
            "reversed": bool(reason),
            "reason": reason,
            "by": people.get(by, ""),
        }

    return [
        row(c, at=c.bill.settled_at, amount=c.bill.total, by=c.bill.settled_by_id) for c in charges
    ] + [
        row(
            c,
            at=c.reversed_at,
            amount=-c.bill.total,
            by=c.reversed_by_id,
            reason=c.reversal_reason,
        )
        for c in reversals
    ]


def _included(rows) -> list[dict]:
    """Compris dans un séjour ou un événement : ni vente ni argent, au prix de la carte pour
    mémoire."""
    found = {}
    for row in rows:
        line, currency = row.line, row.line.order.currency
        unit = line.unit_price + sum((option.price for option in line.options.all()), ZERO)
        source = f"Événement {row.event_number}" if row.event_ref else Meal(row.meal).label
        entry = found.setdefault((source, line.name, currency), [0, ZERO])
        entry[0] += row.quantity
        entry[1] += unit * row.quantity
    return [
        {
            "meal": source,
            "item": name,
            "quantity": quantity,
            "currency": currency,
            "value": _text(value, currency),
        }
        for (source, name, currency), (quantity, value) in sorted(found.items())
    ]


def _cancelled(rows, scope, people) -> list[dict]:
    result = []
    for row in rows:
        line, order = row.line, row.line.order
        unit = line.unit_price + sum((option.price for option in line.options.all()), ZERO)
        result.append(
            {
                "at": scope.time(row.created_at),
                "order": order.number,
                "outlet": order.outlet.name,
                "item": line.name,
                "quantity": row.quantity,
                "currency": order.currency,
                "amount": _text(unit * row.quantity, order.currency),
                "prepared": row.prepared,
                "reason": row.reason,
                "by": people.get(row.requested_by_id, ""),
                "approved_by": people.get(row.approved_by_id, ""),
            }
        )
    return result


def _reduced(rows, bills, scope, people) -> list[dict]:
    """Remises et offerts : montant, motif, auteur et accord (8.4). Hors du chiffre d'affaires."""
    result = []
    for row in rows:
        line, order = row.line, row.line.order
        offered = row.kind == LineDiscount.Kind.OFFERED
        included = sum(i.quantity for i in line.inclusions.all() if i.withdrawn_at is None)
        payable = line.active_quantity - included
        amount = row.amount if offered else reduction(row, payable, order.currency)
        if not amount and not offered:
            continue  # Ligne annulée depuis.
        result.append(
            {
                "at": scope.time(row.created_at),
                "order": order.number,
                "outlet": order.outlet.name,
                "kind": row.kind,
                "item": line.name,
                "quantity": row.quantity if offered else payable,
                "percent": f"{row.percent.normalize():f}" if row.percent else None,
                "currency": order.currency,
                "amount": _text(amount, order.currency),
                "reason": row.reason,
                "by": people.get(row.requested_by_id, ""),
                "approved_by": people.get(row.approved_by_id, ""),
            }
        )
    for bill in bills:
        if not bill.discount:
            continue
        percent = bill.discount_percent
        result.append(
            {
                "at": scope.time(bill.settled_at),
                "order": bill.order.number,
                "outlet": bill.order.outlet.name,
                "kind": LineDiscount.Kind.DISCOUNT.value,
                "item": "",  # Toute l'addition.
                "quantity": 1,
                "percent": f"{percent.normalize():f}" if percent else None,
                "currency": bill.currency,
                "amount": _text(bill.discount, bill.currency),
                "reason": bill.discount_reason,
                "by": people.get(bill.discounted_by_id, ""),
                "approved_by": people.get(bill.discount_approved_by_id, ""),
            }
        )
    return sorted(result, key=lambda row: row["at"])


def _refunded(rows, scope, people) -> list[dict]:
    return [
        {
            "at": scope.time(row.created_at),
            "order": row.bill.order.number,
            "invoice": row.credit_note.original_invoice.number,
            "credit_note": row.credit_note.number,
            "currency": row.bill.currency,
            "amount": _text(row.credit_note.total, row.bill.currency),
            "given_back": row.given_back,
            "reason": row.reason,
            "by": people.get(row.created_by_id, ""),
        }
        for row in rows
    ]


def _drawer(session) -> list[dict]:
    """Fonds, attendu, compté et écart, tels que le Socle les a figés à la clôture."""
    return [
        {
            "currency": row.currency,
            "opening": _text(row.opening_float, row.currency),
            "expected": _text(row.expected, row.currency),
            "counted": _text(row.counted, row.currency),
            "difference": _text(row.difference, row.currency),
        }
        for row in session.counts.order_by("currency")
    ]


def _imputed(model, bills, scope) -> tuple[list, list]:
    """Imputations de ces additions, et celles que le périmètre a annulées."""
    rows = model.objects.select_related("bill__order__outlet")
    done = rows.filter(bill__in=[bill.pk for bill in bills]).order_by("bill__settled_at")
    reversals = scope.pick(
        rows.exclude(reversed_at=None).order_by("reversed_at"),
        session="reversal_session",
        day="reversal_date",
        order="bill__order",
    )
    return list(done), [row for row in reversals if scope.inside(row.bill.order)]


def _build(scope) -> dict:
    bills = scope.pick(
        Bill.objects.filter(status__in=SOLD)
        .select_related("order__outlet", "customer", "invoice")
        .order_by("settled_at"),
        session="session",
        day="business_date",
    )
    bills = [bill for bill in bills if scope.inside(bill.order)]
    refunds = scope.pick(
        BillRefund.objects.select_related("bill__order", "credit_note__original_invoice").order_by(
            "created_at"
        ),
        session="session",
        day="business_date",
        order="bill__order",
    )
    refunds = [row for row in refunds if scope.inside(row.bill.order)]
    cancelled = scope.pick(
        Cancellation.objects.select_related("line__order__outlet")
        .prefetch_related("line__options")
        .order_by("created_at"),
        session="session",
        day="line__order__business_date",
        order="line__order",
    )
    cancelled = [row for row in cancelled if scope.inside(row.line.order)]
    charges, reversals = _imputed(RoomCharge, bills, scope)
    for_events, events_reversed = _imputed(EventCharge, bills, scope)
    undone = [*reversals, *events_reversed]
    included = scope.pick(
        Inclusion.objects.filter(withdrawn_at=None)
        .select_related("line__order")
        .prefetch_related("line__options"),
        session="session",
        day="business_date",
        order="line__order",
    )
    included = [row for row in included if scope.inside(row.line.order)]
    reduced = scope.pick(
        LineDiscount.objects.filter(withdrawn_at=None)
        .select_related("line__order__outlet")
        .prefetch_related("line__inclusions"),
        session="session",
        day="business_date",
        order="line__order",
    )
    reduced = [row for row in reduced if scope.inside(row.line.order)]
    session = scope.session
    people = {bill.order.server_id for bill in bills} | {bill.settled_by_id for bill in bills}
    people |= {row.created_by_id for row in refunds} | {row.reversed_by_id for row in undone}
    people |= {row.requested_by_id for row in cancelled} | {row.approved_by_id for row in cancelled}
    people |= {row.requested_by_id for row in reduced} | {row.approved_by_id for row in reduced}
    people |= {bill.discounted_by_id for bill in bills}
    people |= {bill.discount_approved_by_id for bill in bills}
    if session:
        people |= {session.opened_by_id, session.validated_by_id}
    people = names(people - {None})
    opening = _opening(bills)
    currencies = {bill.currency for bill in bills}
    currencies |= {row.bill.currency for row in [*refunds, *undone]}
    payments, tips = _payments(bills, people)
    return {
        "establishment": scope.establishment.name,
        "start": scope.start.isoformat() if scope.start else None,
        "end": scope.end.isoformat() if scope.end else None,
        "outlet": scope.outlet.name if scope.outlet else "",
        "service": scope.service,
        "session": session
        and {
            "id": str(session.pk),
            "register": session.register.name,
            "cashier": people.get(session.opened_by_id, ""),
            "opened_at": scope.time(session.opened_at),
            "closed_at": scope.time(session.closed_at),
            "validated_at": scope.time(session.validated_at) if session.validated_at else None,
            "validated_by": people.get(session.validated_by_id, ""),
            "reason": session.discrepancy_reason,
        },
        "sales": [
            _sales(
                currency,
                [bill for bill in bills if bill.currency == currency],
                [row for row in refunds if row.bill.currency == currency],
                [row for row in undone if row.bill.currency == currency],
                opening,
                people,
            )
            for currency in sorted(currencies)
        ],
        "payments": payments,
        "tips": tips,
        "rooms": _rooms(charges, reversals, scope, people),
        "events": _events(for_events, events_reversed, scope, people),
        "included": _included(included),
        "discounts": _reduced(reduced, bills, scope, people),
        "unpaid": _unpaid(bills, people),
        "cancellations": _cancelled(cancelled, scope, people),
        "refunds": _refunded(refunds, scope, people),
        "cash": _drawer(session) if session else [],
    }


def of_days(establishment_id, *, start, end, outlet_id=None, service="") -> dict:
    """Rapport d'un ou de plusieurs jours, pour tout l'établissement ou un seul lieu."""
    if end - start >= datetime.timedelta(days=MAX_DAYS):
        raise Refused(f"{MAX_DAYS} jours au plus par rapport.", code="PERIODE_TROP_LONGUE")
    place = Establishment.objects.get(pk=establishment_id)
    outlet = None
    if outlet_id:
        outlet = Outlet.objects.get(pk=outlet_id, establishment_id=establishment_id)
    return _build(_Scope(place, start=start, end=end, outlet=outlet, service=service))


def _completed(content) -> dict:
    """Un rapport figé avant les imputations, ou avant les remises, n'en avait pas."""
    sales = [{"room_reversed": "0", **sale} for sale in content["sales"]]
    empty = {"rooms": [], "events": [], "included": [], "discounts": []}
    return {**empty, **content, "sales": sales}


def of_session(session) -> dict:
    """Rapport d'une caisse fermée ; validée, c'est la copie gardée ce jour-là."""
    if session.status not in CLOSED:
        # Avant le comptage, il montrerait l'attendu que le comptage à l'aveugle cache.
        raise Refused("Le rapport s'ouvre une fois la caisse fermée.", code="SESSION_NON_FERMEE")
    kept = SessionReport.objects.filter(session=session).first()
    return (
        _completed(kept.content) if kept else _build(_Scope(session.establishment, session=session))
    )


def closed_sessions(establishment_id) -> list:
    """Sessions fermées des caisses rattachées à un point de vente."""
    linked = OutletRegister.objects.filter(outlet__establishment_id=establishment_id)
    rows = CashSession.objects.filter(
        status__in=CLOSED,
        establishment_id=establishment_id,
        register_id__in=linked.values("register_id"),
    )
    return list(rows.select_related("register").order_by("-closed_at")[:LISTED])


def _concerned(session) -> bool:
    return (
        Bill.objects.filter(session=session).exists()
        or Cancellation.objects.filter(session=session).exists()
        or BillRefund.objects.filter(session=session).exists()
        or Order.objects.filter(session=session).exists()
    )


def freeze(session) -> None:
    """À la validation de la caisse par le Socle : le rapport ne bouge plus (8.4)."""
    session = CashSession.objects.get(pk=session.pk)
    if _concerned(session):
        SessionReport.objects.create(
            session=session, content=_build(_Scope(session.establishment, session=session))
        )


# Documents.


def title(content) -> str:
    session = content["session"]
    if session:
        return f"{session['register']} · {session['cashier']}"
    parts = [content["outlet"] or "Tous les points de vente", content["service"]]
    return " · ".join(part for part in parts if part)


def _stem(content) -> str:
    if content["session"]:
        return f"fin-de-service-{content['session']['closed_at'][:10]}"
    return f"ventes-{content['start']}-{content['end']}"


def document(establishment_id, content) -> tuple[bytes, str]:
    from .. import pdf

    place = Establishment.objects.get(pk=establishment_id)
    letterhead = documents.letterhead(place, documents.CASH_REPORT, fallback=("color",))
    return pdf.render_report(content, title(content), letterhead), f"{_stem(content)}.pdf"


def workbook(establishment_id, content) -> dict:
    """Les mêmes chiffres, une feuille par bloc ; l'export laisse une trace."""

    def number(value):
        return Decimal(value) if value not in (None, "") else None

    def rows(key, *fields):
        return [
            [number(row[f]) if f in FIGURES else row[f] for f in fields] for row in content[key]
        ]

    def sales(key, *fields):
        return [
            [block["currency"], *(number(row[f]) if f in FIGURES else row[f] for f in fields)]
            for block in content["sales"]
            for row in block[key]
        ]

    code, amount = ("Devise", TEXT), ("Montant", MONEY)
    summary = [
        [
            block["currency"],
            block["bills"],
            block["orders"],
            block["covers"],
            *(
                number(block[key])
                for key in ("average", "total_ht", "total", "refunded", "room_reversed", "net")
            ),
        ]
        for block in content["sales"]
    ]
    sheets = [
        Sheet(
            "Ventes",
            [
                code,
                ("Additions", NUMBER),
                ("Commandes", NUMBER),
                ("Couverts", NUMBER),
                ("Addition moyenne", MONEY),
                ("Total hors taxe", MONEY),
                ("Total", MONEY),
                ("Remboursé", MONEY),
                ("Imputations annulées", MONEY),
                ("Net", MONEY),
            ],
            summary,
        ),
        Sheet("Taxes", [code, ("Taxe", TEXT), amount], sales("taxes", "name", "amount")),
        Sheet(
            "Familles",
            [code, ("Famille", TEXT), ("Quantité", NUMBER), ("Hors taxe", MONEY), ("Total", MONEY)],
            sales("families", "name", "quantity", "total_ht", "total"),
        ),
        Sheet(
            "Articles",
            [
                code,
                ("Famille", TEXT),
                ("Article", TEXT),
                ("Quantité", NUMBER),
                ("Hors taxe", MONEY),
                ("Total", MONEY),
            ],
            sales("items", "family", "name", "quantity", "total_ht", "total"),
        ),
        Sheet(
            "Serveurs",
            [
                code,
                ("Serveur", TEXT),
                ("Commandes", NUMBER),
                ("Couverts", NUMBER),
                ("Ventes", MONEY),
                ("Addition moyenne", MONEY),
            ],
            sales("servers", "name", "orders", "covers", "total", "average"),
        ),
        Sheet(
            "Paiements",
            [
                ("Moyen de paiement", TEXT),
                code,
                ("Nombre", NUMBER),
                amount,
                ("Pourboires en plus", MONEY),
            ],
            rows("payments", "method", "currency", "count", "amount", "tips"),
        ),
        Sheet(
            "Pourboires",
            [("Serveur", TEXT), code, amount],
            rows("tips", "server", "currency", "amount"),
        ),
        Sheet(
            "Chambres",
            [
                ("Date", TEXT),
                ("Commande", NUMBER),
                ("Point de vente", TEXT),
                ("Chambre", TEXT),
                ("Client", TEXT),
                code,
                amount,
                ("Motif d'annulation", TEXT),
                ("Par", TEXT),
            ],
            [
                [
                    row["at"][:16].replace("T", " "),
                    *(row[key] for key in ("order", "outlet", "room", "guest", "currency")),
                    number(row["amount"]),
                    row["reason"],
                    row["by"],
                ]
                for row in content["rooms"]
            ],
        ),
        Sheet(
            "Événements",
            [
                ("Date", TEXT),
                ("Commande", NUMBER),
                ("Point de vente", TEXT),
                ("Événement", TEXT),
                ("Nom", TEXT),
                code,
                amount,
                ("Motif d'annulation", TEXT),
                ("Par", TEXT),
            ],
            [
                [
                    row["at"][:16].replace("T", " "),
                    *(row[key] for key in ("order", "outlet", "event", "title", "currency")),
                    number(row["amount"]),
                    row["reason"],
                    row["by"],
                ]
                for row in content["events"]
            ],
        ),
        Sheet(
            "Compris",
            [
                ("Repas ou événement", TEXT),
                ("Article", TEXT),
                ("Quantité", NUMBER),
                code,
                ("Au prix de la carte", MONEY),
            ],
            rows("included", "meal", "item", "quantity", "currency", "value"),
        ),
        Sheet(
            "Remises et offerts",
            [
                ("Date", TEXT),
                ("Commande", NUMBER),
                ("Point de vente", TEXT),
                ("Nature", TEXT),
                ("Article", TEXT),
                ("Quantité", NUMBER),
                ("Pourcentage", NUMBER),
                code,
                amount,
                ("Motif", TEXT),
                ("Par", TEXT),
                ("Accord", TEXT),
            ],
            [
                [
                    row["at"][:16].replace("T", " "),
                    row["order"],
                    row["outlet"],
                    row["kind"],
                    row["item"] or "Toute l'addition",
                    row["quantity"],
                    number(row["percent"]),
                    row["currency"],
                    number(row["amount"]),
                    row["reason"],
                    row["by"],
                    row["approved_by"],
                ]
                for row in content["discounts"]
            ],
        ),
        Sheet(
            "Non payé",
            [
                ("Commande", NUMBER),
                ("Facture", TEXT),
                ("Client", TEXT),
                code,
                ("Reste dû", MONEY),
                ("Motif", TEXT),
                ("Par", TEXT),
            ],
            rows("unpaid", "order", "invoice", "customer", "currency", "amount", "reason", "by"),
        ),
        Sheet(
            "Annulations",
            [
                ("Date", TEXT),
                ("Commande", NUMBER),
                ("Point de vente", TEXT),
                ("Article", TEXT),
                ("Quantité", NUMBER),
                code,
                amount,
                ("Déjà préparé", TEXT),
                ("Motif", TEXT),
                ("Par", TEXT),
                ("Accord", TEXT),
            ],
            [
                [
                    row["at"][:16].replace("T", " "),
                    row["order"],
                    row["outlet"],
                    row["item"],
                    row["quantity"],
                    row["currency"],
                    number(row["amount"]),
                    "oui" if row["prepared"] else "non",
                    row["reason"],
                    row["by"],
                    row["approved_by"],
                ]
                for row in content["cancellations"]
            ],
        ),
        Sheet(
            "Remboursements",
            [
                ("Date", TEXT),
                ("Commande", NUMBER),
                ("Facture", TEXT),
                ("Avoir", TEXT),
                code,
                amount,
                ("Argent rendu", TEXT),
                ("Motif", TEXT),
                ("Par", TEXT),
            ],
            [
                [
                    row["at"][:16].replace("T", " "),
                    row["order"],
                    row["invoice"],
                    row["credit_note"],
                    row["currency"],
                    number(row["amount"]),
                    "oui" if row["given_back"] else "non",
                    row["reason"],
                    row["by"],
                ]
                for row in content["refunds"]
            ],
        ),
    ]
    audit.record(
        "pos_report.export",
        Establishment.objects.get(pk=establishment_id),
        after={
            "from": content["start"],
            "to": content["end"],
            "outlet": content["outlet"],
            "session": content["session"] and content["session"]["id"],
        },
    )
    return {"name": f"{_stem(content)}.xlsx", "content": spreadsheet.build(sheets)}


# Champs chiffrés des blocs, gardés en texte dans le rapport.
FIGURES = {"amount", "tips", "total", "total_ht", "quantity", "average", "value"}

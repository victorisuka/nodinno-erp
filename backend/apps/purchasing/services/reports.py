"""Rapports d'achat et historique des prix (EF-PUR-08, spécifications 10.2 à 10.4).

Tout se lit dans des pièces figées : une réception validée garde son taux de change, son prix net
et sa valeur. Une comparaison utilise donc le taux du jour de l'achat, jamais celui d'aujourd'hui.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from django.db.models import Prefetch
from django.utils import timezone

from apps.core.models import Approval, Establishment, Organisation
from apps.core.services import approvals, audit, sequences, spreadsheet
from apps.core.services.spreadsheet import DATE, MOMENT, MONEY, NUMBER, PERCENT, TEXT, Sheet
from apps.inventory.models import StockItem, Unit
from apps.inventory.services import movements, units

from ..models import (
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from . import credit_facts, invoice_facts, order_facts, orders, progress, receipts

Receipt, Order = PurchaseReceipt.Status, PurchaseOrder.Status
Return = PurchaseReturn.Status
ZERO, CENT, FINE = Decimal(0), Decimal("0.01"), Decimal("0.000001")
TENTH, HUNDRED = Decimal("0.1"), Decimal(100)
REFUSED, MISSING, EXCESS = "refuse", "manquant", "surplus"


def _cent(value) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def _percent(part, whole) -> Decimal | None:
    return (part / whole * HUNDRED).quantize(TENTH, ROUND_HALF_UP) if whole else None


def _moments(start, end) -> tuple:
    """Bornes larges d'instants pour des journées d'exploitation ; à filtrer ensuite."""
    first, last = start - timedelta(days=2), end + timedelta(days=3)
    return tuple(timezone.make_aware(datetime.combine(day, time())) for day in (first, last))


def _lines():
    return PurchaseReceiptLine.objects.select_related(
        "stock_item", "receipt__order__supplier"
    ).order_by("receipt__received_on", "receipt__validated_at", "position")


# Achats.


def _purchases(place, start, end) -> list[tuple]:
    """[(ligne de réception, quantité, valeur)] : une entrée compte à sa livraison, un retour au
    jour où il part, une contrepassation au jour où elle est faite. Un mois passé garde ainsi ses
    chiffres (RG-SUI-04)."""
    rows = _lines().filter(receipt__establishment=place)
    entered = rows.filter(
        receipt__status__in=(Receipt.VALIDATED, Receipt.REVERSED),
        receipt__received_on__gte=start,
        receipt__received_on__lte=end,
    )
    undone = rows.filter(
        receipt__status=Receipt.REVERSED, receipt__reversed_at__range=_moments(start, end)
    )
    found = [_worth(line, line, 1) for line in spreadsheet.limited(entered)] + [
        _worth(line, line, -1)
        for line in spreadsheet.limited(undone)
        if start <= sequences.operating_date(place, line.receipt.reversed_at) <= end
    ]
    rows = PurchaseReturnLine.objects.filter(
        purchase_return__establishment=place,
        purchase_return__status__in=(Return.VALIDATED, Return.REVERSED),
    ).select_related(
        "purchase_return", "receipt_line__stock_item", "receipt_line__receipt__order__supplier"
    )
    gone = rows.filter(
        purchase_return__returned_on__gte=start, purchase_return__returned_on__lte=end
    )
    back = rows.filter(
        purchase_return__status=Return.REVERSED,
        purchase_return__reversed_at__range=_moments(start, end),
    )
    found += [_worth(line.receipt_line, line, -1) for line in spreadsheet.limited(gone)]
    return found + [
        _worth(line.receipt_line, line, 1)
        for line in spreadsheet.limited(back)
        if start <= sequences.operating_date(place, line.purchase_return.reversed_at) <= end
    ]


def _worth(source, line, sign) -> tuple:
    quantity = line.accepted if line is source else line.quantity
    return source, sign * quantity * line.factor, sign * (line.value or ZERO)


def _departments(lines) -> dict:
    """{(version, clé de ligne): service} des lignes libres : la réception ne le recopie pas."""
    versions = {line.receipt.order_version_id for line in lines if line.stock_item_id is None}
    rows = PurchaseOrderLine.objects.filter(version__in=versions, department__isnull=False)
    return {
        (row.version_id, row.line_key): row.department.name
        for row in rows.select_related("department")
    }


def _spent(place, start, end) -> dict:
    rows = _purchases(place, start, end)
    services = _departments([line for line, *_ in rows])
    groups = {name: defaultdict(Decimal) for name in ("suppliers", "families", "departments")}
    items, total = {}, ZERO
    for line, quantity, value in rows:
        item = line.stock_item
        total += value
        supplier = line.receipt.order.supplier
        groups["suppliers"][(supplier.pk, supplier.name)] += value
        if item is None:
            name = services.get((line.receipt.order_version_id, line.line_key), "")
            groups["departments"][(None, name)] += value
            continue
        groups["families"][(None, item.family)] += value
        row = items.setdefault(
            item.pk,
            {
                "item_id": item.pk,
                "code": item.code,
                "name": item.name,
                "family": item.family,
                "unit": item.unit,
                "quantity": ZERO,
                "value": ZERO,
            },
        )
        row["quantity"] += quantity
        row["value"] += value
    shown = {
        name: [
            {"id": pk, "name": label, "value": _cent(value), "share": _percent(value, total)}
            for (pk, label), value in sorted(found.items(), key=lambda pair: -pair[1])
            if value
        ]
        for name, found in groups.items()
    }
    articles = [
        {**row, "quantity": row["quantity"].quantize(FINE), "value": _cent(row["value"])}
        for row in sorted(items.values(), key=lambda row: -row["value"])
        if row["quantity"] or row["value"]
    ]
    return {"total": _cent(total), **shown, "items": articles}


# Commandes ouvertes : l'état d'aujourd'hui, quelle que soit la période.


def _open(place) -> list[dict]:
    found = list(
        receipts.by_due_date(receipts.expected(place.pk))
        .select_related("supplier")
        .prefetch_related(_current())
    )
    got, rows = progress.accepted([order.pk for order in found]), []
    for order in found:
        version = order.content[0]
        for line in version.lines.all():
            left = progress.ordered(line) - got.get((order.pk, line.line_key), ZERO)
            if left <= 0:
                continue
            value = left * order_facts._net(line)
            rows.append(
                {
                    "order_id": order.pk,
                    "number": order.number,
                    "supplier": order.supplier.name,
                    "due": order.due,
                    "label": line.label,
                    "unit": _unit(line),
                    "quantity": (left / line.factor).quantize(FINE),
                    # Hors taxe, au taux copié à la soumission.
                    "value": _cent(value * version.exchange_rate),
                }
            )
    return rows


def _current() -> Prefetch:
    """La version en vigueur, avec ses lignes, dans `order.content`."""
    rows = PurchaseOrderVersion.objects.filter(status=orders.Content.CURRENT)
    return Prefetch("versions", rows.prefetch_related("lines__stock_item"), to_attr="content")


def _unit(line) -> str:
    """Unité telle qu'elle a été écrite, sinon celle du stock."""
    return line.unit or (line.stock_item.unit if line.stock_item_id else "")


# Écarts de réception.


def _gaps(place, start, end) -> list[dict]:
    """Refusé à la livraison ; en trop ; jamais livré quand la commande s'est soldée sans.

    Une réception contrepassée était une erreur de saisie : elle n'est pas un écart. Manquants et
    surplus se comptent à la dernière livraison de la commande.
    """
    inside = {
        "receipt__establishment": place,
        "receipt__status": Receipt.VALIDATED,
        "receipt__received_on__gte": start,
        "receipt__received_on__lte": end,
    }
    lines = spreadsheet.limited(_lines().filter(**inside, refused__gt=0))
    found = [
        {
            "receipt_id": line.receipt_id,
            "order_id": line.receipt.order_id,
            "day": line.receipt.received_on,
            "number": line.receipt.number,
            "supplier": line.receipt.order.supplier.name,
            "label": line.label,
            "kind": REFUSED,
            "reason": line.refusal_reason,
            "note": "",
            "unit": line.stock_item.unit if line.by_stock_unit and line.stock_item else _unit(line),
            "quantity": line.refused,
            "value": _cent(
                line.refused * line.factor * line.net_price * line.receipt.exchange_rate
            ),
        }
        for line in lines
    ]
    valid = PurchaseReceipt.objects.filter(status=Receipt.VALIDATED, establishment=place)
    candidates = valid.filter(received_on__gte=start, received_on__lte=end).values("order_id")
    last, noted = {}, {}
    for receipt in (
        valid.filter(order__in=candidates)
        .select_related("order__supplier")
        .order_by("received_on", "validated_at")
    ):
        last[receipt.order_id] = receipt
        noted[receipt.order_id] = receipt.excess_reason or noted.get(receipt.order_id, "")
    last = {pk: row for pk, row in last.items() if start <= row.received_on <= end}
    got = progress.accepted(list(last))
    versions = PurchaseOrderVersion.objects.filter(
        order__in=last, order__direct=False, status=orders.Content.CURRENT
    ).prefetch_related("lines__stock_item")
    for version in versions:
        receipt = last[version.order_id]
        for line in version.lines.all():
            gap = got.get((version.order_id, line.line_key), ZERO) - progress.ordered(line)
            if not gap or (gap < 0 and receipt.order.status != Order.CLOSED):
                continue
            found.append(
                {
                    "receipt_id": receipt.pk,
                    "order_id": version.order_id,
                    "day": receipt.received_on,
                    "number": receipt.number,
                    "supplier": receipt.order.supplier.name,
                    "label": line.label,
                    "kind": EXCESS if gap > 0 else MISSING,
                    "reason": "",
                    "note": noted[version.order_id] if gap > 0 else receipt.order.closing_reason,
                    "unit": _unit(line),
                    "quantity": abs(gap / line.factor).quantize(FINE),
                    "value": _cent(abs(gap) * order_facts._net(line) * receipt.exchange_rate),
                }
            )
    return sorted(found, key=lambda row: row["day"], reverse=True)


# Prix.


def _priced(place):
    """Prix réellement reçus ; une réception contrepassée en est retirée (RG-SUI-02)."""
    return _lines().filter(
        receipt__establishment=place,
        receipt__status=Receipt.VALIDATED,
        stock_item__isnull=False,
        accepted__gt=0,
        net_price__isnull=False,
    )


def _in_main(line) -> Decimal:
    """Prix net d'une unité de stock, au taux du jour de l'achat (RG-SUI-03)."""
    return line.net_price * line.receipt.exchange_rate


def _changes(place, start, end) -> list[dict]:
    """Du dernier prix d'avant la période, à défaut du premier de la période, au dernier."""
    groups = defaultdict(list)
    for line in spreadsheet.limited(
        _priced(place).filter(receipt__received_on__gte=start, receipt__received_on__lte=end)
    ):
        groups[line.stock_item_id].append(line)
    before = (
        _priced(place)
        .filter(stock_item__in=groups, receipt__received_on__lt=start)
        .order_by("stock_item_id", "-receipt__received_on", "-receipt__validated_at", "-position")
        .distinct("stock_item_id")
    )
    old = {line.stock_item_id: line for line in before}
    found = []
    for pk, lines in groups.items():
        first, last = old.get(pk, lines[0]), lines[-1]
        if first is last:
            continue  # Un seul achat : rien à comparer.
        prices = [_in_main(line) for line in lines]
        change = _percent(prices[-1] - _in_main(first), _in_main(first))
        item = last.stock_item
        found.append(
            {
                "item_id": pk,
                "code": item.code,
                "name": item.name,
                "unit": item.unit,
                "from_price": _in_main(first).quantize(FINE),
                "to_price": prices[-1].quantize(FINE),
                "lowest": min(prices).quantize(FINE),
                "highest": max(prices).quantize(FINE),
                "change": change,
                "purchases": len(lines),
            }
        )
    return sorted(found, key=lambda row: -abs(row["change"] or ZERO))


def price_history(establishment_id, item_id=None) -> dict:
    """Chaque prix reçu d'un article, en unité de stock : un carton varie d'un vendeur à l'autre."""
    place = Establishment.objects.get(pk=establishment_id)
    bought = _priced(place).order_by().values("stock_item_id")
    items = StockItem.objects.filter(establishment=place, pk__in=bought).order_by("name", "pk")
    rows = []
    if item_id:
        rows = [
            {
                "id": line.pk,
                "receipt_id": line.receipt_id,
                "day": line.receipt.received_on,
                "number": line.receipt.number,
                "supplier_id": line.receipt.order.supplier_id,
                "supplier": line.receipt.order.supplier.name,
                "quantity": (line.accepted * line.factor).quantize(FINE),
                "price": line.net_price,
                "currency": line.receipt.order.currency,
                "main_price": _in_main(line).quantize(FINE),
            }
            for line in spreadsheet.limited(_priced(place).filter(stock_item_id=item_id))
        ]
    return {
        "currency": place.main_currency,
        "items": list(items),
        "prices": rows,
        "suppliers": _compared(rows),
    }


def _compared(rows) -> list[dict]:
    """Un vendeur par ligne, le dernier prix le plus bas d'abord."""
    groups = defaultdict(list)
    for row in rows:
        groups[(row["supplier_id"], row["supplier"])].append(row)
    found = [
        {
            "supplier_id": pk,
            "supplier": name,
            "purchases": len(lines),
            "last_day": lines[-1]["day"],
            "last_price": lines[-1]["main_price"],
            # Pondéré par les quantités.
            "average_price": (
                sum(row["main_price"] * row["quantity"] for row in lines)
                / sum(row["quantity"] for row in lines)
            ).quantize(FINE),
        }
        for (pk, name), lines in groups.items()
    ]
    return sorted(found, key=lambda row: row["last_price"])


# Fournisseurs.


def _performance(place, start, end, credits) -> list[dict]:
    """Ponctualité et conformité (10.3) ; vides quand il n'y a rien à mesurer. Les avoirs sont
    ceux qu'on attend aujourd'hui."""
    found = {}

    def of(supplier):
        empty = {"due": 0, "on_time": 0, "delivered": ZERO, "accepted": ZERO, "deliveries": set()}
        return found.setdefault(supplier.pk, {"id": supplier.pk, "name": supplier.name, **empty})

    for order, first in _promises(place, start, end):
        row = of(order.supplier)
        row["due"] += 1
        row["on_time"] += _whole_by(order, first)
    # Pondérée par la valeur livrée : un article tout refusé pèse son prix, pas zéro.
    inside = _lines().filter(
        receipt__establishment=place,
        receipt__status=Receipt.VALIDATED,
        receipt__received_on__gte=start,
        receipt__received_on__lte=end,
    )
    for line in spreadsheet.limited(inside):
        row = of(line.receipt.order.supplier)
        price = _in_main(line) * line.factor
        row["delivered"] += line.delivered * price
        row["accepted"] += line.accepted * price
        row["deliveries"].add(line.receipt_id)
    waiting = defaultdict(list)
    for row in credits:
        waiting[(row["supplier_id"], row["supplier"])].append(row["days"])
    for pk, name in waiting:
        found.setdefault(
            pk,
            {
                "id": pk,
                "name": name,
                "due": 0,
                "on_time": 0,
                "delivered": ZERO,
                "accepted": ZERO,
                "deliveries": set(),
            },
        )
    return sorted(
        (
            {
                "id": row["id"],
                "name": row["name"],
                "credits": len(waiting.get((row["id"], row["name"]), [])),
                "credit_days": max(waiting.get((row["id"], row["name"]), []), default=None),
                "deliveries": len(row["deliveries"]),
                "due": row["due"],
                "on_time": row["on_time"],
                "punctuality": _percent(Decimal(row["on_time"]), row["due"]),
                "conformity": _percent(row["accepted"], row["delivered"]),
            }
            for row in found.values()
        ),
        key=lambda row: row["name"].lower(),
    )


def _promises(place, start, end) -> list[tuple]:
    """[(commande, première date)] dont la date est passée. Un report ne la remplace pas
    (RG-SUI-01) ; sans réponse du fournisseur, c'est la date prévue à la première commande."""
    last = min(end, movements.day_of(place.pk) - timedelta(days=1))
    rows = (
        orders.of_place(place.pk)
        .filter(status__in=(*PurchaseOrder.LIVE, Order.CLOSED), direct=False)
        .select_related("supplier")
        .prefetch_related(
            "versions",
            _current(),
            Prefetch(
                "receipts",
                PurchaseReceipt.objects.filter(status=Receipt.VALIDATED).prefetch_related("lines"),
                to_attr="arrived",
            ),
        )
    )
    # Une date promise ou prévue précède rarement la commande : on écarte ce qui est après.
    rows = rows.filter(created_at__lt=_moments(start, last)[1]) if last >= start else rows.none()
    found = []
    for order in spreadsheet.limited(rows):
        approved = sorted(
            (v for v in order.versions.all() if v.approved_at), key=lambda v: v.number
        )
        first = order.first_promised_on or (approved[0].expected_on if approved else None)
        if first and start <= first <= last:
            found.append((order, first))
    return found


def _whole_by(order, day) -> bool:
    got = defaultdict(Decimal)
    for receipt in order.arrived:
        if receipt.received_on <= day:
            for line in receipt.lines.all():
                got[line.line_key] += line.accepted * line.factor
    lines = order.content[0].lines.all()
    return all(got[line.line_key].quantize(FINE) >= progress.ordered(line) for line in lines)


# Approbations.


def _approvals(place, start, end) -> dict:
    asked = (
        Approval.objects.filter(
            kind=orders.KIND, establishment=place, created_at__range=_moments(start, end)
        )
        .prefetch_related("decisions")
        .order_by("-created_at")
    )
    rows = [
        row
        for row in spreadsheet.limited(asked)
        if start <= sequences.operating_date(place, row.created_at) <= end
    ]
    people = approvals.names(
        {row.requested_by_id for row in rows}
        | {
            pk
            for row in rows
            for made in row.decisions.all()
            for pk in (made.user_id, made.on_behalf_of_id)
            if pk
        }
    )
    close, found = _split(rows), []
    for row in rows:
        answers = list(row.decisions.all())
        found.append(
            {
                "order_id": row.object_id,
                "number": row.reference,
                "title": row.title,
                "amount": _cent(row.amount),
                "currency": row.currency,
                "asked_by": people.get(row.requested_by_id, ""),
                "asked_at": row.created_at,
                "closed_at": row.closed_at,
                "status": row.status,
                "hours": _hours(row.closed_at - row.created_at) if row.closed_at else None,
                "answered_by": [people.get(made.user_id, "") for made in answers],
                "delegated": any(made.on_behalf_of_id for made in answers),
                "comment": next((made.comment for made in reversed(answers) if made.comment), ""),
                "split": (row.object_id, row.object_version) in close,
            }
        )
    status = Approval.Status
    # Une demande annulée par son auteur n'a pas été décidée : elle ne compte pas dans le délai.
    decided = [
        row["hours"]
        for row in found
        if row["status"] in (status.APPROVED, status.REFUSED, status.RETURNED)
    ]
    return {
        "asked": len(found),
        **{
            name: sum(1 for row in found if row["status"] == value)
            for name, value in (
                ("approved", status.APPROVED),
                ("refused", status.REFUSED),
                ("returned", status.RETURNED),
                ("pending", status.PENDING),
            )
        },
        "delegated": sum(1 for row in found if row["delegated"]),
        "split": sum(1 for row in found if row["split"]),
        "average_hours": (sum(decided, ZERO) / len(decided)).quantize(TENTH) if decided else None,
        "rows": found,
    }


def _hours(gap) -> Decimal:
    return (Decimal(gap.total_seconds()) / 3600).quantize(TENTH, ROUND_HALF_UP)


def _split(rows) -> set:
    """Demandes signalées comme fractionnées, avec les réglages actuels (RG-APP-05)."""
    versions = PurchaseOrderVersion.objects.filter(
        order__in={row.object_id for row in rows}, submitted_at__isnull=False
    ).select_related("order__establishment")
    asked = {(row.object_id, row.object_version) for row in rows}
    return {
        (version.order_id, version.number)
        for version in versions
        if (version.order_id, version.number) in asked and order_facts.split(version.order, version)
    }


# Ensemble.


def of_period(establishment_id, *, start, end) -> dict:
    place = Establishment.objects.get(pk=establishment_id)
    credits = credit_facts.expected(place)
    return {
        "establishment": place.name,
        "currency": place.main_currency,
        "start": start,
        "end": end,
        "day": movements.day_of(establishment_id),
        "purchases": _spent(place, start, end),
        "open": _open(place),
        "gaps": _gaps(place, start, end),
        "not_invoiced": invoice_facts.not_invoiced(place, min(end, movements.day_of(place.pk))),
        "variances": invoice_facts.variances(place, start, end),
        "schedule": invoice_facts.schedule(place),
        "credits": credits,
        "prices": _changes(place, start, end),
        "suppliers": _performance(place, start, end, credits),
        "approvals": _approvals(place, start, end),
    }


KINDS = {REFUSED: "Refusé", MISSING: "Manquant", EXCESS: "En trop"}
REASONS = {
    "casse": "Cassé",
    "perime": "Périmé",
    "temperature": "Température",
    "qualite": "Qualité",
    "erreur_article": "Mauvais article",
    "surplus": "Surplus",
}
GAPS = {
    "quantite": "Quantité",
    "prix": "Prix",
    "taxe": "Taxe",
    "frais": "Frais",
    "sans_commande": "Sans commande",
}
OUTCOMES = {
    "accepte": "Accepté",
    "tolere": "Dans la tolérance",
    "avoir": "Avoir attendu",
    "en_litige": "En litige",
}
ANSWERS = {
    "en_attente": "En attente",
    "approuvee": "Approuvée",
    "refusee": "Refusée",
    "renvoyee": "Renvoyée",
    "annulee": "Annulée",
}


def _local(moment, place):
    zone = place.timezone or Organisation.objects.get(pk=place.organisation_id).timezone
    return moment.astimezone(ZoneInfo(zone)).replace(tzinfo=None)


def _yes(value) -> str:
    return "oui" if value else ""


def _share(value) -> Decimal | None:
    """Un pourcentage, comme le tableur l'attend."""
    return None if value is None else value / HUNDRED


def workbook(establishment_id, content) -> dict:
    """Les mêmes chiffres, une feuille par rapport ; l'export laisse une trace."""
    money, spent, asked = content["currency"], content["purchases"], content["approvals"]
    amount = f"Montant ({money})"

    def grouped(title, head, rows, empty):
        return Sheet(
            title,
            [(head, TEXT), (amount, MONEY), ("Part", PERCENT)],
            [[row["name"] or empty, row["value"], _share(row["share"])] for row in rows],
        )

    def table(title, columns, rows):
        return Sheet(
            title,
            [(head, kind) for head, kind, _ in columns],
            [[read(row) for _, _, read in columns] for row in rows],
        )

    def field(name):
        return lambda row: row[name]

    place = Establishment.objects.get(pk=establishment_id)

    def unit(row):
        # L'unité écrite sur la commande est un texte libre.
        return units.label(row["unit"]) if row["unit"] in Unit.values else row["unit"]

    sheets = [
        grouped("Achats par fournisseur", "Fournisseur", spent["suppliers"], ""),
        grouped("Achats par famille", "Famille", spent["families"], "Sans famille"),
        grouped("Achats par service", "Service", spent["departments"], "Sans service"),
        table(
            "Achats par article",
            [
                ("Code", TEXT, field("code")),
                ("Article", TEXT, field("name")),
                ("Famille", TEXT, field("family")),
                ("Quantité", NUMBER, field("quantity")),
                ("Unité", TEXT, unit),
                (amount, MONEY, field("value")),
            ],
            spent["items"],
        ),
        table(
            "Commandes ouvertes",
            [
                ("Commande", TEXT, field("number")),
                ("Fournisseur", TEXT, field("supplier")),
                ("Attendue le", DATE, field("due")),
                ("Article", TEXT, field("label")),
                ("Reste", NUMBER, field("quantity")),
                ("Unité", TEXT, unit),
                (f"Valeur hors taxe ({money})", MONEY, field("value")),
            ],
            content["open"],
        ),
        table(
            "Écarts de réception",
            [
                ("Date", DATE, field("day")),
                ("Réception", TEXT, field("number")),
                ("Fournisseur", TEXT, field("supplier")),
                ("Article", TEXT, field("label")),
                ("Écart", TEXT, lambda row: KINDS[row["kind"]]),
                ("Motif", TEXT, lambda row: REASONS.get(row["reason"], row["note"])),
                ("Quantité", NUMBER, field("quantity")),
                ("Unité", TEXT, unit),
                (f"Valeur hors taxe ({money})", MONEY, field("value")),
            ],
            content["gaps"],
        ),
        table(
            "Reçu non facturé",
            [
                ("Date", DATE, field("day")),
                ("Réception", TEXT, field("number")),
                ("Fournisseur", TEXT, field("supplier")),
                ("Article", TEXT, field("label")),
                ("Quantité", NUMBER, field("quantity")),
                ("Unité", TEXT, unit),
                (f"Valeur hors taxe ({money})", MONEY, field("value")),
                ("Facture en contrôle", TEXT, lambda row: _yes(row["checking"])),
            ],
            content["not_invoiced"],
        ),
        table(
            "Écarts de facture",
            [
                ("Date", DATE, field("day")),
                ("Facture", TEXT, field("number")),
                ("Fournisseur", TEXT, field("supplier")),
                ("Ligne", TEXT, field("label")),
                ("Écart", TEXT, lambda row: GAPS[row["kind"]]),
                ("Montant", MONEY, field("amount")),
                ("Devise", TEXT, field("currency")),
                ("Suite", TEXT, lambda row: OUTCOMES[row["outcome"]]),
                ("Accepté par", TEXT, field("accepted_by")),
                ("Motif", TEXT, field("reason")),
            ],
            content["variances"],
        ),
        table(
            "Échéancier",
            [
                ("Échéance", DATE, field("due_on")),
                ("Fournisseur", TEXT, field("supplier")),
                ("Facture", TEXT, field("number")),
                ("Date de facture", DATE, field("invoiced_on")),
                ("À payer", MONEY, field("amount")),
                ("Devise", TEXT, field("currency")),
                ("Jours de retard", NUMBER, field("days")),
            ],
            content["schedule"]["rows"],
        ),
        table(
            "Avoirs attendus",
            [
                ("Depuis le", DATE, field("since")),
                ("Fournisseur", TEXT, field("supplier")),
                ("Facture", TEXT, field("invoice_number")),
                ("Origine", TEXT, lambda row: row["return_number"] or "Écart de facture"),
                ("Attendu", MONEY, field("amount")),
                ("Reçu", MONEY, field("received")),
                ("Reste", MONEY, field("left")),
                ("Devise", TEXT, field("currency")),
                ("Jours", NUMBER, field("days")),
            ],
            content["credits"],
        ),
        table(
            "Évolution des prix",
            [
                ("Code", TEXT, field("code")),
                ("Article", TEXT, field("name")),
                ("Unité", TEXT, unit),
                (f"Avant ({money})", NUMBER, field("from_price")),
                (f"Dernier ({money})", NUMBER, field("to_price")),
                ("Évolution", PERCENT, lambda row: _share(row["change"])),
                ("Plus bas", NUMBER, field("lowest")),
                ("Plus haut", NUMBER, field("highest")),
                ("Achats", NUMBER, field("purchases")),
            ],
            content["prices"],
        ),
        table(
            "Fournisseurs",
            [
                ("Fournisseur", TEXT, field("name")),
                ("Livraisons", NUMBER, field("deliveries")),
                ("Commandes échues", NUMBER, field("due")),
                ("Complètes à temps", NUMBER, field("on_time")),
                ("Ponctualité", PERCENT, lambda row: _share(row["punctuality"])),
                ("Conformité", PERCENT, lambda row: _share(row["conformity"])),
                ("Avoirs attendus", NUMBER, field("credits")),
                ("Plus ancien (jours)", NUMBER, field("credit_days")),
            ],
            content["suppliers"],
        ),
        table(
            "Approbations",
            [
                ("Commande", TEXT, field("number")),
                ("Objet", TEXT, field("title")),
                ("Montant", MONEY, field("amount")),
                ("Devise", TEXT, field("currency")),
                ("Demandée par", TEXT, field("asked_by")),
                ("Demandée le", MOMENT, lambda row: _local(row["asked_at"], place)),
                ("Réponse", TEXT, lambda row: ANSWERS[row["status"]]),
                ("Délai (heures)", NUMBER, field("hours")),
                ("Répondue par", TEXT, lambda row: ", ".join(row["answered_by"])),
                ("Par délégation", TEXT, lambda row: _yes(row["delegated"])),
                ("Fractionnement signalé", TEXT, lambda row: _yes(row["split"])),
                ("Commentaire", TEXT, field("comment")),
            ],
            asked["rows"],
        ),
    ]
    period = {"from": str(content["start"]), "to": str(content["end"])}
    audit.record("purchase_report.export", place, after=period)
    return {
        "name": f"achats-{content['start']}-{content['end']}.xlsx",
        "content": spreadsheet.build(sheets),
    }

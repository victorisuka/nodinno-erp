"""Résultat de l'hôtel : les mêmes lignes que la comptabilité, lues par service (11.2 et 11.3).

Un montant est positif s'il augmente le résultat : une charge porte le signe moins. Le modèle est
une adaptation de Nodinno, sans valeur officielle.
"""

from decimal import Decimal

from django.db.models import F, Q, Sum

from apps.core.services import modules
from apps.pms.services import closing

from ..models import Department, Entry, EntryLine, FiscalYear, Journal, RuleLine, RuleVersion
from . import analytics, budgets, ledgers, periods, reports, statements
from .reports import BOOKED, RESULT, ZERO

Section = Department.Section
INCOME, PURCHASES, STAFF, OTHER = "produits", "achats", "personnel", "autres"
NATURES = (INCOME, PURCHASES, STAFF, OTHER)
# Sous le résultat brut d'exploitation, quel que soit le service de la ligne : ces comptes ne
# dépendent pas de l'exploitation de l'hôtel (classement à valider par le comptable).
BELOW = {
    "dotations": ("68", "69", "79"),
    "financier": ("67", "77"),
    "hors_activites": ("81", "82", "83", "84", "85", "86", "88"),
    "impots": ("87", "89"),
}


def below_of(number) -> str:
    return next((code for code, starts in BELOW.items() if number.startswith(starts)), "")


def _nature(number) -> str:
    if number.startswith("7"):
        return INCOME
    return {"60": PURCHASES, "66": STAFF}.get(number[:2], OTHER)


def _booked(ledger, start, end, sites):
    """Les lignes de résultat, comme au compte de résultat (13.2)."""
    year = reports.year_of(ledger, start, end)
    rows = reports.lines(ledger, sites).filter(
        BOOKED & RESULT & ~reports.SETTLING, entry__entry_date__range=(start, end)
    )
    if start > year.starts_on:  # Le cumul repris de l'ancien système n'est pas de la période.
        rows = rows.exclude(entry__journal__type=Journal.Type.OPENING)
    return rows


def _moved(ledger, start, end, sites):
    return analytics.active_lines(ledger).filter(
        entry__day__range=(start, end), establishment_id__in=sites
    )


def amounts(ledger, start, end, sites) -> dict:
    """{(service, compte): montant}, écritures analytiques comprises."""
    found = {}
    for rows, amount in (
        (_booked(ledger, start, end, sites), F("credit") - F("debit")),
        (_moved(ledger, start, end, sites), -F("amount")),
    ):
        keys = ("department_id", "account_id", "account__number", "account__label")
        for row in rows.values(*keys).annotate(total=Sum(amount)):
            key = tuple(row[name] for name in keys)
            found[key] = found.get(key, ZERO) + row["total"]
    return {key: amount for key, amount in found.items() if amount}


def _group(cells) -> dict:
    """{nature: {total, comptes}} d'un service."""
    found = {}
    for (_, pk, number, label), amount in sorted(cells, key=lambda cell: cell[0][2]):
        line = found.setdefault(_nature(number), {"amount": ZERO, "accounts": []})
        line["amount"] += amount
        line["accounts"].append(
            {"account_id": pk, "number": number, "label": label, "amount": amount}
        )
    return found


def _compute(ledger, start, end, sites) -> dict:
    return _arranged(amounts(ledger, start, end, sites))


def _arranged(cells) -> dict:
    """Services et comptes hors exploitation, d'après des montants par service et par compte."""
    services, below = {}, {code: {"amount": ZERO, "accounts": []} for code in BELOW}
    merged = {}
    for key, amount in cells.items():
        department, pk, number, label = key
        if code := below_of(number):
            merged.setdefault(code, {}).setdefault((pk, number, label), [ZERO])[0] += amount
        else:
            services.setdefault(department, []).append((key, amount))
    for code, rows in merged.items():
        below[code] = {
            "amount": sum((amount[0] for amount in rows.values()), ZERO),
            "accounts": [
                {"account_id": pk, "number": number, "label": label, "amount": amount[0]}
                for (pk, number, label), amount in sorted(rows.items(), key=lambda r: r[0][1])
                if amount[0]
            ],
        }
    return {"services": {pk: _group(cells) for pk, cells in services.items()}, "below": below}


def _result(lines) -> Decimal:
    return sum((line["amount"] for line in lines.values()), ZERO)


def _totals(found, sections) -> dict:
    """Du chiffre d'affaires des services au résultat net de gestion."""

    def of(section):
        return [lines for pk, lines in found["services"].items() if sections.get(pk) == section]

    operated = sum((_result(lines) for lines in of(Section.OPERATED)), ZERO)
    shared = sum((_result(lines) for lines in of(Section.SHARED)), ZERO)
    after = sum((_result(lines) for lines in of(Section.AFTER)), ZERO)
    unsorted = sum(
        (_result(lines) for pk, lines in found["services"].items() if not sections.get(pk)), ZERO
    )
    below = sum((line["amount"] for line in found["below"].values()), ZERO)
    income = sum(
        (lines[INCOME]["amount"] for lines in of(Section.OPERATED) if INCOME in lines), ZERO
    )
    return {
        "income": income,
        "operated": operated,
        "shared": shared,
        "gross": operated + shared,
        "after": after,
        "below": below,
        "unsorted": unsorted,
        "net": operated + shared + after + below + unsorted,
    }


def _line(code, now, before, budget=None) -> dict:
    now = now or {"amount": ZERO, "accounts": []}
    return {
        "code": code,
        "amount": now["amount"],
        "previous": before,
        "budget": budget,
        "accounts": now["accounts"],
    }


def _of(lines, code) -> Decimal:
    return lines[code]["amount"] if code in lines else ZERO


def _services(ledger, now, before, planned) -> list[dict]:
    rows = []
    known = {row.pk: row for row in Department.objects.filter(ledger=ledger)}
    others = [found["services"] for found in (before, planned) if found]
    used = {*now["services"], *(pk for services in others for pk in services)}
    order = {code: rank for rank, code in enumerate((*Section.values, ""))}

    def place(pk):
        row = known.get(pk)
        return (order[row.section if row else ""], row.code if row else "")

    for pk in sorted(used, key=place):
        lines = now["services"].get(pk, {})
        old = before and before["services"].get(pk, {})
        plan = planned and planned["services"].get(pk, {})
        row = known.get(pk)
        rows.append(
            {
                "id": pk,
                "code": row.code if row else "",
                "label": row.label if row else "",
                "section": row.section if row else "",
                "lines": [
                    _line(
                        code,
                        lines.get(code),
                        None if old is None else _of(old, code),
                        None if plan is None else _of(plan, code),
                    )
                    for code in NATURES
                    if code in lines or (old and code in old) or (plan and code in plan)
                ],
                "result": _result(lines),
                "previous": None if old is None else _result(old),
                "budget": None if plan is None else _result(plan),
            }
        )
    return rows


def _bridge(ledger, start, end, sites, net) -> dict:
    """Du résultat comptable au résultat de gestion : chaque écart vient d'une écriture analytique
    qui a changé d'établissement (11.2)."""
    books = _booked(ledger, start, end, sites).aggregate(net=Sum(F("credit") - F("debit")))["net"]
    rows = (
        _moved(ledger, start, end, sites)
        .values("entry_id", "entry__label", "entry__kind", "entry__day")
        .annotate(total=-Sum("amount"))
        .order_by("entry__day", "entry__label")
    )
    return {
        "books": books or ZERO,
        "moves": [
            {
                "entry_id": row["entry_id"],
                "label": row["entry__label"],
                "kind": row["entry__kind"],
                "day": row["entry__day"],
                "amount": row["total"],
            }
            for row in rows
            if row["total"]
        ],
        "net": net,
    }


# Indicateurs (11.3).


def _hotels(ledger, start, end, sites) -> list[dict]:
    """Le rapport figé du PMS, tel quel : prix moyen et RevPAR n'y sont jamais recalculés."""
    situation, found = modules.situation(), []
    # La journée en cours n'est pas encore clôturée : elle ne manque pas.
    due = (min(end, periods.today() - statements.DAY) - start).days + 1
    for place in ledgers.places(ledger.legal_entity_id).filter(pk__in=sites).order_by("name"):
        if situation.state(place.pk, "pms") != modules.State.ACTIVE:
            continue
        report = closing.period(place.pk, start, end)
        found.append(
            {
                "establishment": place.name,
                "currency": report["currency"],
                "days": len(report["days"]),
                "missing_days": max(due - len(report["days"]), 0),
                **{
                    key: report["totals"][key]
                    for key in ("available", "occupied", "occupancy", "adr", "revpar")
                },
            }
        )
    return found


def _by_rule(ledger, side, kinds, family) -> tuple[set, set]:
    """(comptes, services) que les règles publiées donnent à une famille."""
    rows = RuleLine.objects.filter(
        rule_version__rule__ledger=ledger,
        rule_version__rule__kind__in=kinds,
        rule_version__rule__family=family,
        rule_version__status__in=RuleVersion.LIVE,
        side=side,
        account__isnull=False,
    ).filter(Q(account__number__startswith="6") | Q(account__number__startswith="7"))
    found = list(rows.values_list("account_id", "department_id"))
    return {pk for pk, _ in found}, {pk for _, pk in found if pk}


SALES = ("sale", "folio_sale")
USED = ("goods_received", "stock_entry", "stock_exit", "stock_loss", "stock_shortage")


def _ratio(part, whole) -> Decimal | None:
    return (part / whole).quantize(Decimal("0.0001")) if whole and whole > 0 else None


def _indicators(ledger, found, totals, hotels) -> dict:
    """Vide : la donnée manque. Un ratio ne remplace jamais une donnée absente par zéro."""
    # Une journée non clôturée manque aux chambres, pas aux produits : le rapport serait faux.
    complete = not any(row["missing_days"] for row in hotels)
    available = complete and sum(row["available"] for row in hotels)
    occupied = complete and sum(row["occupied"] for row in hotels)
    amounts, staff, lodging = {}, ZERO, ZERO
    _, rooms = _by_rule(ledger, "credit", SALES, "hebergement")
    for pk, lines in found["services"].items():
        staff -= _of(lines, STAFF)
        if pk in rooms:
            lodging -= sum((_of(lines, code) for code in NATURES if code != INCOME), ZERO)
        for line in lines.values():
            for account in line["accounts"]:
                key = account["account_id"]
                amounts[key] = amounts.get(key, ZERO) + account["amount"]

    def cost(family, nature):
        sales, _ = _by_rule(ledger, "credit", SALES, family)
        used = {
            pk
            for side in ("debit", "credit")
            for pk in _by_rule(ledger, side, USED, nature)[0]
        }  # fmt: skip
        sold = sum((amounts.get(pk, ZERO) for pk in sales), ZERO)
        return _ratio(-sum((amounts.get(pk, ZERO) for pk in used), ZERO), sold), sales | used

    food, food_accounts = cost("restauration", "matieres")
    drinks, drink_accounts = cost("boissons", "marchandises")
    if food_accounts & drink_accounts:  # Un compte commun : les deux coûts se mélangent.
        food = drinks = None

    def per(amount, count):
        return amount / count if count else None

    return {
        "income_per_available": per(totals["income"], available),
        "gross_per_available": per(totals["gross"], available),
        "cost_per_occupied": per(lodging, occupied) if rooms else None,
        "staff_share": _ratio(staff, totals["income"]) if staff else None,
        "food_cost": food,
        "drink_cost": drinks,
    }


def totals_of(ledger, start, end, sites) -> dict:
    """Les seuls totaux d'une période, pour réunir plusieurs sociétés."""
    sections = dict(Department.objects.filter(ledger=ledger).values_list("pk", "section"))
    return _totals(_compute(ledger, start, end, sites), sections)


def show(ledger, *, start, end, sites) -> dict:
    """Le résultat d'une période, avec la même période de l'année d'avant si elle est tenue."""
    now = _compute(ledger, start, end, sites)
    sections = dict(Department.objects.filter(ledger=ledger).values_list("pk", "section"))
    totals = _totals(now, sections)
    earlier = statements.year_before(start), statements.year_before(end)
    kept = FiscalYear.objects.filter(ledger=ledger, kept_from__lte=earlier[0])
    before = old = None
    if kept.filter(ends_on__gte=earlier[1]).exists():
        before = _compute(ledger, *earlier, sites)
        old = _totals(before, sections)
    cells, plan = budgets.planned(ledger, start=start, end=end, sites=sites), None
    planned = None if cells is None else _arranged(cells)
    if planned:
        plan = _totals(planned, sections)
    below = {
        code: [found and found["below"][code]["amount"] for found in (before, planned)]
        for code in BELOW
    }
    hotels = _hotels(ledger, start, end, sites)
    drafts = EntryLine.objects.filter(
        RESULT,
        entry__ledger=ledger,
        entry__status__in=Entry.DRAFTS,
        entry__entry_date__range=(start, end),
        establishment_id__in=sites,
    )
    return {
        "services": _services(ledger, now, before, planned),
        "below": [
            _line(code, line, *below[code])
            for code, line in now["below"].items()
            if line["amount"] or any(below[code])
        ],
        "totals": {
            key: {"amount": amount, "previous": old and old[key], "budget": plan and plan[key]}
            for key, amount in totals.items()
        },
        "bridge": _bridge(ledger, start, end, sites, totals["net"]),
        "hotels": hotels,
        "indicators": _indicators(ledger, now, totals, hotels),
        "drafts": drafts.values("entry_id").distinct().count(),
    }

"""Bilan et compte de résultat, calculés depuis les écritures validées (section 13).

Un montant du résultat est positif s'il l'augmente : une charge porte le signe moins, et un total
est toujours une somme. Le solde d'un compte collectif se lit tiers par tiers : une créance et une
dette ne se compensent pas.
"""

import datetime
from calendar import monthrange
from decimal import Decimal

from django.db.models import F, Sum
from django.db.models.functions import Coalesce

from apps.core.errors_identity import Refused

from ..models import BookSeal, Entry, FiscalYear, Journal, Period
from . import reports, statement_tables
from .reports import BOOKED, RESULT, ZERO
from .statement_tables import ASSETS, GRAND, INCOME, ITEM, LIABILITIES

DAY = datetime.timedelta(days=1)
# Résultats que la clôture annuelle n'a pas encore portés aux comptes 12 et 13.
CARRIED, CURRENT = ("12", "Résultat antérieur, pas encore reporté"), ("13", "Résultat en cours")


def _balances(lines, income) -> list[dict]:
    """[{account_id, number, label, amount}] : débits moins crédits, par compte et par tiers."""
    lines = lines.filter(RESULT) if income else lines.exclude(RESULT)
    found = (
        lines.values(
            account_ref=F("account_id"),
            number=F("account__number"),
            name=F("account__label"),
            party=Coalesce("third_party__merged_into_id", "third_party_id"),
        )
        .annotate(amount=Sum(F("debit") - F("credit")))
        .order_by("number")
    )
    return [
        {
            "account_id": row["account_ref"],
            "number": row["number"],
            "label": row["name"],
            "amount": row["amount"],
        }
        for row in found
        if row["amount"]
    ]


def _net(lines) -> Decimal:
    """Résultat de ces lignes : produits moins charges."""
    return lines.filter(RESULT).aggregate(net=Sum(F("credit") - F("debit")))["net"] or ZERO


def spread(items, rows, *, income) -> tuple[dict, dict]:
    """({(état, code): {brut, amortissements, comptes}}, {numéro sans poste: solde})."""
    table = statement_tables.Table(items)
    filled, missing = {}, {}
    for row in rows:
        place = table.place(row["number"], income=income, debit=row["amount"] > 0)
        if place is None:
            missing[row["number"]] = missing.get(row["number"], ZERO) + row["amount"]
            continue
        statement, code, column = place
        cell = filled.setdefault(
            (statement, code), {"accounts": ZERO, "depreciation": ZERO, "rows": {}}
        )
        # À l'actif, le débit compte en plus ; au passif et au résultat, le crédit.
        amount = row["amount"] if statement == ASSETS else -row["amount"]
        cell[column] += amount if column == "accounts" else -amount
        shown = cell["rows"].setdefault((row["account_id"], row["number"], row["label"]), [ZERO])
        shown[0] += amount
    return filled, missing


def filled(items, statement, cells) -> list[dict]:
    """Les postes d'un état, dans l'ordre, totaux compris."""
    part = {item["code"]: item for item in items if item["statement"] == statement}
    done = {}

    def value(code):
        if code not in done:
            if part[code]["kind"] == ITEM:
                cell = cells.get((statement, code), {})
                done[code] = cell.get("accounts", ZERO), cell.get("depreciation", ZERO)
            else:
                parts = [value(other) for other in part[code]["sum"]]
                done[code] = sum(p[0] for p in parts), sum(p[1] for p in parts)
        return done[code]

    result = []
    for code, item in part.items():
        gross, depreciation = value(code)
        rows = cells.get((statement, code), {}).get("rows", {})
        result.append(
            {
                "code": code,
                "label": item["label"],
                "kind": item["kind"],
                "gross": gross,
                "depreciation": depreciation,
                "amount": gross - depreciation,
                "accounts": [
                    {"account_id": pk, "number": number, "label": label, "amount": amount[0]}
                    for (pk, number, label), amount in rows.items()
                ],
            }
        )
    return result


def _grand(items, statement) -> str:
    return next(i["code"] for i in items if i["statement"] == statement and i["kind"] == GRAND)


def _total(rows, code) -> Decimal:
    return next(row["amount"] for row in rows if row["code"] == code)


def income_statement(ledger, items, *, start, end, sites, inventory=True) -> tuple[list, dict]:
    year = reports.year_of(ledger, start, end)
    lines = reports.lines(ledger, sites, None if inventory else end).filter(
        BOOKED & ~reports.SETTLING, entry__entry_date__range=(start, end)
    )
    if start > year.starts_on:  # Le cumul repris de l'ancien système n'est pas de la période.
        lines = lines.exclude(entry__journal__type=Journal.Type.OPENING)
    cells, missing = spread(items, _balances(lines, True), income=True)
    return filled(items, INCOME, cells), missing


def balance_sheet(ledger, items, *, end, sites, inventory=True) -> tuple[list, list, dict]:
    """Actif, passif et comptes sans poste, à une date."""
    year = reports.year_of(ledger, end, end)
    lines = reports.lines(ledger, sites, None if inventory else end).filter(
        BOOKED, entry__entry_date__lte=end
    )
    rows = _balances(lines, False)
    for (number, label), net in (
        (CARRIED, _net(lines.filter(entry__entry_date__lt=year.starts_on))),
        (CURRENT, _net(lines.filter(entry__entry_date__gte=year.starts_on))),
    ):
        if net:
            rows.append({"account_id": None, "number": number, "label": label, "amount": -net})
    cells, missing = spread(items, rows, income=False)
    return filled(items, ASSETS, cells), filled(items, LIABILITIES, cells), missing


def trial(ledger, *, start, end, sites) -> tuple[list, list]:
    """Soldes de bilan à la date de fin, et soldes de résultat de la période, compte par compte.
    Le résultat d'avant `start` est au bilan, comme résultat antérieur."""
    lines = reports.lines(ledger, sites).filter(BOOKED, entry__entry_date__lte=end)
    balance = _balances(lines, False)
    income = _balances(
        lines.filter(~reports.SETTLING, entry__entry_date__gte=start).exclude(
            entry__journal__type=Journal.Type.OPENING
        ),
        True,
    )
    # Tout ce que la période ne porte pas : exercices d'avant, début d'exercice, clôture.
    rest = _net(lines) + sum((row["amount"] for row in income), ZERO)
    if rest:
        number, label = CARRIED
        balance.append({"account_id": None, "number": number, "label": label, "amount": -rest})
    return balance, income


def year_before(day) -> datetime.date:
    """Le même jour un an plus tôt ; une fin de mois reste une fin de mois."""
    last = monthrange(day.year, day.month)[1] == day.day
    limit = monthrange(day.year - 1, day.month)[1]
    return day.replace(year=day.year - 1, day=limit if last else min(day.day, limit))


def _with_previous(rows, before) -> None:
    amounts = {row["code"]: row["amount"] for row in before or ()}
    for row in rows:
        row["previous"] = amounts.get(row["code"], ZERO) if before else None


def compute(ledger, items, *, start, end, sites, whole, inventory=True) -> dict:
    """Les états d'une période ; `whole` : toute la société, donc le bilan aussi (RG-ETA-04)."""
    year = reports.year_of(ledger, start, end)
    income, missing = income_statement(
        ledger, items, start=start, end=end, sites=sites, inventory=inventory
    )
    before = (year_before(start), year_before(end))
    known = FiscalYear.objects.filter(ledger=ledger)
    earlier = known.filter(kept_from__lte=before[0], ends_on__gte=before[1]).exists()
    _with_previous(
        income,
        income_statement(ledger, items, start=before[0], end=before[1], sites=sites)[0]
        if earlier
        else None,
    )
    assets = liabilities = None
    problems = []
    if whole:
        assets, liabilities, more = balance_sheet(
            ledger, items, end=end, sites=sites, inventory=inventory
        )
        missing |= more
        opening = year.starts_on - DAY
        last = known.filter(ends_on=opening).exists()
        earlier = balance_sheet(ledger, items, end=opening, sites=sites) if last else (None, None)
        _with_previous(assets, earlier[0])
        _with_previous(liabilities, earlier[1])
        gap = _total(assets, _grand(items, ASSETS)) - _total(
            liabilities, _grand(items, LIABILITIES)
        )
        if gap:
            problems.append({"code": "BILAN_DESEQUILIBRE", "detail": str(gap)})
    if missing:
        problems.insert(0, {"code": "COMPTE_SANS_POSTE", "detail": ", ".join(sorted(missing))})
    drafts = Entry.objects.filter(
        ledger=ledger, status__in=Entry.DRAFTS, entry_date__range=(start, end)
    ).count()
    return {
        "assets": assets,
        "liabilities": liabilities,
        "income": income,
        "problems": problems,
        "drafts": drafts,
    }


def _stored(ledger, start, end) -> BookSeal | None:
    """La clôture qui a arrêté exactement ces états. En fin d'exercice, seule la clôture annuelle
    compte : celle de décembre ignore les travaux d'inventaire."""
    seal = (
        BookSeal.objects.select_related("table", "through__year")
        .filter(ledger=ledger, status=BookSeal.Status.SEALED, through__ends_on=end)
        .order_by("-through__number")
        .first()
    )
    if seal is None or seal.through.year.starts_on != start:
        return None
    monthly = seal.through.kind == Period.Kind.MONTH
    return None if monthly and seal.through.year.ends_on == end else seal


def show(ledger, *, start, end, sites, whole) -> dict:
    """Ce que l'écran montre : l'état arrêté par une clôture, sinon un calcul provisoire."""
    if whole and (seal := _stored(ledger, start, end)):
        return {**_thawed(seal.statements), "table": seal.table, "final": True, "seal": seal}
    table = statement_tables.published(ledger)
    if table is None:
        raise Refused(
            "Aucune table de correspondance n'est publiée : préparez-la d'abord.",
            code="TABLE_ABSENTE",
        )
    found = compute(ledger, table.items, start=start, end=end, sites=sites, whole=whole)
    return {**found, "table": table, "final": False, "seal": None}


def _thawed(kept) -> dict:
    """L'inverse de `frozen` : les mêmes montants, en nombres."""

    def number(row, *keys):
        return {key: None if row[key] is None else Decimal(row[key]) for key in keys}

    def read(row):
        accounts = [{**line, **number(line, "amount")} for line in row["accounts"]]
        amounts = number(row, "gross", "depreciation", "amount", "previous")
        return {**row, **amounts, "accounts": accounts}

    names = ("assets", "liabilities", "income")
    return {**kept, **{name: [read(row) for row in kept[name]] for name in names}}


def frozen(ledger, items, *, start, end, sites, unit, inventory=False) -> dict:
    """Copie à garder avec la clôture : montants en texte, à la précision de la monnaie."""

    def text(value):
        return None if value is None else str(value.quantize(unit))

    found = compute(
        ledger, items, start=start, end=end, sites=sites, whole=True, inventory=inventory
    )
    for name in ("assets", "liabilities", "income"):
        for row in found[name]:
            for key in ("gross", "depreciation", "amount", "previous"):
                row[key] = text(row[key])
            for line in row["accounts"]:
                line["amount"] = text(line["amount"])
                line["account_id"] = line["account_id"] and str(line["account_id"])
    return found

"""Budgets : versions, saisie, import, approbation, suivi et alertes (section 11.5).

Un montant prévu est positif dans le sens naturel du compte : une charge ou un produit. Le budget
informe ; il n'autorise ni ne bloque une dépense (RG-ANA-05).
"""

import datetime
import re
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, csv_files, notifications, parameters
from apps.socle.services import money

from ..models import (
    Account,
    Budget,
    BudgetAlert,
    BudgetLine,
    Department,
    Entry,
    FiscalYear,
    Ledger,
    Period,
)
from . import assets, common, periods, statements

ZERO, HUNDRED = Decimal(0), Decimal(100)
Status = Budget.Status
PREFIX = re.compile(r"[678][0-9]{1,11}")
# Comptes 8 dont le crédit est naturel : produits, reprises et subventions hors activités.
GAINS = ("7", "82", "84", "86", "88")
MAX_ROWS = 1000
EMPTY, LAST_YEAR, APPROVED = SOURCES = ("vide", "annee_passee", "approuve")
CODE = "IMPORT_INVALIDE"
HEADERS = {
    "department": ("service", "code service"),
    "prefix": ("compte", "comptes", "numéro", "numero"),
}


def is_gain(prefix) -> bool:
    return prefix.startswith(GAINS)


def _signed(prefix, amount) -> Decimal:
    """Vers le signe du résultat : une charge le diminue."""
    return amount if is_gain(prefix) else -amount


def months_of(year) -> list[datetime.date]:
    """Les mois de l'exercice, même ceux d'avant la tenue dans Nodinno."""
    count = assets.months_between(year.starts_on, year.ends_on)
    return [assets.shift(year.starts_on, rank) for rank in range(count)]


def _names(ledger) -> dict:
    return dict(Account.objects.filter(ledger=ledger).values_list("number", "label"))


# Lignes.


def _checked(ledger, year, rows) -> list[BudgetLine]:
    from .hotel_results import below_of

    if len(rows) > MAX_ROWS:
        raise Refused(f"{MAX_ROWS} lignes au plus par budget.", code="BUDGET_INVALIDE")
    months, found, seen = months_of(year), [], {}
    services = {
        row.pk: row
        for row in Department.objects.filter(ledger=ledger, status=Department.Status.ACTIVE)
    }
    for rank, row in enumerate(rows, start=1):
        prefix, department = row["prefix"].strip(), row.get("department_id")

        def bad(message, rank=rank):
            raise Refused(f"Ligne {rank} : {message}", code="BUDGET_INVALIDE")

        if not PREFIX.fullmatch(prefix):
            bad("un budget porte sur un compte 6, 7 ou 8, ou un groupe d'au moins deux chiffres.")
        if below_of(prefix):
            department = None  # Hors exploitation : ces comptes se suivent pour l'établissement.
        elif department not in services:
            bad(f"choisissez le service du compte {prefix}.")
        for other in seen.setdefault(department, []):
            if other.startswith(prefix) or prefix.startswith(other):
                bad(f"{prefix} et {other} se recouvrent dans le même service.")
        seen[department].append(prefix)
        if len(row["amounts"]) != len(months):
            bad(f"donnez un montant pour chacun des {len(months)} mois.")
        for month, amount in zip(months, row["amounts"], strict=True):
            if money.quantize(amount, ledger.currency) != amount or abs(amount) >= 10**15:
                bad("montant invalide.")
            if any(row["amounts"]):
                found.append(
                    BudgetLine(
                        department=services.get(department),
                        prefix=prefix,
                        month=month,
                        amount=amount,
                    )
                )
    return found


def _write(budget, lines) -> None:
    budget.lines.all().delete()
    for line in lines:
        line.budget, line.organisation_id = budget, budget.organisation_id
    BudgetLine.objects.bulk_create(lines, batch_size=500)


def _last_year(ledger, year, establishment_id, percent) -> list[dict]:
    """Le réalisé de chaque mois de l'année d'avant, compte par compte, avec le pourcentage."""
    from . import hotel_results

    rows = {}
    months = months_of(year)
    unit = money.quantize
    for rank, month in enumerate(months):
        start = statements.year_before(month)
        end = assets.end_of(start)
        kept = FiscalYear.objects.filter(
            ledger=ledger, starts_on__lte=start, ends_on__gte=end, kept_from__lte=start
        )
        if not kept.exists():
            continue
        cells = hotel_results.amounts(ledger, start, end, {establishment_id})
        for (department, _, number, _label), amount in cells.items():
            if hotel_results.below_of(number):
                department = None
            elif department is None:
                continue
            row = rows.setdefault((department, number), [ZERO] * len(months))
            row[rank] += _signed(number, amount) * (HUNDRED + percent) / HUNDRED
    if not rows:
        raise Refused(
            "L'année d'avant n'est pas tenue dans Nodinno : partez d'un budget vide.",
            code="ANNEE_PASSEE_ABSENTE",
        )
    active = set(
        Department.objects.filter(ledger=ledger, status="actif").values_list("pk", flat=True)
    )
    return [
        {
            "department_id": department,
            "prefix": number,
            "amounts": [unit(amount, ledger.currency) for amount in amounts],
        }
        for (department, number), amounts in rows.items()
        if department is None or department in active
    ]


def grid(budget) -> list[dict]:
    """[{department_id, prefix, amounts}] : une ligne par service et compte."""
    ranks = {month: rank for rank, month in enumerate(months_of(budget.year))}
    rows = {}
    lines = budget.lines.select_related("department").order_by("department__code", "prefix")
    for line in lines:
        row = rows.setdefault(
            (line.department_id, line.prefix),
            {
                "department_id": line.department_id,
                "department": line.department.label if line.department else "",
                "department_code": line.department.code if line.department else "",
                "prefix": line.prefix,
                "amounts": [ZERO] * len(ranks),
            },
        )
        row["amounts"][ranks[line.month]] = line.amount
    return list(rows.values())


# Versions.


def create(ledger_id, *, year_id, establishment_id, source=EMPTY, percent=ZERO, note="") -> Budget:
    """Nouvelle version en brouillon : vide, depuis l'année passée, ou révision de l'approuvée."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = FiscalYear.objects.get(pk=year_id, ledger=ledger)
        rows = Budget.objects.filter(year=year, establishment_id=establishment_id)
        if rows.filter(status=Status.DRAFT).exists():
            raise Refused("Une version est déjà en préparation.", code="VERSION_EN_COURS")
        lines = []
        if source == LAST_YEAR:
            lines = _last_year(ledger, year, establishment_id, percent)
        elif source == APPROVED:
            approved = rows.filter(status=Status.APPROVED).first()
            if approved is None:
                raise Refused("Aucun budget n'est encore approuvé.", code="BUDGET_ABSENT")
            lines = _still_open(ledger, grid(approved))
        last = rows.order_by("-number").first()
        budget = Budget(
            ledger=ledger,
            year=year,
            establishment_id=establishment_id,
            number=last.number + 1 if last else 1,
            note=note.strip(),
            authors=[str(current().user_id)],
        )
        budget.save()
        _write(budget, _checked(ledger, year, lines))
        audit.record("budget.create", budget, after={"number": budget.number, "source": source})
        common.changed()
    return budget


def _still_open(ledger, rows) -> list[dict]:
    active = set(
        Department.objects.filter(ledger=ledger, status="actif").values_list("pk", flat=True)
    )
    return [row for row in rows if row["department_id"] is None or row["department_id"] in active]


def _draft(ledger, budget_id, expected_version=None) -> Budget:
    budget = (
        Budget.objects.select_for_update(of=("self",))
        .select_related("year")
        .get(pk=budget_id, ledger=ledger)
    )
    if expected_version is not None:
        common.check_version(budget, expected_version)
    if budget.status != Status.DRAFT:
        raise Refused("Un budget approuvé est figé : préparez une révision.", code="BUDGET_FIGE")
    return budget


def _touched(budget) -> None:
    author = str(current().user_id)
    if author not in budget.authors:
        budget.authors = [*budget.authors, author]
    budget.version += 1


def save_lines(ledger_id, budget_id, rows, *, expected_version, note=None) -> Budget:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        budget = _draft(ledger, budget_id, expected_version)
        _write(budget, _checked(ledger, budget.year, rows))
        if note is not None:
            budget.note = note.strip()
        _touched(budget)
        budget.save()
        audit.record("budget.edit", budget, after={"lines": len(rows)})
        common.changed()
    return budget


def template(budget) -> bytes:
    """La grille en CSV : le même fichier se remplit dans un tableur et se réimporte."""
    head = ["service", "compte", *(f"{month:%m/%Y}" for month in months_of(budget.year))]
    unit = Decimal(1).scaleb(-money.currency(budget.ledger.currency).decimals)
    return csv_files.build(
        head,
        [
            [row["department_code"], row["prefix"], *(a.quantize(unit) for a in row["amounts"])]
            for row in grid(budget)
        ],
    )


def read_file(ledger, year, content) -> list[dict]:
    """Les lignes d'un CSV : service, compte, puis une colonne par mois de l'exercice."""
    if len(content) > 2 * 1024 * 1024:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code=CODE)
    if content.startswith(b"PK"):
        raise Refused("Enregistrez le classeur au format CSV, puis importez-le.", code=CODE)
    table = csv_files.rows(content)
    columns = csv_files.columns(table[0], HEADERS) if table else {}
    titles = [title.strip() for title in table[0]] if table else []
    ranks = []
    for month in months_of(year):
        title = f"{month:%m/%Y}"
        if title not in titles or set(columns) != set(HEADERS):
            raise Refused(
                "La première ligne doit nommer « service », « compte », puis chaque mois "
                f"(« {title} »).",
                code=CODE,
            )
        ranks.append(titles.index(title))
    services = {
        row.code.casefold(): row.pk
        for row in Department.objects.filter(ledger=ledger, status="actif")
    }
    found = []
    for rank, cells in enumerate(table[1:], start=2):
        if not any(cell.strip() for cell in cells):
            continue
        cells = cells + [""] * (len(titles) - len(cells))
        code = cells[columns["department"]].strip()
        if code and code.casefold() not in services:
            raise Refused(f"Ligne {rank} : le service « {code} » n'existe pas.", code=CODE)
        try:
            amounts = [csv_files.decimal(cells[c]) if cells[c].strip() else ZERO for c in ranks]
        except ValueError:
            raise Refused(f"Ligne {rank} : un montant ne se lit pas.", code=CODE) from None
        found.append(
            {
                "department_id": services.get(code.casefold()),
                "prefix": cells[columns["prefix"]].strip(),
                "amounts": amounts,
            }
        )
    return found


def import_lines(ledger_id, budget_id, content, *, expected_version) -> Budget:
    """Remplace la grille du brouillon par le fichier, en entier ou pas du tout."""
    ledger = Ledger.objects.get(pk=ledger_id)
    year = Budget.objects.select_related("year").get(pk=budget_id, ledger=ledger).year
    rows = read_file(ledger, year, content)
    return save_lines(ledger_id, budget_id, rows, expected_version=expected_version)


def approve(ledger_id, budget_id, *, expected_version) -> Budget:
    """Par une personne qui n'y a pas touché ; la version d'avant est remplacée, et gardée."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        budget = _draft(ledger, budget_id, expected_version)
        if str(current().user_id) in budget.authors:
            raise Refused(
                "Vous avez préparé ce budget : une autre personne doit l'approuver.",
                code="AUTO_APPROBATION",
            )
        if not budget.lines.exists():
            raise Refused("Ce budget est vide.", code="BUDGET_INVALIDE")
        for old in Budget.objects.filter(
            year=budget.year, establishment_id=budget.establishment_id, status=Status.APPROVED
        ):
            old.status = Status.REPLACED
            old.version += 1
            old.save()
        budget.status, budget.approved_at = Status.APPROVED, timezone.now()
        budget.approved_by_id = current().user_id
        budget.version += 1
        budget.save()
        audit.record("budget.approve", budget, after={"number": budget.number})
        common.changed()
    return budget


def discard(ledger_id, budget_id) -> None:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        budget = _draft(ledger, budget_id)
        audit.record("budget.discard", budget, before={"number": budget.number})
        budget.lines.all().delete()
        budget.delete()
        common.changed()


# Suivi.


def approved(ledger, day, establishment_id) -> Budget | None:
    return (
        Budget.objects.select_related("year")
        .filter(
            ledger=ledger,
            establishment_id=establishment_id,
            status=Status.APPROVED,
            year__starts_on__lte=day,
            year__ends_on__gte=day,
        )
        .first()
    )


def whole_months(start, end) -> bool:
    return start.day == 1 and end == assets.end_of(end)


def planned(ledger, *, start, end, sites) -> dict | None:
    """{(service, None, compte, intitulé): montant signé}, pour le résultat de l'hôtel. Rien si un
    établissement n'a pas de budget approuvé, ou si la période coupe un mois."""
    if not sites or not whole_months(start, end):
        return None
    found, names = {}, _names(ledger)
    for site in sites:
        budget = approved(ledger, start, site)
        if budget is None or budget.year.ends_on < end:
            return None
        for line in budget.lines.filter(month__range=(start, end)):
            key = (line.department_id, None, line.prefix, names.get(line.prefix, ""))
            found[key] = found.get(key, ZERO) + _signed(line.prefix, line.amount)
    return found


def _actual(ledger, start, end, site) -> dict:
    """{(service, compte): montant naturel}."""
    from . import hotel_results

    found = {}
    for (department, _, number, _label), amount in hotel_results.amounts(
        ledger, start, end, {site}
    ).items():
        key = (None if hotel_results.below_of(number) else department, number)
        found[key] = found.get(key, ZERO) + _signed(number, amount)
    return found


def _owner(keys, department, number) -> tuple | None:
    """La ligne de budget qui couvre ce compte."""
    for size in range(len(number), 1, -1):
        if (department, number[:size]) in keys:
            return department, number[:size]
    return None


def ratio(part, whole) -> Decimal | None:
    if not whole:
        return None
    return (part * HUNDRED / abs(whole)).quantize(Decimal("0.1"), ROUND_HALF_UP)


def followup(ledger, *, establishment_id, start, end) -> dict:
    """Réalisé, budget et année passée, ligne par ligne ; ce que le budget ne prévoit pas reste
    visible, compte par compte."""
    if not whole_months(start, end):
        raise Refused("Le suivi se lit par mois entiers.", code="DATE_INVALIDE")
    budget = approved(ledger, start, establishment_id)
    if budget is None or budget.year.ends_on < end:
        raise Refused("Aucun budget approuvé ne couvre cette période.", code="BUDGET_ABSENT")
    rows = {}

    def cell(key, inside):
        return rows.setdefault(
            key, {"planned": inside, "actual": ZERO, "budget": ZERO, "previous": ZERO}
        )

    for line in budget.lines.all():
        row = cell((line.department_id, line.prefix), True)
        if start <= line.month <= end:
            row["budget"] += line.amount
    keys = set(rows)
    before = statements.year_before(start), statements.year_before(end)
    kept = FiscalYear.objects.filter(
        ledger=ledger, kept_from__lte=before[0], ends_on__gte=before[1], starts_on__lte=before[0]
    ).exists()
    periods_read = [("actual", start, end)] + ([("previous", *before)] if kept else [])
    for name, first, last in periods_read:
        for (department, number), amount in _actual(ledger, first, last, establishment_id).items():
            owner = _owner(keys, department, number)
            cell(owner or (department, number), owner is not None)[name] += amount
    names = _names(ledger)
    services = {row.pk: row for row in Department.objects.filter(ledger=ledger)}
    found, totals = [], {}
    for (department, prefix), row in rows.items():
        if not (row["actual"] or row["budget"] or row["previous"]):
            continue
        gain, service = is_gain(prefix), services.get(department)
        gap = row["actual"] - row["budget"]
        found.append(
            {
                "department_id": department,
                "department": service.label if service else "",
                "department_code": service.code if service else "",
                "prefix": prefix,
                "label": names.get(prefix, ""),
                "gain": gain,
                "planned": row["planned"],
                "actual": row["actual"],
                "budget": row["budget"],
                "previous": row["previous"] if kept else None,
                "gap": gap,
                "percent": ratio(gap, row["budget"]),
                "previous_percent": ratio(row["actual"] - row["previous"], row["previous"]),
                "adverse": gap < 0 if gain else gap > 0,
            }
        )
        side = totals.setdefault(gain, dict.fromkeys(("actual", "budget", "previous"), ZERO))
        for name in side:
            side[name] += row[name]
    found.sort(key=lambda row: (not row["gain"], row["department_code"], row["prefix"]))
    empty = dict.fromkeys(("actual", "budget", "previous"), ZERO)
    gains, charges = totals.get(True, empty), totals.get(False, empty)
    result = {name: gains[name] - charges[name] for name in empty}
    return {
        "budget": budget,
        "rows": found,
        "has_previous": kept,
        "totals": [
            {"code": code, **side, "gap": side["actual"] - side["budget"],
             "percent": ratio(side["actual"] - side["budget"], side["budget"])}
            for code, side in (("produits", gains), ("charges", charges), ("resultat", result))
        ],
    }  # fmt: skip


def hint(ledger, expense) -> list[dict]:
    """Ce qui reste au budget du mois pour chaque ligne d'une facture de frais. Il informe
    l'approbateur, sans rien bloquer (RG-ANA-05)."""
    from .hotel_results import below_of

    budget = approved(ledger, expense.invoiced_on, expense.establishment_id)
    if budget is None:
        return []
    start = assets.first_of(expense.invoiced_on)
    lines = {
        (line.department_id, line.prefix): line.amount for line in budget.lines.filter(month=start)
    }
    keys = {(line.department_id, line.prefix) for line in budget.lines.all()}
    asked = {}
    for line in expense.lines.select_related("account"):
        number = line.account.number
        if number[0] not in "678":
            continue
        department = None if below_of(number) else line.department_id
        owner = _owner(keys, department, number)
        key = owner or (department, number)
        row = asked.setdefault(key, {"planned": owner is not None, "amount": ZERO})
        cost = line.net + (ZERO if line.recoverable else line.tax_amount)
        row["amount"] += cost
    rate = Decimal(1)
    if expense.currency != ledger.currency:
        rate = money.rate(expense.currency, ledger.currency)
    actual = _actual(ledger, start, assets.end_of(start), expense.establishment_id)
    booked = expense.entry and expense.entry.status in Entry.BOOKED
    names = _names(ledger)
    services = dict(Department.objects.filter(ledger=ledger).values_list("pk", "label"))
    found = []
    for (department, prefix), row in asked.items():
        amount = money.quantize(row["amount"] * rate, ledger.currency)
        spent = sum(
            (
                value
                for (service, number), value in actual.items()
                if service == department and number.startswith(prefix)
            ),
            ZERO,
        )
        if booked:  # Déjà dans le réalisé.
            spent -= amount
        plan = lines.get((department, prefix), ZERO)
        found.append(
            {
                "department": services.get(department, ""),
                "prefix": prefix,
                "label": names.get(prefix, ""),
                "month": start,
                "planned": row["planned"],
                "budget": plan,
                "spent": spent,
                "amount": amount,
                "left": plan - spent - amount,
            }
        )
    return found


def watch() -> int:
    """Chaque jour : prévient une fois quand une charge du mois, ou du mois passé, dépasse son
    budget de plus que le seuil."""
    count = 0
    today = periods.today()
    months = [assets.first_of(today), assets.shift(today, -1)]
    limit = Decimal(parameters.get("accounting.budget_alert", None))
    if not limit:
        return 0
    rows = Budget.objects.filter(status=Status.APPROVED, ledger__status=Ledger.Status.ACTIVE)
    for budget in rows.select_related("ledger", "year", "establishment"):
        for month in months:
            if not budget.year.starts_on <= month <= budget.year.ends_on:
                continue
            if not Period.objects.filter(year=budget.year, starts_on=month).exists():
                continue
            actual = _actual(budget.ledger, month, assets.end_of(month), budget.establishment_id)
            lines = {
                (line.department_id, line.prefix): line for line in budget.lines.filter(month=month)
            }
            spent = {}
            for (department, number), amount in actual.items():
                if owner := _owner(lines, department, number):
                    spent[owner] = spent.get(owner, ZERO) + amount
            known = set(
                BudgetAlert.objects.filter(line__budget=budget, line__month=month).values_list(
                    "line", flat=True
                )
            )
            over = [
                (lines[key], amount)
                for key, amount in spent.items()
                if not is_gain(key[1])
                and lines[key].pk not in known
                and amount > lines[key].amount * (HUNDRED + limit) / HUNDRED
            ]
            if not over:
                continue
            for line, amount in over:
                BudgetAlert(line=line, actual=amount).save()
            notifications.notify_holders(
                "budget.edit",
                budget.establishment_id,
                "accounting.budget_overrun",
                establishment=budget.establishment.name,
                month=f"{month:%m/%Y}",
                accounts=", ".join(sorted({line.prefix for line, _ in over})[:5]),
                count=len(over),
            )
            count += len(over)
    return count

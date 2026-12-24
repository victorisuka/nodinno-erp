"""Travaux d'inventaire : un assistant propose chaque écriture en brouillard (section 12.2).

Une ligne donne un débit, un crédit et un montant, ou de quoi le calculer : une part de la base,
ou le temps qui dépasse l'exercice. Le calcul s'écrit dans le libellé. Les comptes proposés
viennent du plan ; le comptable les change. Aucun taux n'est inventé : ceux des devises viennent du
Socle, les pourcentages de la personne qui saisit.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Case, DecimalField, F, Q, Sum, When

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Organisation
from apps.core.services import audit
from apps.socle.services import money

from ..models import (
    Account,
    Entry,
    EntryLine,
    FiscalYear,
    InventoryWork,
    Journal,
    Period,
    ThirdParty,
)
from . import accounts, chain, common, documents, entries, matchings
from .entries import CONVERSION

ZERO, DAY = Decimal(0), datetime.timedelta(days=1)
State = InventoryWork.State
MONEY = DecimalField(max_digits=24, decimal_places=4)
SHARE, SPREAD, COMPUTED, FREE = "part", "periode", "calcul", "montant"
# Une avance reçue ou versée se règle en nature : sa valeur ne suit plus le cours.
SETTLED_IN_KIND = ("409", "419")
MAX_ROWS = 200


@dataclass(frozen=True)
class Work:
    code: str
    label: str
    form: str  # Ce que l'on saisit sur chaque ligne.
    debit: str  # Comptes proposés : le premier que le plan contient.
    credit: str
    reverses: bool = False


WORKS = {
    work.code: work
    for work in (
        Work("factures_non_parvenues", "Factures non parvenues", FREE, "", "4081/408", True),
        Work("factures_a_etablir", "Factures à établir", FREE, "4181/418", "", False),
        Work("charges_avance", "Charges constatées d'avance", SPREAD, "476", "", True),
        Work("produits_avance", "Produits constatés d'avance", SPREAD, "", "477", True),
        Work("ecarts_inventaire", "Écarts d'inventaire physique", FREE, "603", "3"),
        Work("creances_douteuses", "Créances douteuses", SHARE, "6594/659/65", "491/49"),
        Work("depreciation_stocks", "Dépréciation des stocks", SHARE, "6593/659/65", "39"),
        Work("amortissements", "Dotations aux amortissements", FREE, "681/68", "28"),
        Work(CONVERSION, "Écarts de conversion", COMPUTED, "478", "479", True),
        Work("conges_provisions", "Congés à payer et provisions", FREE, "66", "428/42"),
        Work("impot", "Impôt sur le résultat", FREE, "891/89", "441/44"),
    )
}


def work_of(code) -> Work:
    found = WORKS.get(code)
    if found is None:
        raise Refused("Travail d'inventaire inconnu.", code="TRAVAIL_INCONNU")
    return found


def booked(year) -> dict:
    """{travail: [écritures]} de l'exercice, sans les annulées ni les extournes."""
    rows = (
        Entry.objects.filter(year=year, period__kind=Period.Kind.INVENTORY)
        .exclude(work="")
        .exclude(status=Entry.Status.CORRECTED)
        .exclude(origin__in=(Entry.Origin.NEGATIVE, Entry.Origin.REVERSAL))
        .select_related("journal", "year")
        .order_by("provisional_number")
    )
    found = {}
    for row in rows:
        found.setdefault(row.work, []).append(row)
    return found


def situation(year) -> list[dict]:
    marks = {row.code: row for row in InventoryWork.objects.filter(year=year)}
    made = booked(year)
    return [
        {
            "code": work.code,
            "label": work.label,
            "form": work.form,
            "reverses": work.reverses,
            "state": marks[work.code].state if work.code in marks else "",
            "reason": marks[work.code].reason if work.code in marks else "",
            "by": marks[work.code].updated_by_id if work.code in marks else None,
            "at": marks[work.code].updated_at if work.code in marks else None,
            "entries": [
                {
                    "id": row.pk,
                    "reference": chain.name(row),
                    "label": row.label,
                    "status": row.status,
                    "total": row.total,
                    "reverses_on": row.reverses_on,
                }
                for row in made.get(work.code, ())
            ],
        }
        for work in WORKS.values()
    ]


def _year(ledger, year_id) -> FiscalYear:
    year = FiscalYear.objects.get(pk=year_id, ledger=ledger)
    if year.status == FiscalYear.Status.CLOSED:
        raise Refused("Cet exercice est clôturé.", code="EXERCICE_CLOTURE")
    return year


def mark(ledger_id, year_id, code, *, state, reason="") -> None:
    """Fait, sans objet avec un motif, ou (`state` vide) à reprendre."""
    work, reason = work_of(code), reason.strip()
    with transaction.atomic():
        year = _year(common.lock(ledger_id, active=True), year_id)
        row = InventoryWork.objects.filter(year=year, code=code).first()
        if state == State.NONE and not reason:
            raise Refused("Dites pourquoi ce travail est sans objet.", code="MOTIF_OBLIGATOIRE")
        if state == State.NONE and booked(year).get(code):
            raise Refused(
                f"« {work.label} » a déjà une écriture : ce travail n'est pas sans objet.",
                code="TRAVAIL_COMMENCE",
            )
        before = {"state": row.state if row else "", "reason": row.reason if row else ""}
        if not state:
            if row:
                row.delete()
        else:
            row = row or InventoryWork(year=year, code=code)
            row.state, row.reason = state, reason
            row.save()
        audit.record(
            "fiscal_year.work",
            year,
            before={"work": code, **before},
            after={"work": code, "state": state or "", "reason": reason},
        )
        common.changed()


# Proposition.


def default_account(ledger, prefixes) -> Account | None:
    """Le premier compte ouvert à la saisie parmi ces débuts de numéro, « 4081/408 »."""
    rows = accounts.with_children(Account.objects.filter(ledger=ledger, status="actif"))
    for prefix in prefixes.split("/") if prefixes else ():
        found = rows.filter(number__startswith=prefix, subdivided=False).order_by("number").first()
        if found:
            return found
    return None


def _closing_moment(ledger, year) -> datetime.datetime:
    """La fin du dernier jour, à l'heure de l'organisation : le taux de clôture."""
    zone = Organisation.objects.values_list("timezone", flat=True).get(pk=current().organisation_id)
    return datetime.datetime.combine(
        year.ends_on + DAY, datetime.time(), ZoneInfo(zone)
    ) - datetime.timedelta(microseconds=1)


def _open_items(ledger, year) -> dict:
    """Créances et dettes en devise encore ouvertes : {clé: [valeur, montant d'origine]}."""
    rows = EntryLine.objects.filter(
        Q(account__number__startswith="4") | Q(account__number__startswith="1"),
        entry__ledger=ledger,
        entry__status__in=Entry.BOOKED,
        entry__entry_date__lte=year.ends_on,
    ).exclude(currency="")
    for prefix in SETTLED_IN_KIND:
        rows = rows.exclude(account__number__startswith=prefix)
    found = {}
    for line in matchings.with_left(rows, year.ends_on).select_related("account"):
        key = (line.account, line.head, line.establishment_id, line.currency)
        cell = found.setdefault(key, [ZERO, ZERO])
        cell[0] += line.left
        cell[1] += line.left_original
    return found


def _treasury(ledger, year) -> dict:
    """Banques et caisses tenues en devise."""
    original = Case(
        When(debit=0, then=-F("original_amount")), default=F("original_amount"), output_field=MONEY
    )
    rows = (
        EntryLine.objects.filter(
            account__number__startswith="5",
            entry__ledger=ledger,
            entry__status__in=Entry.BOOKED,
            entry__entry_date__lte=year.ends_on,
        )
        .exclude(currency="")
        .order_by("account__number")
        .values("account_id", "establishment_id", "currency", "account__number")
        .annotate(value=Sum(F("debit") - F("credit")), original=Sum(original))
    )
    known = Account.objects.in_bulk({row["account_id"] for row in rows})
    return {
        (known[row["account_id"]], None, row["establishment_id"], row["currency"]): [
            row["value"],
            row["original"],
        ]
        for row in rows
    }


def conversion(ledger, year) -> dict:
    """Valeur au taux de clôture contre valeur en compte, par tiers ou par banque (10.3)."""
    moment, rates, missing = _closing_moment(ledger, year), {}, []
    rows = []
    for treasury, items in ((False, _open_items(ledger, year)), (True, _treasury(ledger, year))):
        for (account, party, site, currency), (value, original) in items.items():
            if currency not in rates:
                try:
                    rates[currency] = money.rate(currency, ledger.currency, moment)
                except Refused:
                    rates[currency] = None
                    missing.append(currency)
            if rates[currency] is None:
                continue
            closing = money.quantize(original * rates[currency], ledger.currency)
            if gap := closing - value:
                rows.append(
                    {
                        "account": account,
                        "third_party_id": party,
                        "establishment_id": site,
                        "currency": currency,
                        "original": original,
                        "rate": rates[currency],
                        "value": value,
                        "closing": closing,
                        "gap": gap,
                        "treasury": treasury,
                    }
                )
    people = ThirdParty.objects.in_bulk({r["third_party_id"] for r in rows if r["third_party_id"]})
    for row in rows:
        party = people.get(row["third_party_id"])
        row["name"] = party.name if party else row["account"].label
    rows.sort(key=lambda row: (row["treasury"], row["account"].number, row["name"]))
    return {"rows": rows, "missing": sorted(missing)}


def _doubtful(ledger, year, sites) -> list[dict]:
    """Clients dont une part est échue depuis plus de 90 jours, à la clôture."""
    found = matchings.aging(ledger, matchings.CUSTOMERS, on=year.ends_on, sites=sites)
    return [
        {
            "label": row["name"],
            "code": row["code"],
            "amount": row["total"],
            "older": row["older"],
        }
        for row in found["rows"]
        if row["older"] > 0 and row["total"] > 0
    ]


def propose(ledger, year, code, sites) -> dict:
    """Comptes par défaut, et ce que Nodinno sait déjà calculer."""
    work = work_of(code)
    found = {
        "code": code,
        "label": work.label,
        "form": work.form,
        "reverses": work.reverses,
        "debit": default_account(ledger, work.debit),
        "credit": default_account(ledger, work.credit),
        "loss": None,
        "gain": None,
        "bases": [],
        "gaps": [],
        "missing": [],
    }
    if code == "creances_douteuses":
        found["bases"] = _doubtful(ledger, year, sites)
    if code == CONVERSION:
        # Une fois écrits, les écarts ne se proposent plus.
        done = booked(year).get(CONVERSION)
        gaps = {"rows": [], "missing": []} if done else conversion(ledger, year)
        found["gaps"], found["missing"] = gaps["rows"], gaps["missing"]
        # Une banque en devise se constate en résultat ; une créance reste un écart latent.
        found["loss"] = default_account(ledger, "676/67")
        found["gain"] = default_account(ledger, "776/77")
    return found


# Écritures.


def _amount(ledger, year, row) -> tuple[Decimal, str]:
    """(montant, calcul écrit en clair)."""
    currency = ledger.currency
    base = row.get("base")
    if row.get("percent") is not None and base:
        amount = money.quantize(base * row["percent"] / 100, currency)
        return amount, f"{row['percent'].normalize():f} % de {money.quantize(base, currency)}"
    if row.get("starts_on") and row.get("ends_on") and base:
        start, end = row["starts_on"], row["ends_on"]
        if not start <= end:
            raise Refused("La période finit avant de commencer.", code="DATE_INVALIDE")
        after = (end - max(start, year.ends_on + DAY)).days + 1
        if after <= 0:
            raise Refused(
                "Cette période finit avant la clôture : rien n'est constaté d'avance.",
                code="DATE_INVALIDE",
            )
        days = (end - start).days + 1
        amount = money.quantize(base * after / days, currency)
        return amount, f"{after} jours sur {days} de {money.quantize(base, currency)}"
    return row.get("amount") or ZERO, ""


def _content(ledger, year, work, rows, day) -> list[dict]:
    if not 1 <= len(rows) <= MAX_ROWS:
        raise Refused(f"Donnez de 1 à {MAX_ROWS} lignes.", code="ECRITURE_INCOMPLETE")
    lines = []
    for rank, row in enumerate(rows, start=1):
        amount, reckoning = _amount(ledger, year, row)
        if amount <= 0:
            raise Refused(f"Ligne {rank} : indiquez un montant positif.", code="MONTANT_INVALIDE")
        label = " · ".join(part for part in ((row.get("label") or "").strip(), reckoning) if part)
        for side in ("debit", "credit"):
            lines.append(
                {
                    "account_id": row[f"{side}_account_id"],
                    "third_party_id": row.get(f"{side}_party_id"),
                    "establishment_id": row["establishment_id"],
                    "department_id": row.get("department_id"),
                    "label": label[:200],
                    side: amount,
                }
            )
    return lines


def _header(ledger, year, label, reverses, lines) -> dict:
    return {
        "journal_id": documents.journal_for(ledger, Journal.Type.GENERAL).pk,
        "entry_date": year.ends_on,
        "document_date": year.ends_on,
        "label": label,
        "reverses": reverses,
        "inventory": True,
        "lines": lines,
    }


def write(ledger_id, year_id, code, *, rows, label="", reverses=None, reserved=False) -> Entry:
    """Une écriture en brouillard ; elle suit ensuite le circuit de toute saisie."""
    work = work_of(code)
    if work.form == COMPUTED:
        raise Refused("Cette écriture se calcule : elle ne se saisit pas.", code="TRAVAIL_INCONNU")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = _year(ledger, year_id)
        lines = _content(ledger, year, work, rows, year.ends_on)
        entry = entries.create(
            ledger.pk,
            _header(
                ledger,
                year,
                label.strip() or f"{work.label} {year.ends_on.year}",
                work.reverses if reverses is None else reverses,
                lines,
            ),
            reserved=reserved,
            work=code,
        )
    return entry


def _side(gap) -> str:
    return "debit" if gap > 0 else "credit"


def write_conversion(
    ledger_id, year_id, *, department_id=None, debit_id, credit_id, loss_id=None, gain_id=None
) -> list[Entry]:
    """Deux écritures : les écarts latents des tiers, extournés à l'ouverture, et ceux des banques
    et des caisses, portés au résultat (10.3)."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = _year(ledger, year_id)
        if booked(year).get(CONVERSION):
            raise Refused(
                "Les écarts de conversion sont déjà écrits : supprimez ou corrigez d'abord ces "
                "écritures.",
                code="TRAVAIL_COMMENCE",
            )
        found = conversion(ledger, year)
        if found["missing"]:
            raise Refused(
                f"Aucun taux de clôture pour {', '.join(found['missing'])} : saisissez-le d'abord.",
                code="TAUX_CHANGE_ABSENT",
            )
        if not found["rows"]:
            raise Refused("Aucun écart de conversion à constater.", code="RIEN_A_CONSTATER")
        made = []
        for treasury, less, more, name in (
            (False, debit_id, credit_id, "Écarts de conversion"),
            (True, loss_id, gain_id, "Écarts de change de trésorerie"),
        ):
            lines = []
            for row in found["rows"]:
                if row["treasury"] != treasury:
                    continue
                gap, account = row["gap"], row["account"]
                other = more if gap > 0 else less
                if other is None:
                    raise Refused(
                        "Choisissez les comptes de perte et de gain de change.",
                        code="COMPTE_OBLIGATOIRE",
                    )
                shared = {
                    "establishment_id": row["establishment_id"],
                    "label": f"{row['original'].normalize():f} {row['currency']} au taux de "
                    f"{row['rate'].normalize():f}",
                }
                line = {
                    **shared,
                    "account_id": account.pk,
                    "third_party_id": row["third_party_id"],
                    _side(gap): abs(gap),
                }
                if treasury or account.currency:
                    line |= {
                        "currency": row["currency"],
                        "original_amount": ZERO,
                        "rate": row["rate"],
                        "rate_date": year.ends_on,
                    }
                lines.append(line)
                lines.append(
                    {
                        **shared,
                        "account_id": other,
                        "department_id": department_id,
                        _side(-gap): abs(gap),
                    }
                )
            if lines:
                label = f"{name} {year.ends_on.year}"
                made.append(
                    entries.create(
                        ledger.pk,
                        _header(ledger, year, label, not treasury, lines),
                        reserved=True,
                        work=CONVERSION,
                    )
                )
    return made


def remaining(year) -> list[str]:
    """Travaux sans réponse."""
    done = set(InventoryWork.objects.filter(year=year).values_list("code", flat=True))
    return [work.label for work in WORKS.values() if work.code not in done]


def period_of(year) -> Period:
    return year.periods.get(kind=Period.Kind.INVENTORY)

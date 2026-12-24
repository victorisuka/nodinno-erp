"""À-nouveaux : ce que l'exercice suivant reprend du bilan de clôture (12.3, décision 0078).

Les comptes de bilan se cumulent d'un exercice à l'autre : l'ouverture égale la clôture sans rien
écrire. Une écriture d'à-nouveaux compterait donc chaque solde deux fois. Tant que l'exercice est
ouvert, les à-nouveaux se calculent ; à sa clôture, ils sont figés et comparés à la balance.
"""

from decimal import Decimal

from django.db.models import Case, DecimalField, F, Q, Sum, When, prefetch_related_objects

from apps.core.errors_identity import Refused

from ..models import Entry, EntryLine, FiscalYear, OpeningLine
from . import matchings, reports
from .reports import BOOKED, RESULT, ZERO

RESULT_ACCOUNT = ("13", "Résultat de l'exercice, pas encore soldé")
MONEY = DecimalField(max_digits=24, decimal_places=4)
ORIGINAL = Case(
    When(debit=0, then=-F("original_amount")), default=F("original_amount"), output_field=MONEY
)


def _booked(ledger, year, sites):
    return reports.lines(ledger, sites).filter(BOOKED, entry__entry_date__lte=year.ends_on)


def _by_line() -> Q:
    """Comptes repris ligne ouverte par ligne ouverte : les tiers, dont les lignes se lettrent."""
    return Q(third_party__isnull=False) & matchings.followed()


def _totals(rows) -> list[dict]:
    """Un solde par compte, établissement et devise ; par tiers aussi s'il y en a un."""
    keys = ("account_id", "establishment_id", "currency")
    found = (
        rows.order_by("account__number", "establishment_id", "currency")
        .annotate(party=matchings.HEAD)
        .values(*keys, "party", number=F("account__number"))
        .annotate(amount=Sum(F("debit") - F("credit")), original=Sum(ORIGINAL))
    )
    return [
        {
            "number": row["number"],
            "account_id": row["account_id"],
            "third_party_id": row["party"],
            "establishment_id": row["establishment_id"],
            "source_id": None,
            "amount": row["amount"],
            "currency": row["currency"],
            "original_amount": row["original"] if row["currency"] else None,
        }
        for row in found
        if row["amount"] or row["original"]
    ]


def compute(ledger, year, sites) -> list[dict]:
    """Les soldes de clôture des comptes de bilan, dans l'ordre du plan."""
    rows = _booked(ledger, year, sites).exclude(RESULT)
    found = _totals(rows.exclude(_by_line()))
    lines = matchings.with_left(rows.filter(_by_line()), year.ends_on).exclude(left=0)
    for line in lines.select_related("account").order_by("entry__entry_date", "position"):
        found.append(
            {
                "number": line.account.number,
                "account_id": line.account_id,
                "third_party_id": line.head,
                "establishment_id": line.establishment_id,
                "source_id": line.pk,
                "amount": line.left,
                "currency": line.currency,
                "original_amount": line.left_original if line.currency else None,
            }
        )
    return sorted(found, key=lambda row: (row["number"], str(row["third_party_id"] or "")))


def unsettled(ledger, year, sites) -> Decimal:
    """Résultat pas encore soldé, au crédit : nul une fois l'exercice clôturé."""
    rows = _booked(ledger, year, sites).filter(RESULT)
    return rows.aggregate(net=Sum(F("credit") - F("debit")))["net"] or ZERO


def _check(ledger, year, sites, found) -> None:
    """RG-CLA-01 : compte par compte et tiers par tiers, l'ouverture égale la clôture."""

    def add(target, key, amount):
        target[key] = target.get(key, ZERO) + amount

    ours, parties = {}, {}
    for row in found:
        add(ours, row["account_id"], row["amount"])
        if row["third_party_id"]:
            add(parties, (row["account_id"], row["third_party_id"]), row["amount"])
    options = {"start": year.starts_on, "end": year.ends_on, "sites": sites, "settled": True}
    for mine, auxiliary in ((ours, False), (parties, True)):
        theirs = {}
        for row in reports.balance(ledger, auxiliary=auxiliary, **options)["rows"]:
            key = (row["account_id"], row["third_party_id"]) if auxiliary else row["account_id"]
            add(theirs, key, row["closing_debit"] - row["closing_credit"])
        if {k: v for k, v in mine.items() if v} != {k: v for k, v in theirs.items() if v}:
            raise Refused(
                "Les à-nouveaux ne retrouvent pas la balance de clôture : la clôture est annulée.",
                code="BALANCE_INCOHERENTE",
            )


def freeze(ledger, year, sites) -> dict:
    """À-nouveaux définitifs. L'exercice est encore ouvert ; ses charges sont déjà soldées."""
    found = compute(ledger, year, sites)
    _check(ledger, year, sites, found)
    OpeningLine.objects.bulk_create(
        (
            OpeningLine(
                organisation_id=ledger.organisation_id,
                year=year,
                position=position,
                account_id=row["account_id"],
                third_party_id=row["third_party_id"],
                establishment_id=row["establishment_id"],
                source_id=row["source_id"],
                debit=max(row["amount"], ZERO),
                credit=max(-row["amount"], ZERO),
                currency=row["currency"],
                original_amount=row["original_amount"],
            )
            for position, row in enumerate(found, start=1)
        ),
        batch_size=500,
    )
    return {
        "lines": len(found),
        "debit": str(sum((max(row["amount"], ZERO) for row in found), ZERO)),
    }


def _shown(ledger, year, sites) -> list[OpeningLine]:
    """Les lignes à montrer, figées ou calculées, sous la même forme."""
    if year.status == FiscalYear.Status.CLOSED:
        rows = list(
            OpeningLine.objects.filter(year=year, establishment_id__in=sites).select_related(
                "account", "third_party", "establishment", "source__entry"
            )
        )
        return rows
    found = [
        OpeningLine(
            position=position,
            account_id=row["account_id"],
            third_party_id=row["third_party_id"],
            establishment_id=row["establishment_id"],
            source_id=row["source_id"],
            debit=max(row["amount"], ZERO),
            credit=max(-row["amount"], ZERO),
            currency=row["currency"],
            original_amount=row["original_amount"],
        )
        for position, row in enumerate(compute(ledger, year, sites), start=1)
    ]
    prefetch_related_objects(found, "account", "third_party", "establishment", "source__entry")
    return found


def show(ledger, year, sites) -> dict:
    """Par compte : le solde repris, et combien de lignes le détaillent."""
    accounts = {}
    for line in _shown(ledger, year, sites):
        row = accounts.setdefault(
            line.account_id,
            {
                "account_id": line.account_id,
                "number": line.account.number,
                "label": line.account.label,
                "amount": ZERO,
                "parties": set(),
                "lines": 0,
            },
        )
        row["amount"] += line.debit - line.credit
        row["lines"] += 1
        if line.third_party_id:
            row["parties"].add(line.third_party_id)
    rows = list(accounts.values())
    if net := unsettled(ledger, year, sites):
        number, label = RESULT_ACCOUNT
        rows.append(
            {
                "account_id": None,
                "number": number,
                "label": label,
                "amount": -net,
                "parties": (),
                "lines": 0,
            }
        )
    for row in rows:
        row["parties"] = len(row["parties"])
        row["debit"], row["credit"] = max(row["amount"], ZERO), max(-row["amount"], ZERO)
    rows = [row for row in rows if row["amount"]]
    rows.sort(key=lambda row: row["number"])
    return {
        "definitive": year.status == FiscalYear.Status.CLOSED,
        "rows": rows,
        "debit": sum((row["debit"] for row in rows), ZERO),
        "credit": sum((row["credit"] for row in rows), ZERO),
    }


def _day(value) -> str:
    return f"{value:%d/%m/%Y}" if value else ""


def detail(ledger, closed, sites, unit):
    """Une ligne par solde ou par pièce encore ouverte, sous les titres de `reports.HEAD`."""
    for line in _shown(ledger, closed, sites):
        entry = line.source.entry if line.source_id else None
        party = line.third_party
        yield (
            line.account.number, line.account.label, party.code if party else "",
            party.name if party else "", line.establishment.name,
            _day(entry and entry.document_date), entry.document_number if entry else "",
            _day(line.source.due_on) if line.source_id else "", line.debit.quantize(unit),
            line.credit.quantize(unit), line.currency, line.original_amount,
        )  # fmt: skip
    if net := unsettled(ledger, closed, sites):
        number, label = RESULT_ACCOUNT
        yield (
            number, label, "", "", "", "", "", "", max(-net, ZERO).quantize(unit),
            max(net, ZERO).quantize(unit), "", None,
        )  # fmt: skip


def rows(ledger, year, sites, unit):
    """Ce que cet exercice a repris du précédent ; rien pour le premier tenu ici."""
    before = FiscalYear.objects.filter(ledger=ledger, ends_on__lt=year.starts_on)
    before = before.order_by("-ends_on").first()
    return detail(ledger, before, sites, unit) if before else iter(())


def settled_result(year) -> list[dict]:
    """Le résultat soldé par la clôture, par établissement ; positif : un bénéfice."""
    found = (
        EntryLine.objects.filter(
            entry__year=year,
            entry__origin=Entry.Origin.CLOSING,
            account__nature="bilan",
        )
        .values("account_id", "establishment_id")
        .annotate(amount=Sum(F("credit") - F("debit")))
        .order_by("establishment_id")
    )
    return [dict(row) for row in found]

"""Déclaration préparatoire de taxe (sections 10.1 et 10.4).

Elle réunit les lignes de taxe validées qui ne figurent dans aucune déclaration arrêtée : une
pièce oubliée passe donc d'elle-même dans la suivante, avec sa date d'origine. Elle ne se dépose
pas ici, et aucun taux n'y est saisi : ils viennent des pièces.
"""

import calendar
import datetime
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.services import money, taxes

from ..models import Entry, EntryLine, FiscalYear, TaxReturn, TaxReturnLine
from . import chain, common, documents, entries, integration, ledgers, periods, posting

Status, Block = TaxReturn.Status, TaxReturnLine.Block
ZERO = Decimal(0)
DAY = datetime.timedelta(days=1)
TURNOVER = "70"
# (préfixe du compte, exceptions). 4435 et 4455 attendent leur facture : la taxe n'y est pas due.
COLLECTED, DEDUCTIBLE = ("443", "4435"), ("445", "4455")
OTHERS = "447"
WAITING = ("4435", "4455")


def _under(prefix, but=None) -> Q:
    found = Q(account__number__startswith=prefix)
    return found & ~Q(account__number__startswith=but) if but else found


BLOCKS = {
    Block.COLLECTED: _under(*COLLECTED),
    Block.DEDUCTIBLE: _under(*DEDUCTIBLE),
    # Taxe de séjour, retenues : ce qui est dû ; le débit est leur paiement.
    Block.OTHER: _under(OTHERS) & ~Q(credit=0),
}


def _signed(block):
    return F("debit") - F("credit") if block == Block.DEDUCTIBLE else F("credit") - F("debit")


def _booked(ledger, until):
    return EntryLine.objects.filter(
        entry__ledger=ledger, entry__status__in=Entry.BOOKED, entry__entry_date__lte=until
    )


def lines(row, block):
    """Lignes de ce bloc ; pour une déclaration arrêtée, celles qu'elle a gardées."""
    if row.status == Status.CLOSED:
        found = EntryLine.objects.filter(
            tax_return_lines__tax_return=row, tax_return_lines__block=block
        )
    else:
        # L'écriture de centralisation solde ces comptes : elle n'est pas une taxe.
        found = _booked(row.ledger, row.ends_on).filter(
            BLOCKS[block], tax_return_lines=None, entry__tax_returns=None
        )
    return found.annotate(value=_signed(block))


# Préparer.


def _month_end(day) -> datetime.date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def next_start(ledger) -> datetime.date | None:
    """La suite de la dernière déclaration ; sinon le premier mois tenu ici."""
    last = TaxReturn.objects.filter(ledger=ledger).order_by("-starts_on").first()
    if last:
        return last.ends_on + DAY
    first = FiscalYear.objects.filter(ledger=ledger).order_by("starts_on").first()
    return first and first.kept_from.replace(day=1)


def prepare(ledger_id, *, ends_on, starts_on=None) -> TaxReturn:
    """Un mois ou plusieurs, à la suite de la précédente. `starts_on` : pour la première."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        rows = TaxReturn.objects.filter(ledger=ledger)
        if rows.filter(status=Status.PREPARED).exists():
            raise Refused(
                "Arrêtez d'abord la déclaration en préparation.", code="DECLARATION_EN_COURS"
            )
        expected = next_start(ledger)
        if rows.exists() or starts_on is None:
            if starts_on not in (None, expected):
                raise Refused(
                    f"La déclaration suivante commence le {expected:%d/%m/%Y}.",
                    code="PERIODE_INVALIDE",
                )
            starts_on = expected
        if starts_on.day != 1 or ends_on != _month_end(ends_on) or ends_on <= starts_on:
            raise Refused(
                "Une déclaration couvre un ou plusieurs mois entiers.", code="PERIODE_INVALIDE"
            )
        if ends_on >= periods.today():
            raise Refused("Cette période n'est pas terminée.", code="PERIODE_EN_COURS")
        row = TaxReturn(ledger=ledger, starts_on=starts_on, ends_on=ends_on)
        row.save()
        audit.record("tax_return.prepare", row, after=_period(row))
        common.changed()
    return row


def _period(row) -> dict:
    return {"starts_on": row.starts_on.isoformat(), "ends_on": row.ends_on.isoformat()}


def remove(ledger_id, return_id) -> None:
    with transaction.atomic():
        row = _locked(common.lock(ledger_id), return_id)
        audit.record("tax_return.delete", row, before=_period(row))
        row.delete()
        common.changed()


def _locked(ledger, return_id, expected_version=None) -> TaxReturn:
    row = TaxReturn.objects.select_for_update(of=("self",)).get(pk=return_id, ledger=ledger)
    if expected_version is not None:
        common.check_version(row, expected_version)
    if row.status == Status.CLOSED:  # RG-FIS-01
        raise Refused(
            "Une déclaration arrêtée ne se modifie pas : un oubli passe dans la suivante.",
            code="DECLARATION_ARRETEE",
        )
    row.ledger = ledger
    return row


# Montants.


def figures(row) -> dict:
    """Montants de la déclaration ; ceux d'une déclaration arrêtée sont gardés tels quels."""
    if row.status == Status.CLOSED:
        return _thawed(row.figures)
    blocks = {block: _block(row, block) for block in Block.values}
    carried = _carried(row.ledger, row.ends_on)
    totals = {block: sum((item["amount"] for item in rows), ZERO) for block, rows in blocks.items()}
    due = totals[Block.COLLECTED] - totals[Block.DEDUCTIBLE] - carried
    pending = _booked(row.ledger, row.ends_on)
    return {
        "blocks": blocks,
        "collected": totals[Block.COLLECTED],
        "deductible": totals[Block.DEDUCTIBLE],
        "other": totals[Block.OTHER],
        "carried": carried,
        "due": due,
        "waiting": [
            {
                "account_number": prefix,
                "amount": abs(common.balance(pending.filter(_under(prefix)))),
            }
            for prefix in WAITING
        ],
        "checks": _checks(row, blocks[Block.COLLECTED]),
        "drafts": Entry.objects.filter(
            ledger=row.ledger,
            status__in=Entry.DRAFTS,
            entry_date__lte=row.ends_on,
            lines__account__number__startswith="44",
        )
        .distinct()
        .count(),
    }


def _block(row, block) -> list[dict]:
    """Par compte, taxe et taux. Une ligne saisie à la main n'a ni taux ni base."""
    found = lines(row, block)
    keys = {"account_number": F("account__number"), "account_label": F("account__label")}
    amounts = {}

    def cell(number, label, code, rate):
        return amounts.setdefault(
            (number, code, rate),
            {
                "account_number": number,
                "account_label": label,
                "code": code,
                "rate": rate,
                "base": None,
                "amount": ZERO,
            },
        )

    # Le sens d'une part est celui de sa ligne : une taxe annulée au débit se retranche.
    side = Q(debit=0) if block != Block.DEDUCTIBLE else Q(credit=0)
    whole = defaultdict(Decimal)
    for item in found.order_by().values(**keys).annotate(total=Sum("value")):
        whole[item["account_number"], item["account_label"]] += item["total"]
    for sign, part in ((1, found.filter(side)), (-1, found.exclude(side))):
        rows = (
            part.filter(taxes__isnull=False)
            .order_by()
            .values(**keys, code=F("taxes__code"), tax_rate=F("taxes__rate"))
            .annotate(base=Sum("taxes__base"), total=Sum("taxes__amount"))
        )
        for item in rows:
            target = cell(
                item["account_number"], item["account_label"], item["code"], item["tax_rate"]
            )
            target["amount"] += sign * item["total"]
            if item["base"] is not None:
                target["base"] = (target["base"] or ZERO) + sign * item["base"]
    for (number, label), total in whole.items():
        known = sum((v["amount"] for (n, _, _), v in amounts.items() if n == number), ZERO)
        if rest := total - known:
            cell(number, label, "", None)["amount"] += rest
    return [amounts[key] for key in sorted(amounts, key=lambda k: (k[0], k[1], k[2] or ZERO))]


def _credit_rows(ledger):
    """Lignes du compte de crédit à reporter, choisi par la règle publiée."""
    accounts = {
        line.account_id
        for version in posting.Rules(ledger).by_kind["tax_credit"]
        for line in version.lines.all()
        if line.account_id
    }
    return EntryLine.objects.filter(
        entry__ledger=ledger, entry__status__in=Entry.BOOKED, account__in=accounts
    )


def _carried(ledger, until) -> Decimal:
    """Crédit de taxe reporté, d'une déclaration d'avant ou de la balance d'ouverture."""
    return common.balance(_credit_rows(ledger))


def _checks(row, collected) -> dict:
    """Deux recoupements (10.1) : la taxe comptée contre celle des pièces du Socle, et la base
    déclarée contre le chiffre d'affaires."""
    ledger = row.ledger
    codes = {item["code"] for item in collected if item["code"]}
    sites = [place.pk for place in ledgers.covered(ledger.legal_entity_id)]
    start = max(row.starts_on, documents.kept_from(ledger))
    socle, pieces = defaultdict(Decimal), defaultdict(int)
    for item in taxes.issued(sites, start, row.ends_on):
        value = integration.Value(
            item["total"],
            item["currency"],
            item["main_currency"],
            item["exchange_rate"],
            integration._end_of(item["day"]),
        )
        socle[item["code"]] += value.amount * value.rate(ledger.currency)
        pieces[item["code"]] += item["pieces"]
    counted = defaultdict(Decimal)
    # Ce que les factures de la période ont compté, dans cette déclaration ou dans une autre.
    booked = _booked(ledger, datetime.date.max).filter(
        BLOCKS[Block.COLLECTED],
        entry__documents__kind__in=("invoice.issued", "credit_note.issued"),
        entry__document_date__range=(start, row.ends_on),
    )
    for item in (
        EntryLine.objects.filter(pk__in=booked.values("pk"))
        .filter(taxes__isnull=False)
        .order_by()
        .values(code=F("taxes__code"))
        .annotate(
            plus=Sum("taxes__amount", filter=Q(debit=0)),
            minus=Sum("taxes__amount", filter=Q(credit=0)),
        )
    ):
        counted[item["code"]] += (item["plus"] or ZERO) - (item["minus"] or ZERO)
    unit = Decimal(1).scaleb(-money.currency(ledger.currency).decimals)
    found = []
    for code in sorted(codes | set(counted)):
        expected = money.quantize(socle[code], ledger.currency)
        gap = counted[code] - expected
        found.append(
            {
                "code": code,
                "booked": counted[code],
                "issued": expected,
                "gap": gap,
                # Chaque pièce s'arrondit pour elle-même, une fois par famille de vente.
                "agrees": abs(gap) <= unit * max(pieces[code], 1) * 5,
            }
        )
    turnover = -common.balance(
        _booked(ledger, row.ends_on).filter(
            account__number__startswith=TURNOVER, entry__entry_date__gte=row.starts_on
        )
    )
    base = sum((item["base"] or ZERO for item in collected), ZERO)
    return {
        "taxes": found,
        "base": base,
        "turnover": turnover,
        "base_gap": turnover - base,
    }


def _frozen(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _frozen(item) for key, item in value.items()}
    return [_frozen(item) for item in value] if isinstance(value, list) else value


AMOUNTS = ("amount", "base", "rate", "collected", "deductible", "other", "carried", "due",
           "booked", "issued", "gap", "turnover", "base_gap")  # fmt: skip


def _thawed(value, name=""):
    if isinstance(value, dict):
        return {key: _thawed(item, key) for key, item in value.items()}
    if isinstance(value, list):
        return [_thawed(item) for item in value]
    return Decimal(value) if name in AMOUNTS and value is not None else value


# Arrêter.


def close(ledger_id, return_id, *, expected_version, note="") -> TaxReturn:
    """Fige les lignes et passe l'écriture de centralisation, validée aussitôt."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        row = _locked(ledger, return_id, expected_version)
        found = figures(row)
        if found["drafts"]:
            raise Refused(
                f"{found['drafts']} écriture(s) de taxe de cette période reste(nt) à valider.",
                code="ECRITURES_A_VALIDER",
            )
        apart = [check["code"] for check in found["checks"]["taxes"] if not check["agrees"]]
        if apart and not note.strip():
            raise Refused(
                f"La taxe comptée n'est pas celle des pièces ({', '.join(apart)}) : expliquez "
                "l'écart.",
                code="JUSTIFICATION_OBLIGATOIRE",
            )
        kept = {block: list(lines(row, block)) for block in Block.values}
        row.entry = _centralise(ledger, row, kept, found["due"])
        user_id = current().user_id
        TaxReturnLine.objects.bulk_create(
            [
                TaxReturnLine(
                    organisation_id=row.organisation_id,
                    created_by_id=user_id,
                    updated_by_id=user_id,
                    tax_return=row,
                    line=line,
                    block=block,
                )
                for block, rows in kept.items()
                for line in rows
            ],
            batch_size=500,
        )
        row.figures, row.due, row.note = _frozen(found), found["due"], note.strip()[:500]
        row.status = Status.CLOSED
        row.closed_at, row.closed_by_id = timezone.now(), user_id
        row.version += 1
        row.save()
        audit.record(
            "tax_return.close",
            row,
            after={
                **_period(row),
                "due": str(row.due),
                "lines": sum(len(rows) for rows in kept.values()),
                "entry": chain.name(row.entry) if row.entry else "",
            },
        )
        common.changed()
    return row


def _centralise(ledger, row, kept, due) -> Entry | None:
    """Solde les comptes de taxe et le crédit reporté vers la taxe due, ou vers un nouveau crédit.
    Chaque établissement s'équilibre (RG-ECR-05)."""
    moved = defaultdict(Decimal)  # {(établissement, compte, tiers): débit moins crédit}
    for block in (Block.COLLECTED, Block.DEDUCTIBLE):
        for line in kept[block]:
            key = (line.establishment_id, line.account_id, line.third_party_id)
            moved[key] += line.debit - line.credit
    for item in (
        _credit_rows(ledger)
        .order_by()
        .values("establishment_id", "account_id", "third_party_id")
        .annotate(total=Sum(F("debit") - F("credit")))
    ):
        key = (item["establishment_id"], item["account_id"], item["third_party_id"])
        moved[key] += item["total"]
    moved = {key: value for key, value in moved.items() if value}
    if not moved:
        return None
    rules = posting.Rules(ledger)
    rows, rest = [], defaultdict(Decimal)

    def add(site, account_id, party_id, value):
        if value:
            rows.append(
                {
                    "establishment_id": site,
                    "account_id": account_id,
                    "third_party_id": party_id,
                    "debit" if value > 0 else "credit": abs(value),
                }
            )

    for (site, account_id, party_id), value in sorted(moved.items(), key=str):
        add(site, account_id, party_id, -value)
        rest[site] += value
    # Toute la société doit, ou toute la société a un crédit : un seul compte pour les deux sens.
    kind = "tax_due" if due > 0 else "tax_credit"
    for site, value in sorted(rest.items(), key=str):
        if value:
            rule = rules.find(kind, row.ends_on, site).lines.all()[0]
            add(site, posting.account_of(rule).pk, rule.third_party_id, value)
    return entries.post(
        ledger,
        journal=documents.journal_for(ledger, integration.GENERAL),
        day=row.ends_on,
        label=f"Déclaration de taxe du {row.starts_on:%d/%m/%Y} au {row.ends_on:%d/%m/%Y}",
        number="",
        rows=rows,
        book=True,
    )


def before_correction(entry) -> None:
    if TaxReturn.objects.filter(entry=entry).exists():
        raise Refused(
            "Cette écriture centralise une déclaration arrêtée : un oubli passe dans la suivante.",
            code="DECLARATION_ARRETEE",
        )

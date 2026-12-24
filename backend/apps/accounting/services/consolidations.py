"""Consolidation de gestion : plusieurs sociétés, une devise (section 13.4, EF-ACC-12).

Sans valeur légale. Les bilans se convertissent au taux de clôture, les résultats au taux moyen,
et l'écart se montre à part. La table de correspondance est celle de la société qui la tient.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, spreadsheet
from apps.socle.services import money

from ..models import (
    Consolidation,
    ConsolidationMember,
    Elimination,
    Entry,
    EntryLine,
    GroupParty,
    Ledger,
    ThirdParty,
)
from . import analytics, common, hotel_results, reports, seals, statement_tables, statements
from .statement_tables import ASSETS, INCOME, LIABILITIES

ZERO = Decimal(0)
Kind = Elimination.Kind
STATEMENTS = (ASSETS, LIABILITIES, INCOME)
RESULTS = ("income", "gross", "after", "below", "net")


# Tiers du groupe.


def link(ledger_id, *, third_party_id, other_id) -> GroupParty:
    """Ce tiers est une autre société de l'organisation."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        party = ThirdParty.objects.get(pk=third_party_id, ledger=ledger)
        other = Ledger.objects.filter(pk=other_id, status=Ledger.Status.ACTIVE).first()
        if other is None or other.pk == ledger.pk:
            raise Refused(
                "Choisissez une autre société de l'organisation.", code="SOCIETE_INVALIDE"
            )
        if party.merged_into_id:
            raise Refused(
                "Ce tiers est fusionné : choisissez celui qui reste.", code="TIERS_FUSIONNE"
            )
        row = GroupParty(third_party=party, ledger=other)
        common.save(row, "Ce tiers désigne déjà une société du groupe.")
        audit.record("consolidation.link", party, after={"company": str(other)})
        common.changed()
    return row


def unlink(ledger_id, link_id) -> None:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        row = GroupParty.objects.get(pk=link_id, third_party__ledger=ledger)
        audit.record("consolidation.unlink", row.third_party, before={"company": str(row.ledger)})
        row.delete()
        common.changed()


# Fiches.


def save(
    ledger_id,
    *,
    label,
    starts_on,
    ends_on,
    currency,
    member_ids,
    consolidation_id=None,
    expected_version=None,
) -> Consolidation:
    """Changer les sociétés, les dates ou la devise efface les éliminations : elles ne valent que
    pour ce qui a été examiné."""
    label, members = label.strip(), set(member_ids)
    if not label:
        raise Refused("Donnez un nom à la consolidation.", code="NOM_OBLIGATOIRE")
    if ends_on <= starts_on:
        raise Refused("La date de fin précède la date de début.", code="DATE_INVALIDE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        known = set(
            Ledger.objects.filter(pk__in=members, status=Ledger.Status.ACTIVE).values_list(
                "pk", flat=True
            )
        )
        if known != members or ledger.pk not in members or len(members) < 2:
            raise Refused(
                "Choisissez au moins deux sociétés au dossier actif, dont celle-ci.",
                code="SOCIETE_INVALIDE",
            )
        values = {
            "label": label,
            "starts_on": starts_on,
            "ends_on": ends_on,
            "currency": money.currency(currency).code,
        }
        if consolidation_id:
            row = Consolidation.objects.select_for_update().get(pk=consolidation_id, ledger=ledger)
            common.check_version(row, expected_version)
            old = set(row.members.values_list("ledger", flat=True))
            before = {name: getattr(row, name) for name in values}
            if old != members or any(before[n] != values[n] for n in values if n != "label"):
                row.eliminations.all().delete()
            for name, value in values.items():
                setattr(row, name, value)
            row.version += 1
        else:
            row, old = Consolidation(ledger=ledger, **values), set()
        common.save(row, "Une consolidation porte déjà ce nom.")
        row.members.filter(ledger__in=old - members).delete()
        for pk in members - old:
            ConsolidationMember(consolidation=row, ledger_id=pk).save()
        audit.record("consolidation.save", row, after={"label": label, "companies": len(members)})
        common.changed()
    return row


def remove(ledger_id, consolidation_id) -> None:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        row = Consolidation.objects.select_for_update().get(pk=consolidation_id, ledger=ledger)
        audit.record("consolidation.delete", row, before={"label": row.label})
        row.eliminations.all().delete()
        row.members.all().delete()
        row.delete()
        common.changed()


def companies(row) -> list[Ledger]:
    """La société qui tient la consolidation d'abord, puis les autres par nom."""
    found = Ledger.objects.filter(
        pk__in=row.members.values_list("ledger", flat=True)
    ).select_related("legal_entity")
    return sorted(found, key=lambda m: (m.pk != row.ledger_id, m.legal_entity.legal_name))


# Taux.


def rates(row, member) -> dict:
    """Taux de clôture et taux moyen ; un taux absent se signale, il ne s'estime pas."""
    after = row.ends_on + datetime.timedelta(days=1)
    evening = datetime.datetime.combine(
        after, datetime.time.min, timezone.get_current_timezone()
    ) - datetime.timedelta(microseconds=1)
    try:
        return {
            "closing": money.rate(member.currency, row.currency, evening),
            "average": money.average(member.currency, row.currency, row.starts_on, row.ends_on),
        }
    except Refused as error:
        raise Refused(
            f"{member.legal_entity.legal_name} : {error}", code=error.detail.code
        ) from None


# Montants d'une société.


def _figures(row, member, applied) -> dict:
    """Soldes de bilan et de résultat, convertis ; et l'écart de conversion."""
    try:
        reports.year_of(member, row.starts_on, row.ends_on)
    except Refused as error:
        raise Refused(
            f"{member.legal_entity.legal_name} : {error}", code=error.detail.code
        ) from None
    sites = seals.everywhere(member)
    balance, result = statements.trial(member, start=row.starts_on, end=row.ends_on, sites=sites)
    net = sum((line["amount"] for line in result), ZERO)

    def turned(lines, rate):
        return [{**line, "account_id": None, "amount": line["amount"] * rate} for line in lines]

    closing, average = applied["closing"], applied["average"]
    if net:  # Le résultat de la période entre au bilan au même taux qu'au compte de résultat.
        number, label = statements.CURRENT
        own = {"account_id": None, "number": number, "label": label, "amount": net * average}
    totals = hotel_results.totals_of(member, row.starts_on, row.ends_on, sites)
    return {
        "balance": turned(balance, closing) + ([own] if net else []),
        "result": turned(result, average),
        "conversion": net * (average - closing) + ZERO,  # Jamais « -0 ».
        "hotel": {key: totals[key] * average for key in RESULTS},
    }


# Opérations réciproques.


def _party_lines(member, other):
    """Lignes de cette société envers l'autre."""
    parties = GroupParty.objects.filter(ledger=other, third_party__ledger=member)
    return (
        EntryLine.objects.filter(entry__ledger=member, entry__status__in=Entry.BOOKED)
        .annotate(head=Coalesce("third_party__merged_into_id", "third_party_id"))
        .filter(head__in=parties.values("third_party"))
    )


def _by_account(lines) -> list[dict]:
    rows = (
        lines.values("account__number", "account__label")
        .annotate(amount=Sum(F("debit") - F("credit")))
        .order_by("account__number")
    )
    return [
        {
            "number": row["account__number"],
            "label": row["account__label"],
            "amount": row["amount"],
        }
        for row in rows
        if row["amount"]
    ]


def _open(member, other, until) -> list[dict]:
    """Ce qui reste entre elles à la date, débits positifs."""
    lines = _party_lines(member, other).filter(entry__entry_date__lte=until)
    return _by_account(lines)


def _exchanged(member, other, start, end) -> list[dict]:
    """Produits et charges des écritures passées avec l'autre société, et elle seule."""
    entries = _party_lines(member, other).filter(entry__entry_date__range=(start, end))
    ids = set(entries.values_list("entry", flat=True))
    mixed = (
        EntryLine.objects.filter(entry__in=ids, third_party__isnull=False)
        .annotate(head=Coalesce("third_party__merged_into_id", "third_party_id"))
        .exclude(
            head__in=GroupParty.objects.filter(ledger=other, third_party__ledger=member).values(
                "third_party"
            )
        )
        .values_list("entry", flat=True)
    )
    lines = EntryLine.objects.filter(reports.RESULT & ~reports.SETTLING, entry__in=ids - set(mixed))
    return _by_account(lines)


def _part(member, rows, total, wanted, unit) -> list[dict]:
    """Ce que chaque compte perd, à concurrence du montant commun."""
    shares = analytics.spread(wanted, [row["amount"] for row in rows], unit)
    sign = 1 if total > 0 else -1
    return [
        {
            "ledger_id": str(member.pk),
            "number": row["number"],
            "label": row["label"],
            "amount": str(-sign * share),
        }
        for row, share in zip(rows, shares, strict=True)
        if share
    ]


def proposals(row, members=None, applied=None) -> list[dict]:
    """Paires de sociétés qui se citent l'une l'autre : le plus petit des deux montants s'élimine,
    l'écart reste visible."""
    members = members or companies(row)
    applied = applied or {member.pk: rates(row, member) for member in members}
    unit = Decimal(1).scaleb(-money.currency(row.currency).decimals)
    known = {}
    for party in GroupParty.objects.filter(ledger__in=members, third_party__ledger__in=members):
        known.setdefault((party.third_party.ledger_id, party.ledger_id), True)
    found = []
    for creditor in members:
        for debtor in members:
            if creditor.pk == debtor.pk or (creditor.pk, debtor.pk) not in known:
                continue
            for kind, rate in ((Kind.BALANCES, "closing"), (Kind.RESULT, "average")):
                if kind == Kind.BALANCES:
                    mine = [r for r in _open(creditor, debtor, row.ends_on) if r["amount"] > 0]
                    theirs = [r for r in _open(debtor, creditor, row.ends_on) if r["amount"] < 0]
                else:
                    dates = (row.starts_on, row.ends_on)
                    mine = [r for r in _exchanged(creditor, debtor, *dates) if r["amount"] < 0]
                    theirs = [r for r in _exchanged(debtor, creditor, *dates) if r["amount"] > 0]
                left = sum((r["amount"] for r in mine), ZERO)
                right = sum((r["amount"] for r in theirs), ZERO)
                if not left and not right:
                    continue
                own = abs(left * applied[creditor.pk][rate]).quantize(unit)
                other = abs(right * applied[debtor.pk][rate]).quantize(unit)
                amount = min(own, other)
                parts = []
                if amount:
                    parts = [
                        *_part(creditor, mine, left, amount, unit),
                        *_part(debtor, theirs, right, amount, unit),
                    ]
                found.append(
                    {
                        "kind": kind,
                        "creditor": creditor,
                        "debtor": debtor,
                        "creditor_amount": own,
                        "debtor_amount": other,
                        "amount": amount,
                        "gap": own - other,
                        "parts": parts,
                    }
                )
    return found


def eliminate(
    ledger_id, consolidation_id, *, kind, creditor_id, debtor_id, reason=""
) -> Elimination:
    """Le comptable confirme une proposition, telle qu'elle est au moment où il la confirme."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        row = Consolidation.objects.select_for_update().get(pk=consolidation_id, ledger=ledger)
        match = [
            p
            for p in proposals(row)
            if (p["kind"], p["creditor"].pk, p["debtor"].pk) == (kind, creditor_id, debtor_id)
        ]
        if not match or not match[0]["amount"]:
            raise Refused(
                "Les deux sociétés ne se citent pas l'une l'autre : rien à éliminer.",
                code="ELIMINATION_ABSENTE",
            )
        asked, reason = match[0], reason.strip()
        if asked["gap"] and not reason:
            raise Refused(
                "Les deux sociétés n'ont pas le même montant : expliquez l'écart.",
                code="MOTIF_OBLIGATOIRE",
            )
        row.eliminations.filter(kind=kind, creditor=creditor_id, debtor=debtor_id).delete()
        made = Elimination(
            consolidation=row,
            kind=kind,
            creditor_id=creditor_id,
            debtor_id=debtor_id,
            amount=asked["amount"],
            parts=asked["parts"],
            gap=asked["gap"],
            reason=reason,
        )
        made.save()
        audit.record(
            "consolidation.eliminate",
            row,
            after={"kind": kind, "amount": str(made.amount), "gap": str(made.gap)},
        )
        common.changed()
    return made


def restore(ledger_id, consolidation_id, elimination_id) -> None:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        row = Consolidation.objects.select_for_update().get(pk=consolidation_id, ledger=ledger)
        made = row.eliminations.get(pk=elimination_id)
        audit.record("consolidation.restore", row, before={"amount": str(made.amount)})
        made.delete()
        common.changed()


# États réunis.


def _placed(items, balance, result) -> tuple[dict, dict]:
    """({état: {code: montant}}, comptes sans poste)."""
    cells, missing = statements.spread(items, balance, income=False)
    more, other = statements.spread(items, result, income=True)
    found = {
        name: {
            line["code"]: line["amount"]
            for line in statements.filled(items, name, more if name == INCOME else cells)
        }
        for name in STATEMENTS
    }
    return found, {**missing, **other}


def show(row) -> dict:
    table = statement_tables.published(row.ledger)
    if table is None:
        raise Refused(
            "Publiez d'abord la table de correspondance de la société qui consolide.",
            code="TABLE_ABSENTE",
        )
    members = companies(row)
    applied = {member.pk: rates(row, member) for member in members}
    figures = {member.pk: _figures(row, member, applied[member.pk]) for member in members}
    columns, problems = [], []
    for member in members:
        mine = figures[member.pk]
        found, missing = _placed(table.items, mine["balance"], mine["result"])
        columns.append(found)
        if missing:
            problems.append(
                {
                    "code": "COMPTE_SANS_POSTE",
                    "company": member.legal_entity.legal_name,
                    "detail": ", ".join(sorted(missing)),
                }
            )
    # Un compte garde le côté où sa société l'avait : l'élimination retire du même poste.
    asked = proposals(row, members, applied)
    fresh = {(p["kind"], p["creditor"].pk, p["debtor"].pk): p for p in asked}
    kept = list(row.eliminations.select_related("creditor__legal_entity", "debtor__legal_entity"))
    removed = {name: {} for name in STATEMENTS}
    for made in kept:
        now = fresh.get((made.kind, made.creditor_id, made.debtor_id))
        made.stale = now is None or now["amount"] != made.amount or now["gap"] != made.gap
        for name, cells in _removed(table.items, made).items():
            for code, amount in cells.items():
                removed[name][code] = removed[name].get(code, ZERO) + amount
    rows = {}
    for name in STATEMENTS:
        rows[name] = []
        for item in table.items:
            if item["statement"] != name:
                continue
            values = [column[name][item["code"]] for column in columns]
            gone = removed[name].get(item["code"], ZERO)
            rows[name].append(
                {
                    "code": item["code"],
                    "label": item["label"],
                    "kind": item["kind"],
                    "values": values,
                    "eliminated": gone,
                    "total": sum(values, ZERO) + gone,
                }
            )
    settled = {(made.kind, made.creditor_id, made.debtor_id) for made in kept}
    return {
        "table": table,
        "members": [
            {
                "ledger": member,
                **applied[member.pk],
                "conversion": figures[member.pk]["conversion"],
            }
            for member in members
        ],
        "statements": rows,
        "conversion": sum((f["conversion"] for f in figures.values()), ZERO),
        "hotel": [
            {
                "code": key,
                "values": [figures[member.pk]["hotel"][key] for member in members],
                "total": sum((f["hotel"][key] for f in figures.values()), ZERO),
            }
            for key in RESULTS
        ],
        "eliminations": kept,
        "proposals": [
            p for p in asked if (p["kind"], p["creditor"].pk, p["debtor"].pk) not in settled
        ],
        "problems": problems,
    }


def _removed(items, made) -> dict:
    """Effet d'une élimination sur les postes, totaux compris."""
    parts = [{**part, "account_id": None, "amount": Decimal(part["amount"])} for part in made.parts]
    income = made.kind == Kind.RESULT
    # Le poste se choisit d'après le solde d'origine, de signe contraire à ce qui est retiré.
    turned = [{**part, "amount": -part["amount"]} for part in parts]
    cells, _ = statements.spread(items, turned, income=income)
    names = (INCOME,) if income else (ASSETS, LIABILITIES)
    return {
        name: {
            line["code"]: -line["amount"]
            for line in statements.filled(items, name, cells)
            if line["amount"]
        }
        for name in names
    }


# Export.

TITLES = {ASSETS: "Actif", LIABILITIES: "Passif", INCOME: "Résultat"}
HOTEL = {
    "income": "Chiffre d'affaires des services",
    "gross": "Résultat brut d'exploitation",
    "after": "Charges après exploitation",
    "below": "Hors exploitation",
    "net": "Résultat net de gestion",
}
MENTION = "Consolidation de gestion, sans valeur légale"


def workbook(row) -> bytes:
    """Un classeur : les états, les taux et les éliminations, avec la mention."""
    found = show(row)
    unit = Decimal(1).scaleb(-money.currency(row.currency).decimals)
    names = [member["ledger"].legal_entity.legal_name for member in found["members"]]
    text, amount = spreadsheet.TEXT, spreadsheet.MONEY
    head = [("Code", text), ("Poste", text), *((name, amount) for name in names),
            ("Éliminations", amount), ("Total", amount)]  # fmt: skip
    sheets = [
        spreadsheet.Sheet(
            TITLES[name],
            head,
            [
                [
                    line["code"],
                    line["label"],
                    *(value.quantize(unit) for value in line["values"]),
                    line["eliminated"].quantize(unit),
                    line["total"].quantize(unit),
                ]
                for line in found["statements"][name]
            ],
        )
        for name in STATEMENTS
    ]
    sheets.append(
        spreadsheet.Sheet(
            "Résultat des hôtels",
            [("Ligne", text), *((name, amount) for name in names), ("Total", amount)],
            [
                [
                    HOTEL[line["code"]],
                    *(value.quantize(unit) for value in line["values"]),
                    line["total"].quantize(unit),
                ]
                for line in found["hotel"]
            ],
        )
    )
    sheets.append(
        spreadsheet.Sheet(
            "Éliminations",
            [("Nature", text), ("Société créancière", text), ("Société débitrice", text),
             ("Montant", amount), ("Écart", amount), ("Explication", text)],
            [
                [
                    "Créances et dettes" if made.kind == Kind.BALANCES else "Produits et charges",
                    made.creditor.legal_entity.legal_name,
                    made.debtor.legal_entity.legal_name,
                    made.amount.quantize(unit),
                    made.gap.quantize(unit),
                    made.reason,
                ]
                for made in found["eliminations"]
            ],
        )
    )  # fmt: skip
    sheets.append(
        spreadsheet.Sheet(
            "Méthode",
            [("Société", text), ("Devise", text), ("Taux de clôture", text), ("Taux moyen", text),
             ("Écart de conversion", amount)],
            [
                *(
                    [
                        member["ledger"].legal_entity.legal_name,
                        member["ledger"].currency,
                        f"{member['closing'].normalize():f}",
                        f"{member['average'].normalize():f}",
                        member["conversion"].quantize(unit),
                    ]
                    for member in found["members"]
                ),
                [f"{MENTION}, du {row.starts_on:%d/%m/%Y} au {row.ends_on:%d/%m/%Y}",
                 row.currency, "", "", None],
            ],
        )
    )  # fmt: skip
    return spreadsheet.build(sheets)

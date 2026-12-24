"""Écritures analytiques : répartir une charge commune, reclasser une ligne (section 11.1).

Elles déplacent un montant d'un service ou d'un établissement à un autre. La comptabilité générale
n'en sait rien : chaque compte y garde son total (RG-ANA-01).
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, modules
from apps.pms.services import closing
from apps.socle.services import money

from ..models import (
    Account,
    Allocation,
    AllocationKey,
    AnalyticEntry,
    AnalyticLine,
    Department,
    Entry,
    EntryLine,
    KeyShare,
    Period,
)
from . import chain, common, ledgers, periods

ZERO, HUNDRED = Decimal(0), Decimal(100)
Basis, Status = AllocationKey.Basis, AllocationKey.Status
TYPED = (Basis.PERCENT, Basis.AREA, Basis.STAFF)  # Le poids se saisit.
MOVABLE = (Account.Nature.EXPENSE, Account.Nature.INCOME)
KEY_TAKEN = "Une autre clé porte déjà ce nom."
ALLOCATION_TAKEN = "Une autre répartition porte déjà ce nom."


def active_lines(ledger):
    """Lignes analytiques en vigueur."""
    return AnalyticLine.objects.filter(entry__ledger=ledger, entry__undone_at__isnull=True)


# Clés.


def _place(ledger, establishment_id) -> Establishment:
    return ledgers.places(ledger.legal_entity_id).get(pk=establishment_id)


def _department(ledger, department_id) -> Department:
    row = Department.objects.get(pk=department_id, ledger=ledger)
    if row.status != Department.Status.ACTIVE:
        raise Refused(f"Le service {row.label} est archivé.", code="SERVICE_ARCHIVE")
    return row


def _shares(ledger, basis, rows) -> list[KeyShare]:
    """Les parts vérifiées. Une clé en pourcentage fait exactement 100 % (RG-ANA-02)."""
    if not rows:
        raise Refused("Une clé a au moins une part.", code="CLE_INCOMPLETE")
    found, seen = [], set()
    for rank, row in enumerate(rows, 1):
        place = _place(ledger, row["establishment_id"])
        department = row.get("department_id") and _department(ledger, row["department_id"])
        value = row.get("value")
        # Les chambres se comptent par hôtel : deux services d'un même hôtel ont le même poids.
        mark = place.pk if basis == Basis.ROOMS else (place.pk, department and department.pk)
        if mark in seen:
            raise Refused(f"Part {rank} : elle est déjà dans la clé.", code="PART_EN_DOUBLE")
        seen.add(mark)
        if basis in TYPED and not value:
            raise Refused(f"Part {rank} : donnez sa valeur.", code="CLE_INCOMPLETE")
        found.append(
            KeyShare(
                position=rank,
                establishment=place,
                department=department or None,
                value=value if basis in TYPED else None,
            )
        )
    if basis == Basis.PERCENT and (total := sum(share.value for share in found)) != HUNDRED:
        raise Refused(f"Les parts font {total.normalize():f} %, pas 100 %.", code="CLE_INCOMPLETE")
    return found


def _described(shares) -> list[dict]:
    return [
        {
            "establishment": share.establishment.name,
            "department": share.department.code if share.department else "",
            "value": None if share.value is None else str(share.value),
        }
        for share in shares
    ]


def _write_shares(key, shares) -> None:
    for share in shares:
        share.key = key
        share.save()


def create_key(ledger_id, *, label, basis, shares) -> AllocationKey:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        found = _shares(ledger, basis, shares)
        key = AllocationKey(ledger=ledger, label=label.strip(), basis=basis)
        common.save(key, KEY_TAKEN)
        _write_shares(key, found)
        audit.record(
            "allocation_key.create",
            key,
            after={"label": key.label, "basis": basis, "shares": _described(found)},
        )
        common.changed()
    return key


def update_key(ledger_id, key_id, *, expected_version, shares=None, **changes) -> AllocationKey:
    """Les répartitions déjà passées gardent les poids qui ont servi."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        key = AllocationKey.objects.select_for_update().get(pk=key_id, ledger=ledger)
        common.check_version(key, expected_version)
        if changes.get("status") == Status.ARCHIVED:
            used = key.allocations.filter(status=Status.ACTIVE).first()
            if used:
                raise Refused(f"La répartition « {used.label} » s'en sert.", code="CLE_UTILISEE")
        if shares is not None or "basis" in changes:
            kept = [
                {
                    "establishment_id": share.establishment_id,
                    "department_id": share.department_id,
                    "value": share.value,
                }
                for share in key.shares.all()
            ]
            basis = changes.get("basis", key.basis)
            before = _described(key.shares.select_related("establishment", "department"))
            found = _shares(ledger, basis, kept if shares is None else shares)
            key.shares.all().delete()
            _write_shares(key, found)
            audit.record(
                "allocation_key.shares",
                key,
                before={"shares": before},
                after={"shares": _described(found)},
            )
        common.apply(key, changes, action="allocation_key.edit", duplicate=KEY_TAKEN)
    return key


# Répartitions.


def _allocation_fields(ledger, data) -> dict:
    found = dict(data)
    if "establishment_id" in found:
        found["establishment_id"] = _place(ledger, found["establishment_id"]).pk
    if "department_id" in found:
        found["department_id"] = _department(ledger, found["department_id"]).pk
    if "key_id" in found:
        key = AllocationKey.objects.get(pk=found["key_id"], ledger=ledger)
        if key.status != Status.ACTIVE:
            raise Refused(f"La clé « {key.label} » est archivée.", code="CLE_ARCHIVEE")
        found["key_id"] = key.pk
    if "accounts" in found:
        numbers = sorted({number.strip() for number in found["accounts"]})
        for number in numbers:
            if not number.startswith("6"):
                raise Refused(
                    f"{number} : seule une charge (classe 6) se répartit.", code="COMPTE_INVALIDE"
                )
            if not Account.objects.filter(ledger=ledger, number__startswith=number).exists():
                raise Refused(f"Aucun compte ne commence par {number}.", code="COMPTE_INVALIDE")
        found["accounts"] = numbers
    return found


def create_allocation(ledger_id, **data) -> Allocation:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        fields = _allocation_fields(ledger, data)
        row = Allocation(ledger=ledger, **{**fields, "label": fields["label"].strip()})
        _alone(row)
        common.save(row, ALLOCATION_TAKEN)
        audit.record(
            "allocation.create", row, after={k: common.plain(v) for k, v in fields.items()}
        )
        common.changed()
    return row


def update_allocation(ledger_id, allocation_id, *, expected_version, **changes) -> Allocation:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = Allocation.objects.select_for_update().get(pk=allocation_id, ledger=ledger)
        common.check_version(row, expected_version)
        fields = _allocation_fields(ledger, changes)
        for name, value in fields.items():
            setattr(row, name, value)
        if row.status == Status.ACTIVE:
            if not AllocationKey.objects.filter(pk=row.key_id, status=Status.ACTIVE).exists():
                raise Refused("Sa clé est archivée : choisissez-en une autre.", code="CLE_ARCHIVEE")
            _alone(row)
        row.refresh_from_db()
        common.apply(row, fields, action="allocation.edit", duplicate=ALLOCATION_TAKEN)
    return row


def _alone(row) -> None:
    """Deux répartitions ne prennent pas la même charge : elle partirait deux fois."""
    others = Allocation.objects.filter(
        ledger_id=row.ledger_id,
        establishment_id=row.establishment_id,
        department_id=row.department_id,
        status=Status.ACTIVE,
    ).exclude(pk=row.pk)
    for other in others:
        mine, theirs = row.accounts or [""], other.accounts or [""]
        if any(a.startswith(b) or b.startswith(a) for a in mine for b in theirs):
            raise Refused(
                f"« {other.label} » répartit déjà une partie de ces charges.",
                code="CHARGE_DEJA_REPARTIE",
            )


def _within(accounts) -> Q:
    found = Q()
    for number in accounts or ["6"]:
        found |= Q(account__number__startswith=number)
    return found


def _sums(rows, amount) -> dict:
    return {
        row["account_id"]: row["total"]
        for row in rows.values("account_id").annotate(total=Sum(amount))
        if row["total"]
    }


def _charges(allocation, period) -> dict:
    """{compte: montant} du mois : écritures validées et reclassements. Ce qu'une autre
    répartition a envoyé n'y est pas : l'ordre des répartitions ne compte donc pas."""
    where = _within(allocation.accounts) & Q(
        establishment_id=allocation.establishment_id, department_id=allocation.department_id
    )
    booked = _sums(
        EntryLine.objects.filter(
            where, entry__period=period, entry__status__in=Entry.BOOKED
        ),
        F("debit") - F("credit"),
    )  # fmt: skip
    moved = _sums(
        active_lines(allocation.ledger).filter(
            where, entry__period=period, entry__kind=AnalyticEntry.Kind.RECLASS
        ),
        F("amount"),
    )
    found = {pk: booked.get(pk, ZERO) + moved.get(pk, ZERO) for pk in {*booked, *moved}}
    return {pk: amount for pk, amount in found.items() if amount}


def _occupied(share, period) -> Decimal:
    if modules.situation().state(share.establishment_id, "pms") != modules.State.ACTIVE:
        return ZERO
    found = closing.period(share.establishment_id, period.starts_on, period.ends_on)
    return Decimal(found["totals"]["occupied"])


def _revenue(ledger, share, period) -> Decimal:
    rows = EntryLine.objects.filter(
        entry__period=period,
        entry__status__in=Entry.BOOKED,
        account__number__startswith="7",
        establishment_id=share.establishment_id,
        **({"department_id": share.department_id} if share.department_id else {}),
    )
    return -common.balance(rows)


def _weights(ledger, key, period) -> list[tuple[KeyShare, Decimal]]:
    shares = list(key.shares.select_related("establishment", "department"))
    if key.basis in TYPED:
        found = [(share, share.value) for share in shares]
    elif key.basis == Basis.ROOMS:
        found = [(share, _occupied(share, period)) for share in shares]
    else:
        found = [(share, max(_revenue(ledger, share, period), ZERO)) for share in shares]
    if not sum(weight for _, weight in found):
        raise Refused(
            f"La clé « {key.label} » n'a encore aucune valeur pour {periods.name(period)}.",
            code="CLE_SANS_VALEUR",
        )
    return found


def spread(amount, weights, unit) -> list[Decimal]:
    """Parts d'un montant ; l'écart d'arrondi va à la dernière (RG-ANA-02)."""
    total, left, found = sum(weights), amount, []
    for weight in weights[:-1]:
        part = (amount * weight / total).quantize(unit, ROUND_HALF_UP)
        found.append(part)
        left -= part
    return [*found, left]


def _planned(allocation, period) -> tuple[list[dict], list[dict]]:
    """(lignes, poids) d'une répartition. Une part qui revient au service de départ n'y est pas."""
    ledger = allocation.ledger
    charges = _charges(allocation, period)
    if not charges:
        return [], []
    weighted = _weights(ledger, allocation.key, period)
    # Une part nulle ne reçoit rien, pas même l'arrondi.
    weighted = [(share, weight) for share, weight in weighted if weight]
    unit = Decimal(1).scaleb(-money.currency(ledger.currency).decimals)
    origin = (allocation.establishment_id, allocation.department_id)
    rows = []
    for account_id, amount in sorted(charges.items(), key=lambda item: str(item[0])):
        parts = spread(amount, [weight for _, weight in weighted], unit)
        gone = ZERO
        for (share, _), part in zip(weighted, parts, strict=True):
            target = (share.establishment_id, share.department_id or allocation.department_id)
            if target != origin and part:
                rows.append((account_id, *target, part))
                gone += part
        if gone:
            rows.append((account_id, *origin, -gone))
    weights = [
        {
            "establishment": share.establishment.name,
            "department": share.department.label if share.department else "",
            "weight": str(weight),
        }
        for share, weight in weighted
    ]
    names = ("account_id", "establishment_id", "department_id", "amount")
    return [dict(zip(names, row, strict=True)) for row in rows], weights


def _month(ledger, period_id, *, writing=False) -> Period:
    period = Period.objects.select_related("year").get(
        pk=period_id, year__ledger=ledger, kind=Period.Kind.MONTH
    )
    if writing and period.status != Period.Status.OPEN:
        raise Refused(
            f"{periods.name(period)} n'est pas ouverte : son résultat ne change plus.",
            code="PERIODE_FERMEE",
        )
    return period


def _key_of(rows) -> list:
    return sorted(
        (str(r["account_id"]), str(r["establishment_id"]), str(r["department_id"]), r["amount"])
        for r in rows
    )


def _done(period) -> dict:
    """{répartition: écriture en vigueur} du mois."""
    rows = AnalyticEntry.objects.filter(
        period=period, allocation__isnull=False, undone_at__isnull=True
    ).prefetch_related("lines")
    return {row.allocation_id: row for row in rows}


def _written(entry) -> list[dict]:
    return [
        {
            "account_id": line.account_id,
            "establishment_id": line.establishment_id,
            "department_id": line.department_id,
            "amount": line.amount,
        }
        for line in entry.lines.all()
    ]


def _moved(rows) -> Decimal:
    return sum((row["amount"] for row in rows if row["amount"] > 0), ZERO)


def situation(ledger, period_id) -> dict:
    """Où en est chaque répartition du mois : à faire, faite, ou à refaire parce que les charges
    ou la clé ont changé depuis."""
    period = _month(ledger, period_id)
    done, found = _done(period), []
    rows = Allocation.objects.select_related("ledger", "key", "establishment", "department")
    for row in rows.filter(ledger=ledger).order_by("label"):
        entry = done.get(row.pk)
        if row.status != Status.ACTIVE and entry is None:
            continue
        problem, planned = "", []
        if row.status == Status.ACTIVE:
            try:
                planned, _ = _planned(row, period)
            except Refused as error:
                problem = str(error.detail)
        written = _written(entry) if entry else []
        same = _key_of(planned) == _key_of(written)
        found.append(
            {
                "allocation": row,
                "entry": entry,
                "planned": _moved(planned),
                "written": _moved(written),
                "problem": problem,
                "state": "a_jour" if same and not problem else "a_refaire" if entry else "a_faire",
            }
        )
    return {"period": period, "rows": found}


def pending(ledger, until) -> list[str]:
    """Répartitions qui restent à faire ou à refaire dans le mois de cette date."""
    period = Period.objects.filter(
        year__ledger=ledger, kind=Period.Kind.MONTH, starts_on__lte=until, ends_on__gte=until
    ).first()
    if period is None or not Allocation.objects.filter(ledger=ledger, status="actif").exists():
        return []
    return [
        row["allocation"].label
        for row in situation(ledger, period.pk)["rows"]
        if row["state"] != "a_jour"
    ]


def _post(ledger, period, rows, **fields) -> AnalyticEntry:
    entry = AnalyticEntry.objects.create(ledger=ledger, period=period, **fields)
    AnalyticLine.objects.bulk_create(
        AnalyticLine(
            organisation_id=entry.organisation_id,
            created_by_id=current().user_id,
            updated_by_id=current().user_id,
            entry=entry,
            position=rank,
            **row,
        )
        for rank, row in enumerate(rows, 1)
    )
    return entry


def _close(entry, reason) -> None:
    entry.undone_at = timezone.now()
    entry.undone_by_id = current().user_id
    entry.undone_reason = reason[:300]
    entry.save(update_fields=["undone_at", "undone_by", "undone_reason", "updated_at"])
    audit.record("analytic_entry.undo", entry, after={"label": entry.label, "reason": reason})


def run(ledger_id, period_id) -> dict:
    """Passe toutes les répartitions du mois. Rejouable : celle qui a changé est remplacée."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        period = _month(ledger, period_id, writing=True)
        day = min(period.ends_on, periods.today())
        count = 0
        for row in situation(ledger, period.pk)["rows"]:
            allocation, entry = row["allocation"], row["entry"]
            if row["state"] == "a_jour" or row["problem"]:
                continue
            if entry:
                _close(entry, "Répartition refaite")
            if allocation.status != Status.ACTIVE:
                continue
            planned, weights = _planned(allocation, period)
            if planned:
                made = _post(
                    ledger,
                    period,
                    planned,
                    kind=AnalyticEntry.Kind.ALLOCATION,
                    day=day,
                    label=allocation.label,
                    allocation=allocation,
                    weights=weights,
                )
                audit.record(
                    "analytic_entry.allocate",
                    made,
                    after={
                        "label": made.label,
                        "period": periods.name(period),
                        "amount": str(_moved(planned)),
                        "weights": weights,
                    },
                )
            count += 1
        if count:
            common.changed()
    return {"count": count}


# Reclassement.


def reclassable(line) -> Decimal:
    """Ce qui reste d'une ligne à son service de départ, dans son sens."""
    moved = line.analytic_lines.filter(entry__undone_at__isnull=True).filter(
        establishment_id=line.establishment_id, department_id=line.department_id
    )
    return line.debit - line.credit + (moved.aggregate(total=Sum("amount"))["total"] or ZERO)


def reclassify(
    ledger_id, line_id, *, establishment_id, department_id, reason, amount=None
) -> AnalyticEntry:
    """RG-ANA-03 : une ligne validée change de service ou d'établissement, en tout ou partie."""
    if not reason.strip():
        raise Refused("Un reclassement exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        line = EntryLine.objects.select_related("entry__period__year", "entry__journal", "account")
        line = line.select_related("entry__year").get(pk=line_id, entry__ledger=ledger)
        if line.entry.status != Entry.Status.VALIDATED:
            raise Refused(
                "Seule une écriture validée se reclasse : modifiez ou reprenez l'autre.",
                code="ECRITURE_NON_VALIDEE",
            )
        if line.account.nature not in MOVABLE or line.department_id is None:
            raise Refused("Seule une charge ou un produit se reclasse.", code="COMPTE_INVALIDE")
        period = _month(ledger, _month_of(line.entry).pk, writing=True)
        place, department = (
            _place(ledger, establishment_id),
            _department(ledger, department_id),
        )
        if (place.pk, department.pk) == (line.establishment_id, line.department_id):
            raise Refused("La ligne est déjà dans ce service.", code="RECLASSEMENT_INUTILE")
        left = reclassable(line)
        part = left if amount is None else amount.copy_sign(left)
        if not part or abs(part) > abs(left):
            raise Refused(
                f"Il reste {money.quantize(abs(left), ledger.currency)} {ledger.currency} à"
                " reclasser sur cette ligne.",
                code="MONTANT_INVALIDE",
            )
        base = {"account_id": line.account_id, "source_id": line.pk}
        origin = {"establishment_id": line.establishment_id, "department_id": line.department_id}
        target = {"establishment_id": place.pk, "department_id": department.pk}
        made = _post(
            ledger,
            period,
            [{**base, **origin, "amount": -part}, {**base, **target, "amount": part}],
            kind=AnalyticEntry.Kind.RECLASS,
            day=line.entry.entry_date,
            label=(line.label or line.entry.label)[:200],
            reason=reason.strip()[:300],
        )
        audit.record(
            "analytic_entry.reclassify",
            made,
            after={
                "reference": chain.name(line.entry),
                "account": line.account.number,
                "amount": str(part),
                "to": f"{place.name}, {department.label}",
                "reason": made.reason,
            },
        )
        common.changed()
    return made


def _month_of(entry) -> Period:
    """Le mois d'une écriture ; pour un travail d'inventaire, le dernier de l'exercice."""
    if entry.period.kind == Period.Kind.MONTH:
        return entry.period
    return Period.objects.get(year=entry.year, kind=Period.Kind.MONTH, ends_on=entry.period.ends_on)


def undo(ledger_id, entry_id, *, reason) -> AnalyticEntry:
    if not reason.strip():
        raise Refused("Annuler exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        row = AnalyticEntry.objects.select_for_update().get(pk=entry_id, ledger=ledger)
        if row.undone_at:
            raise Refused("Cette écriture est déjà annulée.", code="DEJA_ANNULEE")
        _month(ledger, row.period_id, writing=True)
        _close(row, reason.strip())
        common.changed()
    return row


def before_correction(ledger, entry, period, day: datetime.date) -> None:
    """Le négatif revient au service de départ : le reclassement de l'originale s'en va aussi.
    Si son mois est fermé, son contraire se passe à la date de la correction."""
    rows = AnalyticEntry.objects.filter(
        kind=AnalyticEntry.Kind.RECLASS, undone_at__isnull=True, lines__source__entry=entry
    )
    for row in rows.select_related("period").distinct():
        if row.period.status == Period.Status.OPEN:
            _close(row, f"{chain.name(entry)} corrigée")
            continue
        back = [
            {**line, "source_id": None, "amount": -line["amount"]}
            for line in row.lines.values(
                "account_id", "establishment_id", "department_id", "amount"
            )
        ]
        made = _post(
            ledger,
            period,
            back,
            kind=AnalyticEntry.Kind.RECLASS,
            day=day,
            label=row.label,
            reason=f"{chain.name(entry)} corrigée",
        )
        audit.record("analytic_entry.reclassify", made, after={"reason": made.reason})

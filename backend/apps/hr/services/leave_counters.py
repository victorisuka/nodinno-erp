"""Compteurs de congé : le solde est la somme des mouvements, jamais un nombre saisi (6.3)."""

import calendar
import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q, Sum

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Contract, ContractKind, Counter, Employee, LeaveMovement, LeaveRequest
from . import absences, common, contracts, social

Kind, Status = LeaveMovement.Kind, LeaveRequest.Status
ZERO, CENT = Decimal(0), Decimal("0.01")
RESERVED = (Status.ASKED, Status.OFFERED, Status.APPROVED)
# Un journalier ou un stagiaire n'acquiert rien seul : à trancher avec un conseil local.
# Seules lignes saisies à la main ; les autres viennent de l'ERP.
MANUAL = [Kind.OPENING.value, Kind.ADJUSTMENT.value]
EARNING = (ContractKind.PERMANENT, ContractKind.FIXED, ContractKind.APPRENTICE)


def balances(employee_ids) -> dict:
    """{salarié : {compteur : acquis, pris, en attente, disponible}}."""
    wanted = list(employee_ids)
    found = {
        pk: {c: {"earned": ZERO, "taken": ZERO, "waiting": ZERO} for c in Counter.values}
        for pk in wanted
    }
    rows = LeaveMovement.objects.filter(employee__in=wanted)
    for pk, counter, kind, days in rows.values_list("employee", "counter", "kind").annotate(
        total=Sum("days")
    ):
        line = found[pk][counter]
        if kind in (Kind.TAKEN, Kind.RETURNED):
            line["taken"] -= days
        else:
            line["earned"] += days
    # Une absence demandée ou accordée réserve ses jours jusqu'à son mouvement « pris ».
    waiting = (
        LeaveRequest.objects.filter(employee__in=wanted, status__in=RESERVED)
        .exclude(type__counter="")
        .exclude(movements__kind=Kind.TAKEN)
    )
    for pk, counter, days in waiting.values_list("employee", "type__counter").annotate(
        total=Sum("days")
    ):
        found[pk][counter]["waiting"] += days
    for lines in found.values():
        for line in lines.values():
            line["available"] = line["earned"] - line["taken"] - line["waiting"]
    return found


def balance(employee_id, counter) -> dict:
    return balances([employee_id])[employee_id][counter]


def listing(employee_id, counter) -> list[dict]:
    """Chaque ligne avec le solde qu'elle laisse."""
    total, found = ZERO, []
    rows = LeaveMovement.objects.filter(employee=employee_id, counter=counter)
    for row in rows.select_related("created_by").order_by("effective_on", "created_at"):
        total += row.days
        found.append({"row": row, "balance": total})
    return found


def _signed(employee_id, day):
    return Contract.objects.filter(
        employee=employee_id, signed_on__isnull=False, starts_on__lte=day
    ).exclude(status=Contract.Status.ABANDONED)


def hired_on(employee_id, day):
    """Premier jour du contrat le plus ancien, ou rien."""
    return (
        _signed(employee_id, day).order_by("starts_on").values_list("starts_on", flat=True).first()
    )


def rule(code, employee_id, day):
    """Règle en vigueur pour cette personne : celle de son employeur, sinon celle du pays."""
    entity = (
        _signed(employee_id, day)
        .order_by("-starts_on")
        .values_list("legal_entity_id", flat=True)
        .first()
    )
    return social.value(code, country=social.country(), legal_entity_id=entity, day=day)


def count(employee_id, type_, establishment_id, first, last) -> Decimal:
    days = tally(employee_id, type_, establishment_id, first, last)
    if not days:
        raise Refused("Ces dates ne comptent aucun jour de congé.", code="AUCUN_JOUR")
    return days


def tally(employee_id, type_, establishment_id, first, last) -> Decimal:
    """Jours décomptés. Un droit compté suit le profil social, fériés exclus (RG-CGE-04) ; les
    autres absences se comptent en jours calendaires."""
    if not (type_.counter or type_.max_days):
        return Decimal((last - first).days + 1)
    week = rule(social.LEAVE_WEEK, employee_id, first)
    if week is None:
        raise Refused(
            "Le profil social ne dit pas comment compter les jours de congé : le responsable RH "
            "valide d'abord cette règle.",
            code="REGLE_ABSENTE",
        )
    off = absences.holidays(establishment_id, first, last)
    return Decimal(sum(d.weekday() < week and d not in off for d in absences.days(first, last)))


# Mouvements.


def _write(**values) -> LeaveMovement:
    return LeaveMovement.objects.create(created_by_id=current().user_id, **values)


def adjust(employee_id, *, counter, kind, days, effective_on, reason) -> LeaveMovement:
    """Reprise d'un ancien solde, ou correction motivée ; la seule écriture à la main."""
    reason = common.needed(reason, "Dites d'où vient ce nombre de jours.", "MOTIF_REQUIS")
    if kind not in MANUAL:
        raise Refused("Ce mouvement ne se saisit pas.", code="MOUVEMENT_INTERDIT")
    if not days and kind == Kind.ADJUSTMENT:
        raise Refused("Une correction change le solde.", code="VALEUR_INVALIDE")
    if effective_on > common.today():
        raise Refused("La date n'est pas dans l'avenir.", code="DATE_INVALIDE")
    with transaction.atomic():
        employee = common.open_file(employee_id)
        rows = LeaveMovement.objects.filter(employee=employee, counter=counter)
        if kind == Kind.OPENING and rows.exists():
            raise Refused(
                "La reprise est la première ligne d'un compteur : utilisez une correction.",
                code="COMPTEUR_OUVERT",
            )
        row = _write(
            employee=employee,
            counter=counter,
            kind=kind,
            days=days,
            effective_on=effective_on,
            reason=reason,
        )
        audit.record(
            "leave_balance.adjust",
            row,
            after={"kind": kind, "counter": counter, "days": str(days), "reason": reason},
        )
        common.changed()
    return row


def take(request) -> None:
    """Le premier jour venu, « pris » remplace la réservation (11.1). Salarié déjà verrouillé."""
    if not request.type.counter or request.starts_on > common.today():
        return
    if not request.movements.filter(kind=Kind.TAKEN).exists():
        _write(
            employee_id=request.employee_id,
            counter=request.type.counter,
            kind=Kind.TAKEN,
            days=-request.days,
            effective_on=request.starts_on,
            request=request,
        )


def give_back(request, days, reason="") -> None:
    """Jours rendus par un mouvement inverse ; rien si l'absence n'était pas encore prise."""
    if days and request.movements.filter(kind=Kind.TAKEN).exists():
        _write(
            employee_id=request.employee_id,
            counter=request.type.counter,
            kind=Kind.RETURNED,
            days=days,
            effective_on=common.today(),
            request=request,
            reason=reason,
        )


def follow_taken() -> int:
    """Chaque heure : absences accordées qui viennent de commencer."""
    rows = LeaveRequest.objects.filter(
        status=Status.APPROVED, starts_on__lte=common.today()
    ).exclude(type__counter="")
    total = 0
    for pk, employee_id in rows.exclude(movements__kind=Kind.TAKEN).values_list("pk", "employee"):
        with transaction.atomic():
            common.locked(Employee, employee_id)
            row = LeaveRequest.objects.select_related("type").get(pk=pk)
            if row.status == Status.APPROVED:
                take(row)
                total += 1
    return total


# Acquisition mensuelle.


def _months(first, last):
    """Mois entiers entre deux jours : (premier jour, dernier jour)."""
    start = first if first.day == 1 else contracts.add_months(first.replace(day=1), 1)
    while True:
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
        if end > last:
            return
        yield start, end
        start = end + datetime.timedelta(days=1)


def _worked(contract, first, last) -> bool:
    """Mois entier de service : contrat en cours tout le mois, sans suspension."""
    return not any(
        s.starts_on <= last and (s.resumed_on is None or s.resumed_on > first)
        for s in contract.suspensions.all()
    )


def accrue() -> int:
    """Crée les mois acquis et manquants. Sans règle validée ce mois-là, rien ne s'acquiert."""
    yesterday, total = common.today() - datetime.timedelta(days=1), 0
    rules = social._valid().filter(code=social.LEAVE_YEAR)
    start = rules.order_by("valid_from").values_list("valid_from", flat=True).first()
    if start is None:
        return 0
    rows = Contract.objects.filter(signed_on__isnull=False, kind__in=EARNING).exclude(
        status__in=(Contract.Status.ABANDONED, Contract.Status.DRAFT)
    )
    rows = rows.filter(Q(ended_on=None) | Q(ended_on__gte=start)).prefetch_related("suspensions")
    for contract in rows:
        end = min(contracts.last_day(contract) or yesterday, yesterday)
        months = list(_months(max(contract.starts_on, start.replace(day=1)), end))
        if months:
            total += _earn(contract, months)
    return total


def ready() -> bool:
    """Une règle d'acquisition vaut aujourd'hui, pour le pays ou une société."""
    today = common.today()
    rows = social._valid().filter(
        code=social.LEAVE_YEAR, country=social.country(), valid_from__lte=today
    )
    return rows.filter(Q(valid_to=None) | Q(valid_to__gte=today)).exists()


def _yearly(contract, day) -> int | None:
    """Jours par an ce mois-là, ancienneté comprise. Sans règle validée, rien."""
    where = {"country": contract.country, "legal_entity_id": contract.legal_entity_id, "day": day}
    base = social.value(social.LEAVE_YEAR, **where)
    step = social.value(social.LEAVE_SENIORITY, **where)
    if not base or not step:
        return base
    start = hired_on(contract.employee_id, day)
    years = day.year - start.year - ((day.month, day.day) < (start.month, start.day))
    return base + years // step


def _earn(contract, months) -> int:
    known = LeaveMovement.objects.filter(contract=contract, kind=Kind.ACCRUAL)
    done = set(known.values_list("month", flat=True))
    missing = [m for m in months if m[0] not in done and _worked(contract, *m)]
    if not missing:
        return 0
    total = 0
    with transaction.atomic():
        common.locked(Employee, contract.employee_id)
        done = set(known.values_list("month", flat=True))
        lines = LeaveMovement.objects.filter(
            employee=contract.employee_id, counter=Counter.ANNUAL, kind=Kind.OPENING
        )
        opened = lines.values_list("effective_on", flat=True).first()
        for first, last in missing:
            yearly = _yearly(contract, last)
            # La reprise contient déjà tout ce qui la précède.
            if first in done or not yearly or (opened and last <= opened):
                continue
            LeaveMovement.objects.create(
                employee_id=contract.employee_id,
                counter=Counter.ANNUAL,
                kind=Kind.ACCRUAL,
                days=(Decimal(yearly) / 12).quantize(CENT, ROUND_HALF_UP),
                effective_on=last,
                contract=contract,
                month=first,
            )
            total += 1
        if total:
            common.changed()
    return total

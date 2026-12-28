"""Pourboires : règle de partage, calcul des parts, répartition (7.4).

L'argent reste dans le compte de tiers du personnel. Ici se calcule la part de chacun ; elle part
ensuite à la paie. Aucun impôt ni cotisation n'est calculé ni supposé.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, domain_events, notifications
from apps.socle.models import Currency
from apps.socle.services import money

from ..models import (
    Assignment,
    Department,
    Employee,
    ListStatus,
    Position,
    TimesheetDay,
    TipLine,
    TipMethod,
    TipPool,
    TipRule,
    TipRuleDepartment,
    TipRuleWeight,
    TipShare,
)
from . import assignments, attendance, common, contracts, forecasts, planning

MANAGE = "tip_pool.manage"
Status, Method = TipPool.Status, TipMethod
DAY, ZERO, HOUR = datetime.timedelta(days=1), Decimal(0), Decimal(60)
MAX_DAYS = 62
LOOK_BACK = 366 * DAY
STALE = "Les pourboires ou les heures ont changé depuis le calcul : recalculez."


# Règles.


def rules(establishment_id):
    return (
        TipRule.objects.filter(establishment=establishment_id)
        .select_related("created_by")
        .prefetch_related("departments__department", "weights__position")
        .order_by("outlet_name", "-valid_from")
    )


def _pools(establishment_id, outlet_id):
    return TipPool.objects.filter(establishment=establishment_id, outlet_ref=outlet_id)


def _place(establishment_id) -> Establishment:
    """Verrou : deux répartitions du même lieu se suivent."""
    return Establishment.objects.select_for_update(no_key=True).get(pk=establishment_id)


def _free_since(establishment_id, outlet_id, day) -> None:
    if _pools(establishment_id, outlet_id).filter(ends_on__gte=day).exists():
        raise Refused(
            "Des pourboires sont déjà calculés à partir de cette date : choisissez un jour "
            "suivant, ou annulez d'abord ce calcul.",
            code="REGLE_DEJA_APPLIQUEE",
        )


def add_rule(
    establishment_id, *, outlet_id=None, method, valid_from, department_ids=(), weights=()
) -> TipRule:
    """Prend effet ce jour-là et remplace la précédente ; ce qui est calculé ne change pas."""
    with transaction.atomic():
        _place(establishment_id)
        name = forecasts.outlet_named(establishment_id, outlet_id) if outlet_id else ""
        _free_since(establishment_id, outlet_id, valid_from)
        shared = method != Method.OWN
        ids = set(department_ids) if shared else set()
        departments = list(
            Department.objects.filter(
                pk__in=ids, establishment=establishment_id, status=ListStatus.ACTIVE
            )
        )
        if len(departments) != len(ids):
            raise Refused("Service inconnu ou archivé.", code="ELEMENT_INCONNU")
        if shared and not departments:
            raise Refused("Choisissez les services qui partagent.", code="REGLE_INCOMPLETE")
        weights = {w["position_id"]: w["weight"] for w in weights} if shared else {}
        if method != Method.WEIGHTED:
            weights = {}
        elif not any(weights.values()):
            raise Refused("Donnez un coefficient à chaque fonction.", code="REGLE_INCOMPLETE")
        if Position.objects.filter(pk__in=weights).count() != len(weights):
            raise Refused("Fonction inconnue.", code="ELEMENT_INCONNU")
        row = TipRule(
            establishment_id=establishment_id,
            outlet_ref=outlet_id,
            outlet_name=name,
            method=method,
            valid_from=valid_from,
            created_by_id=current().user_id,
        )
        common.save(row, "Une règle commence déjà ce jour-là.", "REGLE_EXISTANTE")
        for department in departments:
            TipRuleDepartment.objects.create(rule=row, department=department)
        for position_id, weight in weights.items():
            TipRuleWeight.objects.create(rule=row, position_id=position_id, weight=weight)
        after = {
            **audit.snapshot(row),
            "departments": sorted(d.name for d in departments),
            "weights": {str(k): str(v) for k, v in weights.items()},
        }
        audit.record("tip_rule.create", row, after=after)
        common.changed()
    return row


def drop_rule(establishment_id, pk) -> None:
    """Retire une règle qui n'a servi à aucun calcul."""
    with transaction.atomic():
        _place(establishment_id)
        row = TipRule.objects.get(pk=pk, establishment=establishment_id)
        _free_since(establishment_id, row.outlet_ref, row.valid_from)
        audit.record("tip_rule.delete", row, before=audit.snapshot(row))
        row.delete()
        common.changed()


class _Rules:
    """Règle en vigueur le jour de l'encaissement (RG-POU-03) ; sans règle, chacun garde les
    siens."""

    def __init__(self, pool):
        rows = rules(pool.establishment_id).filter(outlet_ref=pool.outlet_ref)
        self.rows = sorted(rows, key=lambda r: r.valid_from, reverse=True)

    def on(self, day) -> TipRule | None:
        return next((r for r in self.rows if r.valid_from <= day), None)

    def spans(self, pool) -> list[tuple]:
        """(règle, premier jour, dernier jour), dans l'ordre."""
        found, day = [], pool.starts_on
        while day <= pool.ends_on:
            rule = self.on(day)
            if found and found[-1][0] is rule:
                found[-1] = (rule, found[-1][1], day)
            else:
                found.append((rule, day, day))
            day += DAY
        return found


def method_of(rule) -> str:
    return rule.method if rule else Method.OWN


# Encaissements.


def _collected(establishment_id, outlet_id=None, first=None, last=None) -> list:
    """Pourboires du point de vente qui ne sont encore dans aucune répartition."""
    if not forecasts.is_open(establishment_id, "pos"):
        return []
    from apps.pos.services import staffing

    rows = staffing.tips(establishment_id, outlet_id=outlet_id, first=first, last=last)
    used = set(
        TipLine.objects.filter(payment_ref__in=[r.payment_id for r in rows]).values_list(
            "payment_ref", flat=True
        )
    )
    return [r for r in rows if r.payment_id not in used]


def _to_deduct(pool) -> list[TipLine]:
    """Déjà répartis puis repris au client, pas encore déduits (RG-POU-02)."""
    lines = TipLine.objects.filter(
        pool__establishment=pool.establishment_id,
        pool__outlet_ref=pool.outlet_ref,
        pool__currency=pool.currency,
        payment_ref__isnull=False,
    )
    back = set(lines.filter(amount__lt=0).values_list("payment_ref", flat=True))
    given = [
        row
        for row in lines.filter(amount__gt=0, pool__status=Status.DISTRIBUTED).order_by("day")
        if row.payment_ref not in back
    ]
    if not given:
        return []
    from apps.pos.services import staffing

    gone = staffing.taken_back([row.payment_ref for row in given])
    return [row for row in given if row.payment_ref in gone]


def pending(establishment_id) -> list[dict]:
    """Ce qui attend d'être réparti, par point de vente et par devise, jusqu'à hier."""
    last = common.today() - DAY
    found = {}
    for outlet in forecasts.outlets(establishment_id):
        for tip in _collected(establishment_id, outlet.pk, last - LOOK_BACK, last):
            row = found.setdefault(
                (outlet.pk, tip.currency),
                {
                    "outlet_id": outlet.pk,
                    "outlet": outlet.name,
                    "currency": tip.currency,
                    "first": tip.day,
                    "last": tip.day,
                    "amount": ZERO,
                },
            )
            row["last"] = tip.day
            row["amount"] += tip.amount
    return list(found.values())


# Calcul.


def _period(starts_on, ends_on) -> None:
    if not 0 <= (ends_on - starts_on).days < MAX_DAYS:
        raise Refused(f"Une période dure de 1 à {MAX_DAYS} jours.", code="PERIODE_INVALIDE")
    if ends_on >= common.today():
        raise Refused("Attendez la fin de la dernière journée.", code="PERIODE_EN_COURS")


def compute(establishment_id, *, outlet_id, currency, starts_on, ends_on) -> TipPool:
    """Répartition calculée, à relire avant de la confirmer."""
    _period(starts_on, ends_on)
    with transaction.atomic():
        place = _place(establishment_id)
        pool = TipPool(
            establishment=place,
            outlet_ref=outlet_id,
            outlet_name=forecasts.outlet_named(establishment_id, outlet_id),
            starts_on=starts_on,
            ends_on=ends_on,
            currency=currency,
            created_by_id=current().user_id,
        )
        _gather(pool)
        _write_shares(pool)
        audit.record("tip_pool.compute", pool, after=_trace(pool))
        common.changed()
    return pool


def _trace(pool) -> dict:
    """Le total, jamais la part d'une personne : le journal se lit largement."""
    return {
        "outlet": pool.outlet_name,
        "starts_on": str(pool.starts_on),
        "ends_on": str(pool.ends_on),
        "amount": str(pool.amount),
        "currency": pool.currency,
        "status": pool.status,
    }


def _gather(pool) -> None:
    """Lit les encaissements et ce qui est à déduire, puis enregistre le total."""
    tips = [
        t
        for t in _collected(pool.establishment_id, pool.outlet_ref, pool.starts_on, pool.ends_on)
        if t.currency == pool.currency
    ]
    if not tips:
        raise Refused("Aucun pourboire à répartir pour ces jours.", code="POURBOIRE_ABSENT")
    people = dict(
        Employee.objects.filter(membership__user__in={t.server_id for t in tips}).values_list(
            "membership__user", "pk"
        )
    )
    lines = [
        TipLine(
            payment_ref=t.payment_id,
            day=t.day,
            employee_id=people.get(t.server_id),
            server_name=t.server,
            amount=_exact(t.amount),
        )
        for t in tips
    ]
    lines += _deductions(pool, lines)
    pool.amount = sum(row.amount for row in lines)
    pool.save()
    for row in lines:
        row.pool = pool
        row.save()


def _exact(amount) -> Decimal:
    value = Decimal(amount).quantize(Decimal("0.01"))
    if value != amount:
        raise Refused("Un montant compte plus de deux décimales.", code="MONTANT_INVALIDE")
    return value


def _deductions(pool, lines) -> list[TipLine]:
    """Une reprise se déduit là où elle tient ; sinon elle attend la répartition suivante."""
    spans, found = _Rules(pool).spans(pool), []
    left = sum(row.amount for row in lines)
    for old in _to_deduct(pool):
        for rule, first, last in reversed(spans):
            inside = [r for r in (*lines, *found) if first <= r.day <= last]
            if method_of(rule) == Method.OWN:
                inside = [r for r in inside if r.employee_id == old.employee_id]
            if sum(r.amount for r in inside) >= old.amount and left > old.amount:
                found.append(
                    TipLine(
                        payment_ref=old.payment_ref,
                        day=last,
                        employee_id=old.employee_id,
                        server_name=old.server_name,
                        amount=-old.amount,
                    )
                )
                left -= old.amount
                break
    return found


def enter(establishment_id, *, label, currency, starts_on, ends_on, lines) -> TipPool:
    """Pourboires saisis à la main : sans point de vente, ou reçus autrement."""
    _period(starts_on, ends_on)
    label = common.needed(label, "Dites d'où viennent ces pourboires.")
    currency = currency.upper()
    decimals = Currency.objects.filter(code=currency).values_list("decimals", flat=True).first()
    if decimals is None:
        raise Refused("Devise inconnue.", code="DEVISE_INCONNUE")
    if not lines:
        raise Refused("Saisissez au moins un montant.", code="POURBOIRE_ABSENT")
    known = {
        a.employee_id: a.employee
        for a in Assignment.objects.filter(
            establishment=establishment_id,
            employee__in={r.get("employee_id") for r in lines} - {None},
            starts_on__lte=ends_on,
        ).select_related("employee")
    }
    for row in lines:
        if not starts_on <= row["day"] <= ends_on:
            raise Refused("Ce jour n'est pas dans la période.", code="DATE_INVALIDE")
        if row["amount"] <= 0 or row["amount"] != round(row["amount"], min(decimals, 2)):
            raise Refused(f"Montant invalide en {currency}.", code="MONTANT_INVALIDE")
        if row.get("employee_id") and row["employee_id"] not in known:
            raise Refused(
                "Cette personne ne travaille pas dans cet établissement.", code="ELEMENT_INCONNU"
            )
    with transaction.atomic():
        pool = TipPool.objects.create(
            establishment=_place(establishment_id),
            outlet_name=label,
            starts_on=starts_on,
            ends_on=ends_on,
            amount=sum(row["amount"] for row in lines),
            currency=currency,
            created_by_id=current().user_id,
        )
        for row in lines:
            who = known.get(row.get("employee_id"))
            TipLine.objects.create(
                pool=pool,
                day=row["day"],
                employee=who,
                server_name=str(who or ""),
                amount=row["amount"],
            )
        _write_shares(pool)
        audit.record("tip_pool.enter", pool, after=_trace(pool))
        common.changed()
    return pool


def split(amount, parts, currency) -> dict:
    """Parts arrondies dont la somme est exactement le montant (RG-POU-01)."""
    total = sum(parts.values())
    found = {who: money.quantize(amount * part / total, currency) for who, part in parts.items()}
    largest = max(found, key=lambda who: (found[who], parts[who], str(who)))
    found[largest] += amount - sum(found.values())
    return found


def _sheets(rule, first, last):
    return TimesheetDay.objects.filter(
        department__in=[d.department_id for d in rule.departments.all()],
        work_date__range=(first, last),
        status=TimesheetDay.Status.VALIDATED,
    )


def _hours(rule, first, last) -> dict:
    """{salarié : (minutes validées, minutes × coefficient)}"""
    rows = [r for r in _sheets(rule, first, last) if r.figures.get("worked")]
    weights = {w.position_id: w.weight for w in rule.weights.all()}
    posts = defaultdict(list)
    for post in Assignment.objects.filter(
        employee__in={r.employee_id for r in rows}, starts_on__lte=last
    ).select_related("position"):
        posts[post.employee_id].append(post)
    found, unknown = {}, set()
    for row in rows:
        minutes, weight = row.figures["worked"], Decimal(1)
        if rule.method == Method.WEIGHTED:
            here = [p for p in posts[row.employee_id] if p.department_id == row.department_id]
            post = assignments.pick(here, row.work_date) or assignments.pick(
                posts[row.employee_id], row.work_date
            )
            if post is None or post.position_id not in weights:
                unknown.add(post.position.name if post else "sans fonction")
                continue
            weight = weights[post.position_id]
        seen = found.get(row.employee_id, (0, ZERO))
        found[row.employee_id] = seen[0] + minutes, seen[1] + minutes * weight
    if unknown:
        raise Refused(
            "Aucun coefficient pour : " + ", ".join(sorted(unknown)) + ". Complétez la règle.",
            code="COEFFICIENT_ABSENT",
        )
    return found


def _computed(pool) -> dict:
    """{salarié : [minutes, parts, montant]}, règle par règle."""
    lines, found = list(pool.lines.all()), {}
    for rule, first, last in _Rules(pool).spans(pool):
        inside = [row for row in lines if first <= row.day <= last]
        if not inside:
            continue
        if method_of(rule) == Method.OWN:
            lost = sorted({r.server_name or "?" for r in inside if r.employee_id is None})
            if lost:
                raise Refused(
                    "Ces pourboires ne sont rattachés à aucun dossier de salarié : "
                    + ", ".join(lost)
                    + ". Liez leur compte à leur dossier, ou partagez selon les heures.",
                    code="SERVEUR_SANS_DOSSIER",
                )
            for row in inside:
                mine = found.setdefault(row.employee_id, [0, ZERO, ZERO])
                mine[2] += row.amount
            continue
        pot = sum(row.amount for row in inside)
        hours = _hours(rule, first, last)
        parts = {who: weighted for who, (_, weighted) in hours.items() if weighted}
        if not parts:
            raise Refused(
                f"Aucune heure validée du {first:%d/%m/%Y} au {last:%d/%m/%Y} dans les services "
                "qui partagent.",
                code="HEURES_ABSENTES",
            )
        shares = split(pot, parts, pool.currency)
        for who, (minutes, weighted) in hours.items():
            mine = found.setdefault(who, [0, ZERO, ZERO])
            mine[0] += minutes
            mine[1] += weighted / HOUR
            mine[2] += shares.get(who, ZERO)
    return {
        who: (minutes, parts.quantize(Decimal("0.0001")), amount)
        for who, (minutes, parts, amount) in found.items()
    }


def _write_shares(pool) -> None:
    computed = _computed(pool)
    pool.shares.all().delete()
    people = planning.People(computed, pool.starts_on, pool.ends_on)
    entity = pool.establishment.legal_entity_id
    for who, (minutes, parts, amount) in computed.items():
        contract = _contract(people, who, pool, entity)
        TipShare.objects.create(
            pool=pool,
            employee_id=who,
            legal_entity_id=contract.legal_entity_id if contract else entity,
            contract=contract,
            minutes=minutes,
            parts=parts,
            amount=amount,
        )


def _contract(people, employee_id, pool, entity):
    """Dernier contrat de la période, celui de la société du lieu d'abord."""
    rows = [
        c
        for c in people.contracts.get(employee_id, ())
        if c.starts_on <= pool.ends_on and (contracts.last_day(c) or pool.ends_on) >= pool.starts_on
    ]
    return max(rows, key=lambda c: (c.legal_entity_id == entity, c.starts_on), default=None)


def waiting(pool) -> int:
    """Journées des services qui partagent, encore sans validation : elles manqueraient."""
    count = 0
    for rule, first, last in _Rules(pool).spans(pool):
        if method_of(rule) == Method.OWN:
            continue
        for row in rule.departments.all():
            count += sum(
                sheet.status != TimesheetDay.Status.VALIDATED
                and not (sheet.away and not sheet.entries)
                for sheet in attendance.of_department(row.department, first, last)
            )
    return count


def _open_pool(establishment_id, pk, expected_version) -> TipPool:
    _place(establishment_id)
    TipPool.objects.get(pk=pk, establishment=establishment_id)
    pool = common.locked(TipPool, pk, expected_version)
    if pool.status != Status.COMPUTED:
        raise Refused("Ces pourboires sont déjà répartis.", code="REPARTITION_FIGEE")
    return pool


def recompute(establishment_id, pk, *, expected_version) -> TipPool:
    with transaction.atomic():
        pool = _open_pool(establishment_id, pk, expected_version)
        if pool.outlet_ref:
            pool.lines.all().delete()
            _gather(pool)
        _write_shares(pool)
        pool.version += 1
        pool.save()
        audit.record("tip_pool.compute", pool, after=_trace(pool))
        common.changed()
    return pool


def discard(establishment_id, pk, *, expected_version) -> None:
    """Annule un calcul : ses encaissements redeviennent à répartir."""
    with transaction.atomic():
        pool = _open_pool(establishment_id, pk, expected_version)
        audit.record("tip_pool.discard", pool, before=_trace(pool))
        pool.delete()
        common.changed()


def _moved(pool) -> bool:
    known = {s.employee_id: (s.minutes, s.parts, s.amount) for s in pool.shares.all()}
    if known != _computed(pool):
        return True
    refs = [r.payment_ref for r in pool.lines.all() if r.payment_ref and r.amount > 0]
    if not refs:
        return False
    from apps.pos.services import staffing

    return bool(staffing.taken_back(refs))


def is_own(rights, pool) -> bool:
    mine = rights.membership_id
    return mine is not None and pool.shares.filter(employee__membership=mine).exists()


def distribute(rights, establishment_id, pk, *, expected_version) -> TipPool:
    """Confirme et fige les parts ; elles partent à la paie et à la comptabilité."""
    with transaction.atomic():
        pool = _open_pool(establishment_id, pk, expected_version)
        if is_own(rights, pool):
            raise Refused(
                "Vous avez une part : une autre personne confirme cette répartition.",
                code="AUTO_VALIDATION_INTERDITE",
            )
        late = waiting(pool)
        if late:
            raise Refused(
                f"{late} journée(s) attendent une validation : ces heures manqueraient au partage.",
                code="FEUILLE_NON_VALIDEE",
            )
        if _moved(pool):
            raise Refused(STALE, code="CALCUL_PERIME")
        pool.status, pool.version = Status.DISTRIBUTED, pool.version + 1
        pool.distributed_at, pool.distributed_by_id = timezone.now(), current().user_id
        pool.save()
        audit.record("tip_pool.distribute", pool, after=_trace(pool))
        domain_events.publish(
            "hr.tips_distributed",
            {
                "pool_id": str(pool.pk),
                "establishment_id": str(establishment_id),
                "outlet_id": pool.outlet_ref and str(pool.outlet_ref),
                "starts_on": pool.starts_on.isoformat(),
                "ends_on": pool.ends_on.isoformat(),
                "amount": str(pool.amount),
                "currency": pool.currency,
            },
            producer="hr",
        )
        rows = pool.shares.filter(amount__gt=0, employee__membership__status="active")
        for member in rows.values_list("employee__membership", flat=True):
            notifications.notify(member, "employee.tips_shared", outlet=pool.outlet_name)
        common.changed()
    return pool


# Lecture.


def visible(establishment_id):
    return (
        TipPool.objects.filter(establishment=establishment_id)
        .select_related("establishment", "created_by", "distributed_by")
        .order_by("-ends_on", "-created_at")
    )


def methods(pool) -> list[str]:
    found = [method_of(rule) for rule, _, _ in _Rules(pool).spans(pool)]
    return list(dict.fromkeys(found))


def shares(pool):
    return pool.shares.select_related("employee").order_by(
        "-amount", "employee__last_name", "employee__first_name"
    )


def of_person(employee):
    """Ses propres parts, une fois réparties."""
    return (
        TipShare.objects.filter(employee=employee, amount__gt=0, pool__status=Status.DISTRIBUTED)
        .select_related("pool")
        .order_by("-pool__ends_on")
    )

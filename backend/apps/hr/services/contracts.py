"""Contrats et avenants : préparation, contrôles, signature, suspension et fin (3.3 à 3.6).

Un contrat signé est figé ; un avenant daté le change. Un contrôle légal qui échoue bloque la
signature : certains se passent outre avec un motif, tracé (RG-CTR-04), d'autres jamais.
"""

import calendar
import datetime

from django.db import transaction
from django.db.models import Q

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, LegalEntity
from apps.core.services import audit, domain_events, files, uploads
from apps.core.services.rights import EVERYWHERE

from ..models import (
    Contract,
    ContractKind,
    ContractSuspension,
    ContractVersion,
    EmployeeDocument,
    ListStatus,
    Position,
)
from . import common, leaving, payroll_locks, private, scope, social

VIEW, CREATE, SIGN, TERMINATE, SALARY = (
    f"employment_contract.{action}"
    for action in ("view", "create", "sign", "terminate", "view_salary")
)
Status = Contract.Status
RUNNING = (Status.ACTIVE, Status.SUSPENDED)
FROZEN = "Ce contrat est signé : préparez un avenant."
TERMS = ("position_id", "category", "weekly_hours", "weekly_days")
FREQUENCIES = ("mois", "semaine", "jour", "heure")
ONE_DAY = datetime.timedelta(days=1)


# Lecture.


def entities(rights, code=VIEW):
    """Sociétés employeurs des établissements où la personne exerce ce droit."""
    places = rights.scope(code)
    rows = LegalEntity.objects.all()
    if places == EVERYWHERE:
        return rows
    return rows.filter(pk__in=Establishment.objects.filter(pk__in=places).values("legal_entity_id"))


def visible(rights, code=VIEW):
    """Contrats des dossiers vus, avec les sociétés que la personne suit."""
    rows = Contract.objects.filter(legal_entity__in=entities(rights, code).values("pk"))
    return rows.filter(employee__in=scope.employees(rights, code).values("pk"))


def last_day(contract):
    return contract.ended_on or contract.ends_on


def terms(contract, day=None):
    """Conditions en vigueur ce jour : le dernier avenant signé qui a pris effet."""
    rows = [v for v in contract.versions.all() if v.number == 1 or v.signed_on]
    begun = [v for v in rows if day is None or v.effective_on <= day]
    return max(begun or rows[:1], key=lambda v: v.number)


def salary(version) -> dict | None:
    """En clair ; la consultation est journalisée, sans le montant."""
    audit.record("employment_contract.view_salary", version.contract)
    return common.unseal(version.salary_encrypted) if version.salary_encrypted else None


# Dates.


def add_months(day, count) -> datetime.date:
    year, month = divmod(day.year * 12 + day.month - 1 + count, 12)
    return day.replace(
        year=year, month=month + 1, day=min(day.day, calendar.monthrange(year, month + 1)[1])
    )


def _until(start, count, unit):
    """Dernier jour d'une durée qui commence ce jour."""
    if unit == Contract.TrialUnit.DAYS:
        return start + datetime.timedelta(days=count - 1)
    return add_months(start, count) - ONE_DAY


# Préparation.


def _terms(values, current_position=None) -> dict:
    clean = {field: values.get(field) for field in TERMS}
    clean["category"] = common.text(clean["category"])
    known = Position.objects.filter(pk=clean["position_id"])
    if clean["position_id"] != current_position:
        known = known.filter(status=ListStatus.ACTIVE)
    if not known.exists():
        raise Refused("Fonction inconnue ou archivée.", code="ELEMENT_INCONNU")
    if (clean["weekly_hours"] is None) == (clean["weekly_days"] is None):
        raise Refused(
            "Indiquez la durée du travail : des heures par semaine ou des jours par semaine.",
            code="DUREE_OBLIGATOIRE",
        )
    if clean["weekly_hours"] is not None and not 0 < clean["weekly_hours"] <= 168:
        raise Refused("Les heures par semaine ne sont pas possibles.", code="DUREE_INVALIDE")
    if clean["weekly_days"] is not None and not 0 < clean["weekly_days"] <= 7:
        raise Refused("Les jours par semaine vont jusqu'à 7.", code="DUREE_INVALIDE")
    return clean


def _seal_salary(value) -> str:
    if value is None:
        return ""
    if value["amount"] <= 0:
        raise Refused("Le salaire est positif.", code="SALAIRE_INVALIDE")
    return common.seal(
        {
            "amount": str(value["amount"]),
            "currency": value["currency"].upper(),
            "frequency": value["frequency"],
        }
    )


def _content(values) -> dict:
    kind, starts_on, ends_on = values["kind"], values["starts_on"], values.get("ends_on")
    reason = common.text(values.get("reason"))
    if kind == ContractKind.FIXED and not (ends_on and reason):
        raise Refused(
            "Un contrat à durée déterminée a un motif et un terme.", code="TERME_OBLIGATOIRE"
        )
    if kind == ContractKind.PERMANENT and ends_on:
        raise Refused("Un contrat à durée indéterminée n'a pas de terme.", code="TERME_INTERDIT")
    if ends_on and ends_on < starts_on:
        raise Refused("La fin précède le début.", code="PERIODE_INVALIDE")
    length = values.get("trial_length") or None
    unit = values.get("trial_unit") or Contract.TrialUnit.MONTHS
    trial_ends_on = _until(starts_on, length, unit) if length else None
    if trial_ends_on and ends_on and trial_ends_on > ends_on:
        raise Refused("L'essai dépasse le terme du contrat.", code="ESSAI_TROP_LONG")
    return {
        "kind": kind,
        "reason": reason,
        "starts_on": starts_on,
        "ends_on": ends_on,
        "trial_length": length,
        "trial_unit": unit,
        "trial_ends_on": trial_ends_on,
        "family_separated": bool(values.get("family_separated")),
        "needs_permit": bool(values.get("needs_permit")),
        "renews_id": values.get("renews_id"),
    }


def _renewed(employee, content, legal_entity_id, own=None) -> None:
    """Le contrat renouvelé : signé, du même salarié, dans la même société, et antérieur."""
    if not content["renews_id"]:
        return
    if content["kind"] != ContractKind.FIXED:
        raise Refused(
            "Seul un contrat à durée déterminée renouvelle un autre contrat.",
            code="RENOUVELLEMENT_INVALIDE",
        )
    found = employee.contracts.filter(
        pk=content["renews_id"],
        legal_entity_id=legal_entity_id,
        kind=ContractKind.FIXED,
        signed_on__isnull=False,
        starts_on__lt=content["starts_on"],
    ).exclude(status=Status.ABANDONED)
    if content["renews_id"] == own or not found.exists():
        raise Refused(
            "Le contrat renouvelé est un contrat signé et antérieur de la même société.",
            code="RENOUVELLEMENT_INVALIDE",
        )


def prepare(employee_id, rights, *, legal_entity_id, salary=None, **values) -> Contract:
    content = _content(values)
    with transaction.atomic():
        employee = common.open_file(employee_id)
        entity = (
            entities(rights, CREATE)
            .filter(pk=legal_entity_id, status=LegalEntity.Status.ACTIVE)
            .first()
        )
        if entity is None:
            raise Refused("Société inconnue ou archivée.", code="ELEMENT_INCONNU")
        _renewed(employee, content, legal_entity_id)
        contract = Contract.objects.create(
            employee=employee, legal_entity=entity, country=social.country(), **content
        )
        ContractVersion.objects.create(
            contract=contract,
            effective_on=contract.starts_on,
            salary_encrypted=_seal_salary(salary),
            **_terms(values),
        )
        # Le montant n'entre jamais dans le journal.
        audit.record(
            "employment_contract.create",
            contract,
            after={**_plain(content), "salary": salary is not None},
        )
        common.changed()
    return contract


def _plain(values) -> dict:
    return {field: common.plain(value) for field, value in values.items()}


def _draft(pk, expected_version) -> Contract:
    contract = common.locked(Contract, pk, expected_version)
    if contract.signed_on:
        raise Refused(FROZEN, code="CONTRAT_FIGE")
    if contract.status != Status.DRAFT:
        raise Refused("Ce contrat est abandonné.", code="CONTRAT_INACTIF")
    common.open_file(contract.employee_id)
    return contract


def update(pk, *, expected_version, **values) -> Contract:
    """Corrige un contrat en préparation. Sans `salary`, le montant enregistré reste."""
    content = _content(values)
    with transaction.atomic():
        contract = _draft(pk, expected_version)
        _renewed(contract.employee, content, contract.legal_entity_id, contract.pk)
        first = contract.versions.get()
        for field, value in {
            **_terms(values, first.position_id),
            "effective_on": content["starts_on"],
        }.items():
            setattr(first, field, value)
        if "salary" in values:
            first.salary_encrypted = _seal_salary(values["salary"])
        first.version += 1
        first.save()
        common.apply(contract, content, action="employment_contract.edit", message=FROZEN)
    return contract


# Contrôles.


def _issue(code, message, blocking=False) -> dict:
    return {"code": code, "message": message, "blocking": blocking}


def _missing(what) -> dict:
    return _issue(
        "PROFIL_SOCIAL_MANQUANT", f"Aucune règle validée ne fixe {what} : rien n'a été contrôlé."
    )


def _age(birth, day) -> int:
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))


def _signed(contract):
    """Autres contrats signés du salarié dans la même société."""
    rows = Contract.objects.filter(
        employee_id=contract.employee_id,
        legal_entity_id=contract.legal_entity_id,
        signed_on__isnull=False,
    )
    return rows.exclude(status=Status.ABANDONED).exclude(pk=contract.pk)


def _during(rows, starts_on, ends_on):
    """Contrats dont la période touche celle-ci."""
    rows = rows.filter(
        Q(ended_on__gte=starts_on)
        | Q(ended_on__isnull=True, ends_on__gte=starts_on)
        | Q(ended_on__isnull=True, ends_on__isnull=True)
    )
    return rows.filter(starts_on__lte=ends_on) if ends_on else rows


def _renewals(contract) -> int:
    count, row = 0, contract
    while row.renews_id:
        count, row = count + 1, row.renews
    return count


def _check_age(contract, rule) -> dict | None:
    known = private.birth_date(contract.employee_id)
    minimum = rule(social.MIN_AGE)
    if minimum is None:
        return _missing("l'âge minimal d'emploi")
    if known is None:
        return _issue(
            "NAISSANCE_INCONNUE",
            "La date de naissance manque dans les données privées : l'âge ne peut être vérifié.",
            True,
        )
    if _age(datetime.date.fromisoformat(known), contract.starts_on) < minimum:
        return _issue(
            "AGE_MINIMAL", f"Au premier jour, cette personne n'a pas {minimum} ans.", True
        )
    return None


def _check_fixed(contract, rule) -> list[dict]:
    found = []
    code = social.LENGTH_APART if contract.family_separated else social.LENGTH
    longest = rule(code)
    if longest is None:
        found.append(_missing("la durée maximale d'un contrat à durée déterminée"))
    elif contract.ends_on > _until(contract.starts_on, longest, Contract.TrialUnit.MONTHS):
        found.append(
            _issue("DUREE_CONTRAT_DEPASSEE", f"La durée dépasse le maximum de {longest} mois.")
        )
    most = rule(social.COUNT)
    if most is None:
        found.append(_missing("le nombre de contrats à durée déterminée"))
    else:
        number = _signed(contract).filter(kind=ContractKind.FIXED).count() + 1
        if number > most:
            found.append(
                _issue(
                    "NOMBRE_CONTRATS_DEPASSE",
                    f"Ce serait le contrat à durée déterminée n° {number} avec cette société, "
                    f"pour {most} au plus.",
                )
            )
    if contract.renews_id:
        most = rule(social.RENEWALS)
        if most is None:
            found.append(_missing("le nombre de renouvellements"))
        elif (number := _renewals(contract)) > most:
            found.append(
                _issue(
                    "RENOUVELLEMENT_DEPASSE",
                    f"Ce serait le renouvellement n° {number}, pour {most} au plus.",
                )
            )
    return found


def _outside(contract):
    """Affectations de cette période dans une autre société, sans contrat ni mise à disposition."""
    rows = contract.employee.assignments.filter(contract=None, seconded=False).exclude(
        establishment__legal_entity_id=contract.legal_entity_id
    )
    rows = rows.filter(Q(ends_on__isnull=True) | Q(ends_on__gte=contract.starts_on))
    end = last_day(contract)
    return rows.filter(starts_on__lte=end) if end else rows


def issues(contract, signed_on) -> list[dict]:
    """Ce qui s'oppose à la signature. Les règles sont celles du jour de la signature."""

    def rule(code):
        return social.value(
            code, country=contract.country, legal_entity_id=contract.legal_entity_id, day=signed_on
        )

    found = [_check_age(contract, rule)]
    if contract.needs_permit:
        permits = contract.employee.documents.filter(category=EmployeeDocument.Category.PERMIT)
        good = Q(expires_on__isnull=True) | Q(expires_on__gte=contract.starts_on)
        if not permits.filter(good).exists():
            found.append(
                _issue(
                    "PERMIS_MANQUANT",
                    "Classez d'abord au dossier un permis de travail valable au premier jour.",
                    True,
                )
            )
    if contract.trial_ends_on:
        longest = rule(social.TRIAL)
        if longest is None:
            found.append(_missing("la durée maximale de l'essai"))
        elif contract.trial_ends_on > _until(
            contract.starts_on, longest, Contract.TrialUnit.MONTHS
        ):
            found.append(
                _issue("ESSAI_TROP_LONG", f"L'essai dépasse le maximum de {longest} mois.", True)
            )
    if contract.kind == ContractKind.FIXED:
        found += _check_fixed(contract, rule)
    if _during(_signed(contract), contract.starts_on, contract.ends_on).exists():
        found.append(
            _issue(
                "CONTRAT_SIMULTANE", "Un autre contrat avec la même société couvre cette période."
            )
        )
    for row in _outside(contract).select_related("establishment"):
        found.append(
            _issue(
                "AFFECTATION_HORS_ENTITE",
                f"Cette personne travaille à « {row.establishment} », d'une autre société : "
                "passer outre enregistre une mise à disposition.",
            )
        )
    return [item for item in found if item]


# Signature.


def _signature_day(signed_on) -> None:
    if signed_on > common.today():
        raise Refused("La date de signature est à venir.", code="DATE_INVALIDE")


def _attach(content, name):
    if content is None:
        return None
    body, content_type, extension = uploads.checked(content)
    return files.store(body, name=f"{name}.{extension}", content_type=content_type)


def _link(contract) -> None:
    """Rattache les affectations déjà saisies à leur contrat (H2)."""
    rows = contract.employee.assignments.filter(contract=None)
    rows = rows.filter(Q(ends_on__isnull=True) | Q(ends_on__gte=contract.starts_on))
    end = last_day(contract)
    if end:
        rows = rows.filter(starts_on__lte=end)
    for row in rows.select_related("establishment"):
        row.contract = contract
        row.seconded = row.establishment.legal_entity_id != contract.legal_entity_id
        row.version += 1
        row.save()


def _begin(contract) -> None:
    """Le contrat commence : première embauche, sauf si un autre est déjà en cours."""
    others = contract.employee.contracts.filter(status__in=RUNNING).exclude(pk=contract.pk)
    if others.exists():
        return
    employee = contract.employee
    domain_events.publish(
        "hr.employee_hired",
        {
            "employee_id": str(employee.pk),
            "membership_id": str(employee.membership_id) if employee.membership_id else None,
            "legal_entity_id": str(contract.legal_entity_id),
            "starts_on": contract.starts_on.isoformat(),
        },
        producer="hr",
    )


def sign(pk, *, expected_version, signed_on, override_reason="", content=None) -> Contract:
    _signature_day(signed_on)
    with transaction.atomic():
        contract = _draft(pk, expected_version)
        leaving.refuse(contract.employee_id)
        found = issues(contract, signed_on)
        blocking = [item for item in found if item["blocking"]]
        reason = common.text(override_reason)
        if blocking or (found and not reason):
            first = (blocking or found)[0]
            raise Refused(first["message"], code=first["code"])
        codes = sorted({item["code"] for item in found})
        begun = contract.starts_on <= common.today()
        first = contract.versions.get()
        first.signed_on, first.signed_by_id = signed_on, current().user_id
        first.file = _attach(content, f"contrat-{contract.employee.number}")
        first.version += 1
        first.save()
        # Le motif sert seulement s'il y avait un obstacle.
        common.apply(
            contract,
            {
                "signed_on": signed_on,
                "signed_by_id": current().user_id,
                "override_codes": codes,
                "override_reason": reason if codes else "",
                "parallel": "CONTRAT_SIMULTANE" in codes,
                "status": Status.ACTIVE if begun else Status.DRAFT,
            },
            action="employment_contract.sign",
            message="Un autre contrat avec la même société couvre cette période.",
            code="CONTRAT_SIMULTANE",
        )
        _link(contract)
        if begun:
            _begin(contract)
        from . import journeys

        journeys.on_signed(contract)
    return contract


def attach(version_id, *, expected_version, content) -> ContractVersion:
    """Version signée jointe après coup ; elle ne se remplace pas."""
    with transaction.atomic():
        row = common.locked(ContractVersion, version_id, expected_version)
        if row.signed_on is None:
            raise Refused("Signez d'abord ces conditions.", code="CONTRAT_NON_SIGNE")
        if row.file_id:
            raise Refused("La version signée est déjà jointe.", code="CONTRAT_FIGE")
        row.file = _attach(content, f"contrat-{row.contract.employee.number}-{row.number}")
        row.version += 1
        row.save()
        audit.record("employment_contract.attach", row.contract, after={"number": row.number})
        common.changed()
    return row


def opened(version) -> None:
    """La version signée porte souvent le salaire : son ouverture se note."""
    audit.record(
        "employment_contract.view_file", version.contract, after={"number": version.number}
    )


# Avenants.


def _running(pk, expected_version) -> Contract:
    contract = common.locked(Contract, pk, expected_version)
    future = contract.status == Status.DRAFT and contract.signed_on
    if contract.status not in RUNNING and not future:
        raise Refused("Ce contrat n'est pas signé, ou il est terminé.", code="CONTRAT_INACTIF")
    return contract


def _effective(contract, effective_on) -> None:
    """Chaque avenant suit le précédent : l'ancienne valeur se lit toujours (RG-CTR-02)."""
    last = terms(contract)
    if effective_on <= last.effective_on:
        raise Refused(
            "La date d'effet suit le début du contrat et le dernier avenant.",
            code="DATE_EFFET_INVALIDE",
        )
    end = last_day(contract)
    if end and effective_on > end:
        raise Refused("La date d'effet dépasse la fin du contrat.", code="DATE_EFFET_INVALIDE")


def amend(pk, *, expected_version, effective_on, reason, **values) -> ContractVersion:
    """Prépare un avenant, ou corrige celui qui n'est pas signé. Sans `salary`, il est repris."""
    reason = common.needed(reason, "Indiquez l'objet de l'avenant.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        contract = _running(pk, expected_version)
        _effective(contract, effective_on)
        payroll_locks.refuse_closed(contract.legal_entity_id, effective_on)
        last = terms(contract)
        row = contract.versions.filter(signed_on=None).first() or ContractVersion(
            contract=contract, number=last.number + 1, salary_encrypted=last.salary_encrypted
        )
        for field, value in _terms(values, last.position_id).items():
            setattr(row, field, value)
        if "salary" in values:
            row.salary_encrypted = _seal_salary(values["salary"])
        row.effective_on, row.reason = effective_on, reason
        if not row._state.adding:
            row.version += 1
        row.save()
        audit.record(
            "employment_contract.amend",
            contract,
            after={"number": row.number, "effective_on": effective_on.isoformat()},
        )
        _touch(contract)
    return row


def _touch(contract) -> None:
    contract.version += 1
    contract.save(update_fields=["version", "updated_at"])
    common.changed()


def drop_amendment(pk, *, expected_version) -> None:
    with transaction.atomic():
        contract = _running(pk, expected_version)
        row = contract.versions.filter(signed_on=None).first()
        if row is None:
            raise Refused("Aucun avenant n'est en préparation.", code="AVENANT_ABSENT")
        audit.record("employment_contract.drop_amendment", contract, before={"number": row.number})
        row.delete()
        _touch(contract)


def sign_amendment(pk, *, expected_version, signed_on, content=None) -> ContractVersion:
    _signature_day(signed_on)
    with transaction.atomic():
        contract = _running(pk, expected_version)
        row = contract.versions.filter(signed_on=None).first()
        if row is None:
            raise Refused("Aucun avenant n'est en préparation.", code="AVENANT_ABSENT")
        _effective(contract, row.effective_on)
        payroll_locks.refuse_closed(contract.legal_entity_id, row.effective_on)
        before = terms(contract)
        row.signed_on, row.signed_by_id = signed_on, current().user_id
        row.file = _attach(content, f"avenant-{contract.employee.number}-{row.number}")
        row.version += 1
        row.save()
        audit.record(
            "employment_contract.sign_amendment",
            contract,
            before={field: common.plain(getattr(before, field)) for field in TERMS},
            after={
                **{field: common.plain(getattr(row, field)) for field in TERMS},
                "effective_on": row.effective_on.isoformat(),
                "salary_changed": before.salary_encrypted != row.salary_encrypted,
            },
        )
        _touch(contract)
    return row


# Suspension et fin.


def _move(contract, changes, action) -> None:
    common.apply(contract, changes, action=f"employment_contract.{action}", message=FROZEN)


def suspend(pk, *, expected_version, starts_on) -> Contract:
    with transaction.atomic():
        contract = common.locked(Contract, pk, expected_version)
        if contract.status != Status.ACTIVE:
            raise Refused("Seul un contrat actif se suspend.", code="CONTRAT_INACTIF")
        last = contract.suspensions.order_by("-starts_on").first()
        if not contract.starts_on <= starts_on <= common.today() or (
            last and starts_on < last.resumed_on
        ):
            raise Refused(
                "La suspension commence pendant le contrat, au plus tard aujourd'hui.",
                code="DATE_INVALIDE",
            )
        ContractSuspension.objects.create(contract=contract, starts_on=starts_on)
        _move(contract, {"status": Status.SUSPENDED}, "suspend")
    return contract


def resume(pk, *, expected_version, resumed_on) -> Contract:
    with transaction.atomic():
        contract = common.locked(Contract, pk, expected_version)
        if contract.status != Status.SUSPENDED:
            raise Refused("Ce contrat n'est pas suspendu.", code="CONTRAT_INACTIF")
        row = contract.suspensions.get(resumed_on=None)
        if not row.starts_on <= resumed_on <= common.today():
            raise Refused(
                "La reprise suit la suspension, au plus tard aujourd'hui.", code="DATE_INVALIDE"
            )
        row.resumed_on = resumed_on
        row.save()
        _move(contract, {"status": Status.ACTIVE}, "resume")
    return contract


def terminate(pk, *, expected_version, ended_on, end_reason="", by_departure=False) -> Contract:
    """Annonce la fin : le contrat court jusqu'à ce jour compris. Sans date, l'annonce est
    retirée. Le terme prévu n'a pas besoin d'être annoncé."""
    with transaction.atomic():
        contract = common.locked(Contract, pk, expected_version)
        if not by_departure:
            leaving.refuse(contract.employee_id)
        if contract.status not in RUNNING:
            raise Refused("Ce contrat n'est pas en cours.", code="CONTRAT_INACTIF")
        if ended_on is None:
            if contract.ended_on is None:
                raise Refused("Aucune fin n'est annoncée.", code="FIN_ABSENTE")
            end_reason = ""
        elif not end_reason:
            raise Refused("Indiquez le motif de la fin.", code="MOTIF_OBLIGATOIRE")
        elif ended_on < contract.starts_on or (contract.ends_on and ended_on > contract.ends_on):
            raise Refused(
                "La fin tombe pendant le contrat, au plus tard à son terme.", code="DATE_INVALIDE"
            )
        over = ended_on is not None and ended_on < common.today()
        common.apply(
            contract,
            {
                "ended_on": ended_on,
                "end_reason": end_reason,
                "status": Status.ENDED if over else contract.status,
            },
            action="employment_contract.terminate",
            message="Un autre contrat avec la même société couvre cette période.",
            code="CONTRAT_SIMULTANE",
        )
        if over:
            _close_suspension(contract)
    return contract


def _close_suspension(contract) -> None:
    contract.suspensions.filter(resumed_on=None).update(resumed_on=last_day(contract))


def abandon(pk, *, expected_version) -> Contract:
    """Contrat qui n'a pas commencé, signé ou non : il reste au dossier, sans effet."""
    with transaction.atomic():
        contract = common.locked(Contract, pk, expected_version)
        if contract.status != Status.DRAFT:
            raise Refused(
                "Ce contrat a commencé : enregistrez plutôt sa fin.", code="CONTRAT_ACTIF"
            )
        contract.employee.assignments.filter(contract=contract).update(
            contract=None, seconded=False
        )
        _move(contract, {"status": Status.ABANDONED}, "abandon")
        from . import journeys

        journeys.on_abandoned(contract)
    return contract


def follow() -> int:
    """Chaque heure : un contrat signé commence à sa date et finit le lendemain de son dernier
    jour. Rejouable sans effet."""
    today, count = common.today(), 0
    coming = Contract.objects.filter(
        status=Status.DRAFT, signed_on__isnull=False, starts_on__lte=today
    )
    over = Contract.objects.filter(status__in=RUNNING).filter(
        Q(ended_on__lt=today) | Q(ended_on__isnull=True, ends_on__lt=today)
    )
    for pk in coming.values_list("pk", flat=True):
        with transaction.atomic():
            contract = common.locked(Contract, pk)
            if contract.status == Status.DRAFT:
                _move(contract, {"status": Status.ACTIVE}, "start")
                _begin(contract)
                count += 1
    return count + _finish(over, today)


def _finish(rows, today) -> int:
    count = 0
    for pk in rows.values_list("pk", flat=True):
        with transaction.atomic():
            contract = common.locked(Contract, pk)
            end = last_day(contract)
            if contract.status not in RUNNING or end is None or end >= today:
                continue
            _move(
                contract,
                {
                    "ended_on": end,
                    "end_reason": contract.end_reason or Contract.EndReason.TERM,
                    "status": Status.ENDED,
                },
                "end",
            )
            _close_suspension(contract)
            count += 1
    return count


def close_over(employee) -> None:
    """Contrats dont le dernier jour est passé, sans attendre la tâche de l'heure."""
    _finish(employee.contracts.filter(status__in=RUNNING), common.today())


# Affectations.


def covering(employee, legal_entity_id, starts_on, ends_on, seconded):
    """Contrat d'une nouvelle affectation (RG-CTR-06). Sans contrat signé, rien à vérifier."""
    rows = employee.contracts.filter(signed_on__isnull=False).exclude(status=Status.ABANDONED)
    rows = list(_during(rows, starts_on, ends_on).order_by("starts_on"))
    if not rows:
        return None, False
    own = next((row for row in rows if row.legal_entity_id == legal_entity_id), None)
    if own:
        return own, False
    if not seconded:
        raise Refused(
            "Cet établissement relève d'une autre société que l'employeur : enregistrez une mise "
            "à disposition, ou signez d'abord un contrat avec cette société.",
            code="AFFECTATION_HORS_ENTITE",
        )
    return rows[0], True

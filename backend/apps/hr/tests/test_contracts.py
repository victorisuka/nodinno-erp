"""Contrats : préparation, contrôles, signature figée, avenants, fins (3.3 à 3.6)."""

import datetime
import re
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction

from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, DomainEvent, LegalEntity
from apps.core.services import establishments, modules
from apps.hr.models import Assignment, Contract, ContractVersion
from apps.hr.services import (
    assignments,
    common,
    contracts,
    employees,
    lists,
    papers,
    private,
    social,
)

from .test_employees import refused

pytestmark = pytest.mark.django_db
D = datetime.date
LONG_AGO = D(2000, 1, 1)
DAY = datetime.timedelta(days=1)
PDF = b"%PDF-1.4 essai"
PAY = {"amount": Decimal("450.00"), "currency": "usd", "frequency": "mois"}


def tells_pay(found) -> bool:
    """Le montant de PAY s'y lit ; « 450 » au milieu d'un identifiant aléatoire ne compte pas."""
    return re.search(r"\b450\b", str(found)) is not None


@pytest.fixture
def law(site):
    """Règles d'essai, validées pour ce pays ; aucune n'est une valeur légale."""

    def rule(code, value, valid_from=LONG_AGO, **more):
        return social.add(code=code, value=value, valid_from=valid_from, source="Essai", **more)

    rule("min_age", 18)
    rule("trial_max_months", 6)
    rule("fixed_term_max_months", 24)
    rule("fixed_term_max_months_separated", 12)
    rule("fixed_term_max_count", 2)
    rule("fixed_term_max_renewals", 1)
    return rule


@pytest.fixture
def marie(site):
    return site.hire(birth_date=D(1990, 5, 1))


def prepare(site, employee, **values):
    values = {
        "kind": "duree_indeterminee",
        "starts_on": D(2026, 1, 1),
        "position_id": site.maid.pk,
        "weekly_hours": Decimal("45"),
        "legal_entity_id": site.tenant.entity.pk,
        **values,
    }
    return contracts.prepare(employee.pk, site.rights, **values)


def fixed(site, employee, starts_on, ends_on, **values):
    return prepare(
        site,
        employee,
        kind="duree_determinee",
        reason="Saison",
        starts_on=starts_on,
        ends_on=ends_on,
        **values,
    )


def sign(contract, **values):
    contract.refresh_from_db()
    values = {"signed_on": common.today(), "expected_version": contract.version, **values}
    return contracts.sign(contract.pk, **values)


def codes(contract):
    return [item["code"] for item in contracts.issues(contract, common.today())]


# Préparation.


def test_the_form_refuses_what_makes_no_sense(site, marie):
    refused("TERME_OBLIGATOIRE", prepare, site, marie, kind="duree_determinee")
    refused("TERME_INTERDIT", prepare, site, marie, ends_on=D(2027, 1, 1))
    refused("DUREE_OBLIGATOIRE", prepare, site, marie, weekly_hours=None)
    refused("DUREE_OBLIGATOIRE", prepare, site, marie, weekly_days=Decimal("6"))
    refused("DUREE_INVALIDE", prepare, site, marie, weekly_hours=Decimal("200"))
    refused("SALAIRE_INVALIDE", prepare, site, marie, salary={**PAY, "amount": Decimal("0")})
    row = prepare(site, marie, starts_on=D(2026, 1, 31), trial_length=1, trial_unit="mois")
    assert row.trial_ends_on == D(2026, 2, 27)
    assert prepare(site, marie, trial_length=15, trial_unit="jours").trial_ends_on == D(2026, 1, 15)


def test_a_draft_changes_and_keeps_its_salary_when_not_given(site, marie):
    row = prepare(site, marie, salary=PAY)
    sealed = row.versions.get().salary_encrypted
    assert not tells_pay(sealed)
    assert tells_pay({"amount": "450.00"}) and tells_pay({"amount": 450})
    values = {
        "kind": "duree_indeterminee",
        "starts_on": D(2026, 2, 1),
        "position_id": site.cook.pk,
        "weekly_days": Decimal("6"),
    }
    contracts.update(row.pk, expected_version=1, **values)
    first = row.versions.get()
    assert (first.salary_encrypted, first.position_id) == (sealed, site.cook.pk)
    assert (first.effective_on, first.weekly_hours) == (D(2026, 2, 1), None)
    contracts.update(row.pk, expected_version=2, salary=None, **values)
    assert row.versions.get().salary_encrypted == ""
    assert not tells_pay(list(AuditLog.objects.values_list("before", "after")))


# Contrôles à la signature.


def test_without_a_profile_nothing_is_assumed(site, marie):
    """Aucune loi n'est supposée : signer demande un motif, qui reste au contrat."""
    row = fixed(site, marie, D(2026, 1, 1), D(2036, 1, 1))
    assert set(codes(row)) == {"PROFIL_SOCIAL_MANQUANT"}
    refused("PROFIL_SOCIAL_MANQUANT", sign, row)
    signed = sign(row, override_reason="Règles vérifiées sur papier")
    assert signed.override_codes == ["PROFIL_SOCIAL_MANQUANT"]
    log = AuditLog.objects.get(action="employment_contract.sign")
    assert log.after["override_reason"] == "Règles vérifiées sur papier"


def test_length_number_and_renewals_are_limited(site, law, marie):
    first = fixed(site, marie, D(2020, 1, 1), D(2021, 12, 31))
    assert codes(first) == []
    sign(first)
    contracts.follow()
    assert codes(fixed(site, marie, D(2022, 1, 1), D(2024, 1, 1))) == ["DUREE_CONTRAT_DEPASSEE"]
    apart = fixed(site, marie, D(2022, 1, 1), D(2023, 1, 1), family_separated=True)
    assert codes(apart) == ["DUREE_CONTRAT_DEPASSEE"]
    second = fixed(site, marie, D(2022, 1, 1), D(2022, 12, 31), renews_id=first.pk)
    sign(second)
    contracts.follow()
    third = fixed(site, marie, D(2023, 1, 1), D(2023, 6, 30), renews_id=second.pk)
    assert codes(third) == ["NOMBRE_CONTRATS_DEPASSE", "RENOUVELLEMENT_DEPASSE"]
    refused("NOMBRE_CONTRATS_DEPASSE", sign, third)
    assert sign(third, override_reason="Accord du conseil").override_codes == [
        "NOMBRE_CONTRATS_DEPASSE",
        "RENOUVELLEMENT_DEPASSE",
    ]


def test_age_and_permit_cannot_be_overridden(site, law):
    young = site.hire("Paul", "Jeune", birth_date=D(2009, 1, 1))
    row = prepare(site, young)
    refused("AGE_MINIMAL", sign, row, override_reason="Tant pis")
    unknown = site.hire("Luc", "Sans date")
    row = prepare(site, unknown, needs_permit=True)
    assert codes(row) == ["NAISSANCE_INCONNUE", "PERMIS_MANQUANT"]
    refused("NAISSANCE_INCONNUE", sign, row, override_reason="Tant pis")
    private.write(unknown.pk, expected_version=0, birth_date=D(1980, 1, 1))
    paper = {"category": "permis_travail", "name": "Permis", "content": PDF}
    papers.add(unknown.pk, expires_on=D(2025, 12, 31), **paper)
    refused("PERMIS_MANQUANT", sign, row, override_reason="Tant pis")
    papers.add(unknown.pk, expires_on=D(2027, 12, 31), **paper)
    assert sign(row).status == "actif"


def test_trial_is_capped_by_the_profile(site, law, marie):
    assert codes(prepare(site, marie, trial_length=6)) == []
    row = prepare(site, marie, trial_length=7)
    refused("ESSAI_TROP_LONG", sign, row, override_reason="Tant pis")


def test_the_rule_of_the_signature_day_counts_and_a_company_may_have_its_own(site, law):
    entity = site.tenant.entity.pk
    law("min_age", 16, valid_from=D(2026, 1, 1))
    law("min_age", 21, legal_entity_id=entity, valid_from=D(2026, 6, 1))

    def value(day, legal_entity_id=entity):
        return social.value(
            "min_age", country=social.country(), legal_entity_id=legal_entity_id, day=day
        )

    assert [value(D(1999, 1, 1)), value(D(2025, 12, 31)), value(D(2026, 5, 31))] == [None, 18, 16]
    assert [value(D(2026, 6, 1)), value(D(2026, 6, 1), None)] == [21, 16]


def test_a_validated_rule_never_changes(site, law):
    row = law("fixed_term_max_count", 3, valid_from=D(2027, 1, 1))
    refused("REGLE_CHEVAUCHANTE", law, "fixed_term_max_count", 4, valid_from=D(2027, 1, 1))
    with pytest.raises(Refused, match="source"):
        social.add(code="min_age", value=1, valid_from=D(2030, 1, 1), source=" ")
    with pytest.raises(IntegrityError), transaction.atomic():
        type(row).objects.filter(pk=row.pk).update(value=9)
    social.withdraw(row.pk)
    refused("REGLE_RETIREE", social.withdraw, row.pk)
    law("fixed_term_max_count", 4, valid_from=D(2027, 1, 1))


# Contrat signé.


def test_a_signed_contract_is_frozen_even_in_the_base(site, law, marie):
    row = sign(prepare(site, marie), content=PDF)
    assert (row.status, row.versions.get().file.content_type) == ("actif", "application/pdf")
    refused(
        "CONTRAT_FIGE",
        contracts.update,
        row.pk,
        expected_version=row.version,
        kind="stage",
        starts_on=row.starts_on,
        position_id=site.maid.pk,
        weekly_hours=1,
    )
    for sql in (
        "UPDATE hr_contract SET kind = 'stage'",
        "DELETE FROM hr_contractversion",
        "UPDATE hr_contractversion SET weekly_hours = 1",
        "UPDATE hr_contractversion SET file_id = NULL",
    ):
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql)
    assert DomainEvent.objects.filter(kind="hr.employee_hired").count() == 1


def test_the_signed_copy_may_come_later_once(site, law, marie):
    row = sign(prepare(site, marie))
    first = row.versions.get()
    contracts.attach(first.pk, expected_version=first.version, content=PDF)
    refused(
        "CONTRAT_FIGE", contracts.attach, first.pk, expected_version=first.version + 1, content=PDF
    )


def test_a_future_contract_waits_then_starts_and_ends(site, law, marie, monkeypatch):
    today = common.today()
    row = sign(fixed(site, marie, today + 5 * DAY, today + 40 * DAY))
    assert (row.status, contracts.follow()) == ("preparation", 0)
    assert not DomainEvent.objects.filter(kind="hr.employee_hired").exists()

    def on(day):
        monkeypatch.setattr(common, "today", lambda: day)
        count = contracts.follow()
        row.refresh_from_db()
        return count, row.status, row.end_reason

    assert on(today + 5 * DAY) == (1, "actif", "")
    assert DomainEvent.objects.filter(kind="hr.employee_hired").count() == 1
    assert on(today + 40 * DAY) == (0, "actif", "")
    assert on(today + 41 * DAY) == (1, "termine", "terme")
    assert row.ended_on == today + 40 * DAY and contracts.follow() == 0


def test_two_contracts_with_one_company_need_a_reason(site, law, marie):
    sign(prepare(site, marie))
    other = prepare(site, marie, starts_on=D(2026, 6, 1), weekly_hours=Decimal("10"))
    refused("CONTRAT_SIMULTANE", sign, other)
    assert sign(other, override_reason="Extra du dimanche").parallel
    # La base refuse ce que le service aurait laissé passer.
    third = prepare(site, marie, starts_on=D(2026, 7, 1))
    with pytest.raises(IntegrityError), transaction.atomic():
        Contract.objects.filter(pk=third.pk).update(signed_on=D(2026, 7, 1))


def test_an_announced_end_waits_for_its_day_and_can_be_withdrawn(site, law, marie):
    row, today = sign(prepare(site, marie)), common.today()

    def end(day, reason="demission"):
        row.refresh_from_db()
        return contracts.terminate(
            row.pk, expected_version=row.version, ended_on=day, end_reason=reason
        )

    refused("MOTIF_OBLIGATOIRE", end, today, "")
    refused("DATE_INVALIDE", end, D(2025, 1, 1))
    assert end(today + 10 * DAY).status == "actif"
    assert end(None).ended_on is None
    refused("FIN_ABSENTE", end, None)
    employee = marie
    employee.assignments.update(ends_on=today - DAY)
    archive = {"expected_version": employee.version, "archived": True}
    refused("CONTRAT_EN_COURS", employees.set_archived, employee.pk, **archive)
    assert end(today - DAY).status == "termine"
    refused("CONTRAT_INACTIF", end, today)
    employee.refresh_from_db()
    employees.set_archived(employee.pk, expected_version=employee.version, archived=True)


def test_suspension_asks_no_reason(site, law, marie):
    row, today = sign(prepare(site, marie)), common.today()
    row = contracts.suspend(row.pk, expected_version=row.version, starts_on=today - 3 * DAY)
    assert row.status == "suspendu"
    refused(
        "DATE_INVALIDE",
        contracts.resume,
        row.pk,
        expected_version=row.version,
        resumed_on=today - 4 * DAY,
    )
    row = contracts.resume(row.pk, expected_version=row.version, resumed_on=today)
    assert (row.status, row.suspensions.get().resumed_on) == ("actif", today)


def test_only_a_contract_that_has_not_begun_is_abandoned(site, law, marie):
    today = common.today()
    row = sign(prepare(site, marie, starts_on=today + DAY))
    assert Assignment.objects.get(employee=marie).contract_id == row.pk
    contracts.abandon(row.pk, expected_version=row.version)
    assert Assignment.objects.get(employee=marie).contract_id is None
    running = sign(prepare(site, marie))
    refused("CONTRAT_ACTIF", contracts.abandon, running.pk, expected_version=running.version)


# Avenants.


def test_an_amendment_keeps_the_old_value(site, law, marie):
    row = sign(prepare(site, marie, salary=PAY))

    def amend(day, **values):
        row.refresh_from_db()
        values = {"position_id": site.cook.pk, "weekly_hours": Decimal("30"), **values}
        return contracts.amend(
            row.pk, expected_version=row.version, effective_on=day, reason="Promotion", **values
        )

    refused("DATE_EFFET_INVALIDE", amend, row.starts_on)
    amend(D(2026, 3, 1))
    draft = amend(D(2026, 4, 1), salary={**PAY, "amount": Decimal("500.00")})
    assert (draft.number, ContractVersion.objects.count()) == (2, 2)
    # Pas signé : il ne vaut encore rien.
    assert contracts.terms(row).number == 1
    row.refresh_from_db()
    contracts.sign_amendment(row.pk, expected_version=row.version, signed_on=common.today())
    row = Contract.objects.get(pk=row.pk)
    before, after = contracts.terms(row, D(2026, 3, 31)), contracts.terms(row, D(2026, 4, 1))
    assert (before.position_id, after.position_id) == (site.maid.pk, site.cook.pk)
    assert [contracts.salary(v)["amount"] for v in (before, after)] == ["450.00", "500.00"]
    log = AuditLog.objects.get(action="employment_contract.sign_amendment")
    assert (log.after["salary_changed"], log.before["weekly_hours"]) == (True, "45.00")
    refused("DATE_EFFET_INVALIDE", amend, D(2026, 4, 1))
    amend(D(2026, 5, 1))
    row.refresh_from_db()
    contracts.drop_amendment(row.pk, expected_version=row.version)
    assert contracts.terms(Contract.objects.get(pk=row.pk)).number == 2


# Société employeur et affectations.


@pytest.fixture
def other_company(site):
    entity = LegalEntity.objects.create(
        legal_name="Autre société",
        legal_form="SARL",
        head_office_address="Rue 2",
        accounting_currency="CDF",
    )
    place = establishments.create(
        code="TROIS", name="Troisième hôtel", address="Rue 3", legal_entity_id=entity.pk
    )
    modules.activate(place.pk, "hr")
    establishments.activate(place.pk)
    return lists.create_department(place.pk, name="Salle")


def test_an_assignment_leaves_the_company_only_if_seconded(site, law, marie, other_company):
    row = sign(prepare(site, marie))
    values = {
        "department_id": other_company.pk,
        "position_id": site.maid.pk,
        "starts_on": common.today(),
        "is_main": False,
    }
    refused("AFFECTATION_HORS_ENTITE", assignments.add, marie, site.rights, **values)
    lent = assignments.add(marie, site.rights, seconded=True, **values)
    assert (lent.contract_id, lent.seconded) == (row.pk, True)


def test_signing_says_when_someone_already_works_for_another_company(
    site, law, marie, other_company
):
    assignments.add(
        marie,
        site.rights,
        department_id=other_company.pk,
        position_id=site.maid.pk,
        starts_on=common.today(),
        is_main=False,
    )
    row = prepare(site, marie)
    assert codes(row) == ["AFFECTATION_HORS_ENTITE"]
    sign(row, override_reason="Prêt à la société sœur")
    linked = Assignment.objects.order_by("starts_on").values_list("contract_id", "seconded")
    assert list(linked) == [(row.pk, False), (row.pk, True)]

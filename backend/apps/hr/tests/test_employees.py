"""Dossiers, matricules, affectations, comptes (spécifications RH, 3)."""

import datetime

import pytest
from django.db import IntegrityError, connection, transaction

from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Membership
from apps.core.services.legal_entities import VersionConflict
from apps.hr.models import Department, Employee
from apps.hr.services import accounts, assignments, common, employees, lists

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


def refused(code, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == code
    return str(error.value.detail)


def move(site, employee, department=None, position=None, **values):
    values.setdefault("starts_on", common.today())
    return assignments.add(
        employee,
        site.rights,
        department_id=(department or site.floors).pk,
        position_id=(position or site.maid).pk,
        **values,
    )


# Matricule et doublons.


def test_numbers_are_given_or_kept_and_never_reused(site):
    assert site.hire().number == "S00001"
    assert site.hire("Paul", "Kabila", number="S00002").number == "S00002"
    assert site.hire("Jean", "Mukendi").number == "S00003"  # Déjà pris à la main : passé.
    assert site.hire("Luc", "Bemba", number=" HL-7 ").number == "HL-7"
    refused("MATRICULE_EXISTANT", site.hire, "Zoé", "Tshala", number="HL-7")
    with pytest.raises(IntegrityError, match="figé|frozen|number"), transaction.atomic():
        Employee.objects.filter(number="HL-7").update(number="HL-8")


def test_same_name_is_reported_unless_birth_dates_differ(site):
    born = datetime.date(1990, 5, 1)
    first = site.hire("Marie", "Ilunga", birth_date=born)
    with pytest.raises(employees.Duplicate) as error:
        site.hire("ILUNGA", "Màrie", birth_date=born)
    found = error.value.candidates[0]
    assert (found["id"], found["same_birth_date"]) == (first.pk, True)
    with pytest.raises(employees.Duplicate) as error:
        site.hire("Marie", "Ilunga")  # Date inconnue : à vérifier par une personne.
    assert error.value.candidates[0]["same_birth_date"] is False
    assert site.hire("Marie", "Ilunga", birth_date=born + DAY).number == "S00002"
    assert site.hire("Marie", "Ilunga", force=True).number == "S00003"


def test_names_and_phone_are_checked(site):
    refused("NOM_OBLIGATOIRE", site.hire, "  ", "Ilunga")
    refused("TELEPHONE_INVALIDE", site.hire, phone="12")
    employee = site.hire(phone="0812345678")
    assert employee.phone == "+243812345678"
    employees.update(employee.pk, expected_version=1, first_name="Maria", last_name="Ilunga")
    with pytest.raises(VersionConflict):
        employees.update(employee.pk, expected_version=1, first_name="x", last_name="y")
    log = AuditLog.objects.get(action="employee.edit")
    assert log.after == {"name": "Maria Ilunga", "phone_changed": True}
    assert "812345678" not in str(AuditLog.objects.values_list("before", "after"))


# Affectations.


def test_a_new_main_assignment_ends_the_previous_one(site):
    employee = site.hire()
    start = common.today() + 10 * DAY
    move(site, employee, site.kitchen, site.cook, starts_on=start)
    old, new = employee.assignments.order_by("starts_on")
    assert (old.ends_on, new.ends_on) == (start - DAY, None)
    assert assignments.current(employee, common.today()) == old
    assert assignments.current(employee, start) == new


def test_overlaps_are_refused(site):
    employee = site.hire()
    today = common.today()
    refused(
        "AFFECTATION_CHEVAUCHANTE",
        move,
        site,
        employee,
        site.kitchen,
        starts_on=datetime.date(2025, 12, 1),
    )
    refused("AFFECTATION_CHEVAUCHANTE", move, site, employee, is_main=False)
    second = move(site, employee, site.kitchen, site.cook, is_main=False, ends_on=today)
    values = {"position_id": site.cook.pk, "starts_on": today, "ends_on": None}
    refused(
        "AFFECTATION_CHEVAUCHANTE",
        assignments.update,
        second.pk,
        expected_version=1,
        is_main=True,
        **values,
    )
    refused("PERIODE_INVALIDE", move, site, employee, ends_on=today - DAY)
    assignments.update(second.pk, expected_version=1, is_main=False, **values)
    second.refresh_from_db()
    assert (second.ends_on, second.version) == (None, 2)


def test_the_only_assignment_is_never_removed(site):
    employee = site.hire()
    first = employee.assignments.get()
    refused("DERNIERE_AFFECTATION", assignments.remove, first.pk, expected_version=1)
    second = move(site, employee, site.kitchen, site.cook, is_main=False)
    assignments.remove(second.pk, expected_version=1)
    assert employee.assignments.get() == first


def test_the_database_keeps_an_assignment_in_the_house_of_its_department(site, elsewhere):
    row = site.hire().assignments.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        type(row).objects.filter(pk=row.pk).update(establishment=elsewhere.establishment_id)
        connection.check_constraints()
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


# Archivage.


def test_archive_needs_no_work_and_no_team(site):
    employee = site.hire()
    lists.update_department(
        site.floors.pk, expected_version=1, name="Étages", manager_id=employee.pk
    )
    archive = employees.set_archived
    refused("AFFECTATION_EN_COURS", archive, employee.pk, expected_version=1, archived=True)
    row = employee.assignments.get()
    assignments.update(
        row.pk,
        expected_version=1,
        position_id=row.position_id,
        starts_on=row.starts_on,
        ends_on=common.today() - DAY,
        is_main=True,
    )
    refused("CHEF_DE_SERVICE", archive, employee.pk, expected_version=1, archived=True)
    lists.update_department(site.floors.pk, expected_version=2, name="Étages", manager_id=None)
    archive(employee.pk, expected_version=1, archived=True)
    refused("DOSSIER_ARCHIVE", move, site, employee)
    values = {"position_id": row.position_id, "starts_on": row.starts_on, "ends_on": None}
    refused(
        "DOSSIER_ARCHIVE",
        assignments.update,
        row.pk,
        expected_version=2,
        is_main=True,
        **values,
    )
    # Réembauché : même dossier, même matricule (RG-SAL-04).
    archive(employee.pk, expected_version=2, archived=False)
    move(site, employee)
    assert employees.search(site.rights).get().number == "S00001"


# Services et fonctions.


def test_lists_refuse_doubles_and_used_rows(site, elsewhere):
    refused("CODE_EXISTANT", lists.create_department, site.pk, name="CUISINE")
    refused("CODE_EXISTANT", lists.create_position, name="cuisinier")
    employee = site.hire()
    for archive, row in (
        (lists.archive_department, site.floors),
        (lists.archive_position, site.maid),
    ):
        refused("AFFECTATION_EN_COURS", archive, row.pk, expected_version=1, archived=True)
    lists.archive_department(site.kitchen.pk, expected_version=1, archived=True)
    refused("ELEMENT_INCONNU", site.hire, "Zoé", "Tshala", site.kitchen)
    # Un chef dirige un service de l'établissement où il travaille.
    refused(
        "CHEF_INVALIDE",
        lists.update_department,
        elsewhere.pk,
        expected_version=1,
        name="Étages",
        manager_id=employee.pk,
    )
    assert Department.objects.filter(manager=None).count() == 3


# Compte.


def test_linking_feeds_the_core_and_serves_once(site):
    employee, other = site.hire(), site.hire("Paul", "Kabila")
    member = site.chief
    accounts.link(employee.pk, expected_version=1, membership_id=member.pk)
    member.refresh_from_db()
    assert (member.employee_number, member.job_title) == ("S00001", "Femme de chambre")
    refused("COMPTE_DEJA_LIE", accounts.link, other.pk, expected_version=1, membership_id=member.pk)
    assert member.pk not in {row.pk for row in accounts.free()}
    lists.update_position(site.maid.pk, expected_version=1, name="Valet ou femme de chambre")
    member.refresh_from_db()
    assert member.job_title == "Valet ou femme de chambre"
    move(site, employee, site.kitchen, site.cook)
    member.refresh_from_db()
    assert member.job_title == "Cuisinier"
    accounts.link(employee.pk, expected_version=2, membership_id=None)
    member.refresh_from_db()
    assert (member.employee_number, member.status) == ("", "active")


def test_invitation_gives_no_role(site):
    employee = site.hire()
    accounts.invite(employee.pk, expected_version=1, email="marie@example.test")
    employee.refresh_from_db()
    member = Membership.objects.get(pk=employee.membership_id)
    assert (member.status, member.employee_number) == ("invitee", "S00001")
    from apps.core.models import RoleAssignment

    assert not RoleAssignment.objects.filter(membership=member).exists()
    refused(
        "COMPTE_DEJA_LIE",
        accounts.invite,
        employee.pk,
        expected_version=2,
        email="autre@example.test",
    )

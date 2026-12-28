"""Planning : préparation, contrôles, publication, versions, renforts (section 4)."""

import datetime
import threading
from decimal import Decimal

import pytest
from django.db import IntegrityError, connections, transaction

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import rights
from apps.hr.models import Schedule, ScheduleNotice, Shift, StaffingNeed
from apps.hr.services import (
    accounts,
    assignments,
    common,
    contracts,
    lists,
    planning,
    planning_checks,
    publishing,
    social,
)

from .conftest import acting, open_site
from .test_employees import refused

pytestmark = pytest.mark.django_db
T, DAY = datetime.time, datetime.timedelta(days=1)


@pytest.fixture
def week():
    """La semaine qui commence dans deux semaines : ni passée, ni tardive."""
    return planning.monday(common_today()) + 14 * DAY


def common_today():
    return datetime.datetime.now(datetime.UTC).date()


class Board:
    """Raccourcis d'un planning d'essai, au nom du directeur du locataire."""

    def __init__(self, site, week):
        self.site, self.week, self.rights = site, week, site.rights
        self.maria = site.hire("Maria", "Ilunga")
        self.paul = site.hire("Paul", "Kabila", site.kitchen, site.cook)

    def draft(self, week=None, department=None, **values):
        return planning.prepare(
            self.rights,
            department_id=(department or self.site.floors).pk,
            week=week or self.week,
            **values,
        )

    def put(self, schedule, day=0, starts=7, ends=15, who="maria", pause=0, **values):
        employee = getattr(self, who) if who else None
        return planning.add(
            self.rights,
            schedule.pk,
            day=schedule.week + day * DAY,
            starts=T(starts),
            ends=T(ends),
            break_minutes=pause,
            employee_id=employee and employee.pk,
            position_id=self.site.maid.pk,
            **values,
        )[0]

    def publish(self, schedule, reason="Essai", by=None):
        schedule.refresh_from_db()
        return publishing.publish(
            by or self.rights,
            schedule.pk,
            expected_version=schedule.version,
            override_reason=reason,
        )

    def found(self, schedule):
        return {i["code"]: i for i in planning_checks.review(schedule)}


@pytest.fixture
def desk(site, week):
    return Board(site, week)


def rule(code, value):
    return social.add(code=code, value=value, valid_from=datetime.date(2000, 1, 1), source="Essai")


def sign(site, employee, signed_on=None, **values):
    values = {
        "legal_entity_id": site.tenant.entity.pk,
        "kind": "duree_indeterminee",
        "starts_on": datetime.date(2026, 1, 1),
        "position_id": site.maid.pk,
        "weekly_hours": Decimal("45"),
        **values,
    }
    row = contracts.prepare(employee.pk, site.rights, **values)
    return contracts.sign(
        row.pk,
        expected_version=1,
        signed_on=signed_on or common_today(),
        override_reason="Essai",
    )


# Brouillon et horaires.


def test_a_night_belongs_to_the_day_it_starts(desk):
    schedule = desk.draft()
    shift = desk.put(schedule, day=6, starts=22, ends=6, pause=30)
    assert shift.work_date == desk.week + 6 * DAY
    assert planning.minutes(shift) == 7 * 60 + 30  # 5.5
    refused("DATE_INVALIDE", desk.put, schedule, day=7)
    refused("HORAIRE_INVALIDE", desk.put, schedule, starts=7, ends=7)
    refused("HORAIRE_INVALIDE", desk.put, schedule, starts=7, ends=8, pause=60)


def test_a_split_pattern_places_two_shifts(desk, site):
    parts = [
        {"starts": T(11), "ends": T(15), "break_minutes": 0},
        {"starts": T(18), "ends": T(22), "break_minutes": 15},
    ]
    pattern = planning.create_pattern(site.pk, name="Coupure", letter="c", segments=parts)
    refused(
        "CODE_EXISTANT",
        planning.create_pattern,
        site.pk,
        name="coupure",
        letter="X",
        segments=parts,
    )
    refused(
        "HORAIRE_INVALIDE",
        planning.create_pattern,
        site.pk,
        name="Autre",
        letter="X",
        segments=list(reversed(parts)),
    )
    schedule = desk.draft()
    rows = planning.add(
        desk.rights,
        schedule.pk,
        day=desk.week,
        employee_id=desk.maria.pk,
        position_id=site.maid.pk,
        pattern_id=pattern.pk,
    )
    assert [(r.letter, planning.minutes(r)) for r in rows] == [("C", 240), ("C", 225)]
    rule("min_rest_hours", 11)
    assert "REPOS_INSUFFISANT" not in desk.found(schedule)  # Trois heures de coupure : normal.


def test_a_cycle_fills_several_weeks_and_skips_what_is_taken(desk, site):
    part = [{"starts": T(7), "ends": T(15), "break_minutes": 0}]
    pattern = planning.create_pattern(site.pk, name="Matin", letter="M", segments=part)
    desk.put(desk.draft(), day=2)
    values = {
        "department_id": site.floors.pk,
        "employee_id": desk.maria.pk,
        "pattern_id": pattern.pk,
        "position_id": site.maid.pk,
        "first_day": desk.week,
        "work_days": 6,
        "rest_days": 1,
    }
    done = planning.fill(desk.rights, until=desk.week + 13 * DAY, **values)
    assert done == {"placed": 11, "skipped": 1}
    assert Schedule.objects.filter(status="brouillon").count() == 2
    assert not Shift.objects.filter(work_date=desk.week + 6 * DAY).exists()
    refused("PERIODE_INVALIDE", planning.fill, desk.rights, until=desk.week + 70 * DAY, **values)


def test_copying_a_week_keeps_hours_and_frees_who_has_left(desk, site):
    source = desk.draft()
    desk.put(source, starts=22, ends=6)
    desk.put(source, day=1, who=None)
    need = {"starts": T(7), "ends": T(15), "required": 2}
    planning.set_needs(desk.rights, site.floors.pk, [desk.week], [need])
    job = desk.maria.assignments.get()
    assignments.update(
        job.pk,
        expected_version=job.version,
        position_id=job.position_id,
        starts_on=job.starts_on,
        ends_on=desk.week + 7 * DAY,
        is_main=True,
    )
    after = desk.draft(week=desk.week + 7 * DAY, copy_from=desk.week)
    rows = list(after.shifts.order_by("starts_at"))
    assert [r.employee_id for r in rows] == [desk.maria.pk, None]
    assert rows[0].starts_at - source.shifts.order_by("starts_at")[0].starts_at == 7 * DAY
    assert StaffingNeed.objects.filter(work_date=after.week).get().required == 2
    refused("PLANNING_EXISTANT", desk.draft, week=after.week, copy_from=desk.week)
    refused(
        "PLANNING_ABSENT", desk.draft, week=after.week + 7 * DAY, copy_from=after.week + 21 * DAY
    )
    refused("SEMAINE_INVALIDE", desk.draft, week=desk.week + DAY)


# Contrôles.


def test_overlap_blocks_even_in_another_department(desk, site):
    kitchen = desk.draft(department=site.kitchen)
    desk.put(kitchen, starts=6, ends=10, who="paul")
    desk.publish(kitchen)
    floors = desk.draft()
    desk.put(floors, starts=9, ends=12, who="paul")
    found = desk.found(floors)["CRENEAU_CHEVAUCHANT"]
    assert found["level"] == "blocage" and "autre planning" in found["message"]
    refused("CRENEAU_CHEVAUCHANT", desk.publish, floors)
    # Même en contournant le service, la base refuse.
    with pytest.raises(IntegrityError), transaction.atomic():
        floors.shifts.update(in_force=True)


def test_back_to_back_shifts_are_allowed(desk):
    schedule = desk.draft()
    desk.put(schedule, starts=6, ends=10)
    desk.put(schedule, starts=10, ends=14)
    assert "CRENEAU_CHEVAUCHANT" not in desk.found(schedule)
    desk.publish(schedule)


def test_short_rest_needs_a_reason_kept_with_the_schedule(desk):
    rule("min_rest_hours", 11)
    schedule = desk.draft()
    desk.put(schedule, starts=14, ends=22)
    desk.put(schedule, day=1, starts=7, ends=15)
    found = desk.found(schedule)["REPOS_INSUFFISANT"]
    assert "9 h de repos au lieu de 11 h" in found["message"] and "09:00" in found["message"]
    refused("CONTRAT_ABSENT", desk.publish, schedule, reason="  ")
    row = desk.publish(schedule, reason="Remplacement")
    assert row.override_codes == ["CONTRAT_ABSENT", "REPOS_INSUFFISANT"]
    assert row.override_reason == "Remplacement" and row.published_by_id
    log = AuditLog.objects.filter(action="schedule.publish").get()
    assert log.after["override_reason"] == "Remplacement"


def test_rest_and_days_off_are_checked_across_weeks(desk):
    rule("min_rest_hours", 11)
    first = desk.draft()
    for day in range(3, 7):
        desk.put(first, day=day, starts=14, ends=22)
    desk.publish(first)
    after = desk.draft(week=desk.week + 7 * DAY)
    for day in range(2):
        desk.put(after, day=day, starts=7, ends=15)
    found = desk.found(after)
    assert found["REPOS_INSUFFISANT"]["day"] == after.week
    assert "REPOS_HEBDOMADAIRE_ABSENT" not in found  # Six jours de suite.
    desk.put(after, day=2, starts=7, ends=15)
    assert desk.found(after)["REPOS_HEBDOMADAIRE_ABSENT"]["level"] == "alerte"


def test_a_missing_rule_is_said_never_assumed(desk):
    schedule = desk.draft()
    for day in range(6):
        desk.put(schedule, day=day, starts=6, ends=16)
    issues = planning_checks.review(schedule)
    missing = [i for i in issues if i["code"] == "PROFIL_SOCIAL_MANQUANT"]
    assert len(missing) == 2 and {i["level"] for i in missing} == {"avertissement"}
    assert "SEMAINE_LONGUE" not in desk.found(schedule)
    rule("weekly_normal_hours", 45)
    assert "60 h prévues, dont 15 h" in desk.found(schedule)["SEMAINE_LONGUE"]["message"]


def test_contract_dates_block(desk, site):
    schedule = desk.draft()
    desk.put(schedule, day=3)
    assert desk.found(schedule)["CONTRAT_ABSENT"]["level"] == "alerte"
    contract = sign(site, desk.maria)
    assert "CONTRAT_ABSENT" not in desk.found(schedule)
    contracts.terminate(
        contract.pk,
        expected_version=contract.version,
        ended_on=desk.week + 2 * DAY,
        end_reason="demission",
    )
    assert desk.found(schedule)["CONTRAT_INACTIF"]["level"] == "blocage"
    refused("CONTRAT_INACTIF", desk.publish, schedule)


def test_a_suspended_person_is_only_absent(desk, site):
    contract = sign(site, desk.maria)
    contracts.suspend(contract.pk, expected_version=contract.version, starts_on=common.today())
    schedule = desk.draft()
    desk.put(schedule)
    found = desk.found(schedule)["SALARIE_ABSENT"]
    assert found["level"] == "blocage" and found["message"].startswith("Maria Ilunga est absent le")


def test_daily_workers_are_counted_over_two_months(desk, site):
    rule("daily_worker_max_days", 8)
    sign(site, desk.maria, kind="journalier")
    first = desk.draft()
    desk.put(first)
    desk.put(first, day=2)
    assert "SEUIL_JOURNALIER" not in desk.found(first)
    desk.put(first, day=4)
    assert desk.found(first)["SEUIL_JOURNALIER"]["level"] == "avertissement"
    desk.publish(first)
    after = desk.draft(week=desk.week + 7 * DAY)
    for day in range(5):
        desk.put(after, day=day)
    assert desk.found(after)["SEUIL_JOURNALIER"]["level"] == "alerte"


def test_need_counts_the_least_covered_moment(desk, site):
    schedule = desk.draft()
    desk.put(schedule, starts=7, ends=12)
    desk.put(schedule, starts=11, ends=15, who="paul")
    desk.put(schedule, starts=7, ends=15, who=None)

    def need(starts, ends, required, position=None):
        row = {"starts": T(starts), "ends": T(ends), "required": required}
        planning.set_needs(
            desk.rights,
            site.floors.pk,
            [desk.week],
            [{**row, "position_id": position and position.pk}],
        )
        return planning.needs(site.floors, desk.week, list(schedule.shifts.all()))[0]["covered"]

    assert need(7, 15, 2) == 1
    assert need(11, 12, 2) == 2
    assert need(14, 16, 1) == 0
    assert need(7, 12, 1, site.cook) == 0
    found = desk.found(schedule)
    assert "Il manque 1 Cuisinier" in found["BESOIN_NON_COUVERT"]["message"]
    assert found["CRENEAU_A_POURVOIR"]["level"] == "avertissement"
    desk.publish(schedule)  # Un besoin non couvert n'empêche pas de publier.


# Publication et versions.


def test_a_published_schedule_changes_only_by_a_new_version(desk, site):
    accounts.link(desk.maria.pk, expected_version=1, membership_id=site.boss.pk)
    first = desk.draft()
    shift = desk.put(first)
    desk.publish(first)
    refused("PLANNING_FIGE", desk.put, first, day=1)
    refused("PLANNING_FIGE", planning.remove, desk.rights, shift.pk)
    for sql in (
        lambda: Shift.objects.filter(pk=shift.pk).update(break_minutes=5),
        lambda: Shift.objects.filter(pk=shift.pk).delete(),
        lambda: Schedule.objects.filter(pk=first.pk).update(override_reason="x"),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            sql()
    second = desk.draft()
    assert second.number == 2 and second.shifts.count() == 1
    refused("PLANNING_INCHANGE", desk.publish, second)
    desk.put(second, day=1, who="paul")
    desk.publish(second)
    first.refresh_from_db()
    assert first.status == "remplace" and first.shifts.count() == 1
    assert Shift.objects.filter(in_force=True).count() == 2
    # Maria n'est prévenue qu'une fois : la seconde version ne change rien pour elle.
    kinds = Notification.objects.filter(membership=site.boss, kind__startswith="employee.sched")
    assert [n.kind for n in kinds] == ["employee.schedule_published"]
    assert [n.employee_id for n in second.notices.all()] == [desk.paul.pk]
    assert DomainEvent.objects.filter(kind="hr.schedule_published").count() == 2


def test_a_late_change_waits_for_a_confirmation(desk, site):
    accounts.link(desk.maria.pk, expected_version=1, membership_id=site.boss.pk)
    tomorrow = common.today() + DAY
    schedule = desk.draft(week=planning.monday(tomorrow))
    desk.put(schedule, day=tomorrow.weekday(), starts=20, ends=23)
    desk.publish(schedule)
    notice = ScheduleNotice.objects.get()
    assert notice.late and notice.seen_at is None
    assert Notification.objects.filter(kind="employee.schedule_late").count() == 1
    assert publishing.unseen(site.floors, schedule.week).count() == 1


def test_the_draft_must_be_the_one_checked(desk):
    schedule = desk.draft()
    desk.put(schedule)
    with pytest.raises(common.VersionConflict):
        publishing.publish(desk.rights, schedule.pk, expected_version=1)
    schedule.refresh_from_db()
    planning.discard(desk.rights, schedule.pk, expected_version=schedule.version)
    assert not Schedule.objects.exists()
    refused("PLANNING_INCHANGE", desk.publish, desk.draft())


@pytest.mark.django_db(transaction=True)
def test_fifty_overlapping_publications_only_one_wins(tenants, week):
    """16.1 : une personne, cinquante plannings, un seul créneau en vigueur."""
    tenant, drafts = tenants[0], []
    ids = {"organisation_id": tenant.organisation.id, "user_id": tenant.user.id}
    with tenant_context(**ids):
        site = open_site(tenant)
        desk = Board(site, week)
        for n in range(50):
            place = lists.create_department(site.pk, name=f"Service {n}")
            schedule = desk.draft(department=place)
            desk.put(schedule, starts=7, ends=15)
            schedule.refresh_from_db()
            drafts.append((schedule.pk, schedule.version))
    results, gate = [], threading.Barrier(10)

    def attempt(mine):
        try:
            gate.wait()
            for pk, version in mine:
                try:
                    with tenant_context(**ids):
                        publishing.publish(
                            rights.for_membership(site.tenant.membership.pk),
                            pk,
                            expected_version=version,
                            override_reason="Essai",
                        )
                    results.append("ok")
                except Refused as error:
                    results.append(error.detail.code)
        except Exception as error:  # noqa: BLE001
            results.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(drafts[i::10],)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("ok") == 1, results
    assert results.count("CRENEAU_CHEVAUCHANT") == 49, results


# Droits et renforts.


@pytest.fixture
def chiefs(desk, site):
    """Chloé dirige les étages, Dan la cuisine."""
    desk.chloe = site.hire("Chloé", "Mbuyi")
    desk.dan = site.hire("Dan", "Kasa", site.kitchen, site.cook)
    accounts.link(desk.chloe.pk, expected_version=1, membership_id=site.chief.pk)
    site.other = site.person("dan", "chef_de_service")
    accounts.link(desk.dan.pk, expected_version=1, membership_id=site.other.pk)
    for place, name, head in (
        (site.floors, "Étages", desk.chloe),
        (site.kitchen, "Cuisine", desk.dan),
    ):
        lists.update_department(place.pk, expected_version=1, name=name, manager_id=head.pk)
    return desk


def test_a_chief_plans_only_the_own_department(chiefs, api, site, week):
    day = week.isoformat()
    seen = api(site.chief, "get", "shift-options")
    assert [(d["name"], d["can_plan"]) for d in seen["departments"]] == [("Étages", True)]
    body = {"department_id": str(site.kitchen.pk), "week": day}
    assert api(site.chief, "post", "schedules", body, status=409)["code"] == "ELEMENT_INCONNU"
    api(site.chief, "get", f"schedules?department={site.kitchen.pk}&week={day}", status=404)
    made = api(site.other, "post", "schedules", body, status=201)["shown"]["id"]
    for method, path, sent in (
        ("get", f"schedules/{made}/check", None),
        ("get", f"schedules/{made}/document", None),
        ("delete", f"schedules/{made}?version=1", None),
        ("post", f"schedules/{made}/publish", {"version": 1}),
    ):
        api(site.chief, method, path, sent, status=404)


def test_a_loan_waits_for_the_usual_chief(chiefs, api, site, week):
    body = {"department_id": str(site.floors.pk), "week": week.isoformat()}
    board = api(site.chief, "post", "schedules", body, status=201)
    assert {p["name"] for p in board["others"]} == {"Paul Kabila", "Dan Kasa"}
    made = board["shown"]["id"]
    shift = {
        "employee_id": str(chiefs.paul.pk),
        "position_id": str(site.maid.pk),
        "day": week.isoformat(),
        "starts": "07:00",
        "ends": "15:00",
    }
    board = api(site.chief, "post", f"schedules/{made}/shifts", shift, status=201)
    assert board["shifts"][0]["waits_agreement"]
    pk = board["shifts"][0]["id"]
    codes = [i["code"] for i in api(site.chief, "get", f"schedules/{made}/check")["issues"]]
    assert codes[0] == "RENFORT_SANS_ACCORD"
    # Celui qui demande ne s'accorde rien à lui-même.
    assert api(site.chief, "get", "loans") == []
    api(site.chief, "post", f"loans/{pk}", {"accepted": True}, status=404)
    assert Notification.objects.filter(membership=site.other, kind="employee.loan_asked").exists()
    assert [row["employee"] for row in api(site.other, "get", "loans")] == ["Paul Kabila"]
    api(site.other, "post", f"loans/{pk}", {"accepted": True}, status=204)
    codes = [i["code"] for i in api(site.chief, "get", f"schedules/{made}/check")["issues"]]
    assert "RENFORT_SANS_ACCORD" not in codes
    # Déplacer le créneau redemande l'accord ; refusé, il redevient à pourvoir.
    board = api(site.chief, "patch", f"shifts/{pk}", {**shift, "ends": "16:00"})
    assert board["shifts"][0]["waits_agreement"]
    api(site.other, "post", f"loans/{pk}", {"accepted": False}, status=204)
    assert Shift.objects.get(pk=pk).employee_id is None
    assert Notification.objects.filter(membership=site.chief, kind="employee.loan_refused").exists()


def test_a_director_publishes_but_does_not_plan(chiefs, api, site, week):
    body = {"department_id": str(site.floors.pk), "week": week.isoformat()}
    made = api(site.head, "post", "schedules", body, status=201)["shown"]["id"]
    api(site.boss, "post", "schedules", body, status=403)
    seen = api(site.boss, "get", f"schedules?department={site.floors.pk}&week={week}")
    assert seen["shown"]["id"] == made and not seen["can_plan"] and seen["can_publish"]
    assert seen["others"] == []


def test_override_is_a_separate_right(chiefs, site):
    schedule = chiefs.draft()
    chiefs.put(schedule)

    class NoOverride:
        def __init__(self, held):
            self.held = held

        def __getattr__(self, name):
            return getattr(self.held, name)

        def has(self, code, place=None):
            return code != planning.OVERRIDE and self.held.has(code, place)

    refused("ALERTE_SANS_DROIT", chiefs.publish, schedule, by=NoOverride(chiefs.rights))
    with acting(site.chief):
        chiefs.publish(schedule, by=rights.for_membership(site.chief.pk))


def test_the_printed_sheet_never_says_why(chiefs, api, site, week):
    contract = sign(site, chiefs.maria)
    contracts.suspend(contract.pk, expected_version=contract.version, starts_on=common.today())
    schedule = chiefs.draft()
    chiefs.put(schedule, who="chloe", letter="m")
    board = api(site.chief, "get", f"schedules?department={site.floors.pk}&week={week}")
    maria = next(p for p in board["people"] if p["name"] == "Maria Ilunga")
    assert len(maria["away"]) == 7
    assert board["shifts"][0]["letter"] == "M"
    sheet = api(site.chief, "get", f"schedules/{schedule.pk}/document")
    assert sheet.content.startswith(b"%PDF")


def test_another_person_publishes_the_next_version(desk, site):
    """La première version garde son auteur ; la suivante a le sien."""
    first = desk.draft()
    desk.put(first)
    desk.publish(first)
    with acting(site.boss):
        held = rights.for_membership(site.boss.pk)
        second = desk.draft()
        desk.put(second, day=1)
        desk.publish(second, by=held)
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == ("remplace", "publie")
    assert (first.published_by_id, second.published_by_id) == (
        site.tenant.user.id,
        site.boss.user_id,
    )


def test_another_person_moves_a_signed_contract(desk, site):
    contract = sign(site, desk.maria)
    kept = rule("min_age", 18)
    with acting(site.head):
        contract = contracts.suspend(
            contract.pk, expected_version=contract.version, starts_on=common.today()
        )
        contracts.attach(
            contract.versions.get().pk,
            expected_version=contract.versions.get().version,
            content=b"%PDF-1.4",
        )
        social.withdraw(kept.pk)
    kept.refresh_from_db()
    assert contract.status == "suspendu" and kept.withdrawn

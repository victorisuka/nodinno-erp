"""Congés et absences : compteurs, demandes, accords, planning et confidentialité (section 6)."""

import datetime
import random
import threading
from decimal import Decimal

import pytest
from django.db import IntegrityError, connections, transaction

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import parameters, rights
from apps.hr.models import (
    AbsenceType,
    LeaveMovement,
    LeaveRequest,
    Schedule,
    Shift,
    StaffingNeed,
)
from apps.hr.services import absences, accounts, common, contracts, leaves, lists, planning
from apps.hr.services import leave_counters as counters

from .conftest import acting, open_site
from .test_employees import refused
from .test_own import accounts_without_role
from .test_planning import Board, rule
from .test_planning import sign as sign_on

pytestmark = pytest.mark.django_db
D, DAY = datetime.date, datetime.timedelta(days=1)
TODAY = D(2026, 6, 10)  # Un mercredi.


class Desk:
    """Marie travaille aux Étages, dirigés par Chloé ; Marie et Chloé ont un compte."""

    def __init__(self, site):
        self.site = site
        self.marie = site.hire("Marie", "Ilunga")
        self.paul = site.hire("Paul", "Kabila")
        self.member = accounts_without_role("marie")
        accounts.link(self.marie.pk, expected_version=1, membership_id=self.member.pk)
        self.lead = site.hire("Chloé", "Mbuyi")
        accounts.link(self.lead.pk, expected_version=1, membership_id=site.chief.pk)
        lists.update_department(
            site.floors.pk, expected_version=1, name="Étages", manager_id=self.lead.pk
        )
        self.marie.refresh_from_db()
        self.head, self.boss, self.chief = (
            rights.for_membership(m.pk) for m in (site.head, site.boss, site.chief)
        )

    def type(self, code):
        return absences.types().get(code=code)

    def ask(self, first, last=None, code="conge_annuel"):
        with acting(self.member):
            return leaves.ask(
                self.marie, type_id=self.type(code).pk, starts_on=first, ends_on=last or first
            )

    def enter(self, first, last=None, code="conge_annuel", who=None):
        return leaves.enter(
            self.site.rights,
            employee_id=(who or self.marie).pk,
            type_id=self.type(code).pk,
            starts_on=first,
            ends_on=last or first,
        )

    def act(self, name, row, by="head", **values):
        member = getattr(self.site, by)
        row.refresh_from_db()
        with acting(member):
            return getattr(leaves, name)(
                getattr(self, by), row.pk, expected_version=row.version, **values
            )

    def grant(self, row):
        """Tous les accords nécessaires."""
        row = self.act("approve", row, "head")
        return row if row.status == "approuvee" else self.act("approve", row, "boss")

    def give(self, days, who=None, counter="conge_annuel"):
        return counters.adjust(
            (who or self.marie).pk,
            counter=counter,
            kind="reprise",
            days=Decimal(days),
            effective_on=D(2026, 1, 1),
            reason="Ancien registre",
        )

    def line(self, who=None, counter="conge_annuel"):
        found = counters.balance((who or self.marie).pk, counter)
        return tuple(float(found[k]) for k in ("earned", "taken", "waiting", "available"))


@pytest.fixture
def desk(site, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: TODAY)
    rule("leave_days_per_week", 6)
    return Desk(site)


def sign(site, employee, **values):
    return sign_on(site, employee, signed_on=TODAY, **values)


def at(monkeypatch, day):
    monkeypatch.setattr(common, "today", lambda: day)


# Compteurs.


def test_the_example_of_the_specifications(desk, site, monkeypatch):
    """6.3 : 4 repris, 9 acquis, 6 pris, 1 rendu, 5 en attente : 3 disponibles."""
    rule("annual_leave_days_per_year", 18)
    sign(site, desk.marie)
    counters.adjust(
        desk.marie.pk,
        counter="conge_annuel",
        kind="reprise",
        days=Decimal(4),
        effective_on=D(2026, 1, 1),
        reason="Ancien registre",
    )
    at(monkeypatch, D(2026, 7, 1))
    assert counters.accrue() == 6
    assert counters.accrue() == 0  # RG-CGE-02
    assert desk.line() == (13, 0, 0, 13)
    row = desk.grant(desk.ask(D(2026, 7, 8), D(2026, 7, 14)))
    assert row.days == 6 and desk.line() == (13, 0, 6, 7)
    at(monkeypatch, D(2026, 7, 8))
    assert counters.follow_taken() == 1 and counters.follow_taken() == 0
    assert desk.line() == (13, 6, 0, 7)
    desk.act("cancel", row, "head", back_on=D(2026, 7, 14))
    assert desk.line() == (13, 5, 0, 8)
    desk.ask(D(2026, 7, 20), D(2026, 7, 24))
    assert desk.line() == (13, 5, 5, 3)
    balances = [float(line["balance"]) for line in counters.listing(desk.marie.pk, "conge_annuel")]
    assert balances == [4, 5.5, 7, 8.5, 10, 11.5, 13, 7, 8]


def test_nothing_is_earned_without_a_validated_rule(desk, site):
    sign(site, desk.marie)
    assert counters.accrue() == 0 and not counters.ready()
    rule("annual_leave_days_per_year", 18)
    assert counters.ready() and counters.accrue() == 5  # Janvier à mai : juin n'est pas fini.


def test_only_whole_months_of_permanent_staff_count(desk, site):
    rule("annual_leave_days_per_year", 12)
    contract = sign(site, desk.marie, starts_on=D(2026, 1, 15))
    sign(site, desk.paul, kind="journalier")
    contracts.suspend(contract.pk, expected_version=contract.version, starts_on=D(2026, 5, 10))
    counters.accrue()
    months = LeaveMovement.objects.order_by("month").values_list("month", flat=True)
    assert list(months) == [D(2026, 2, 1), D(2026, 3, 1), D(2026, 4, 1)]


def test_seniority_adds_a_day_a_year(desk, site):
    rule("annual_leave_days_per_year", 12)
    rule("annual_leave_seniority_years", 5)
    sign(site, desk.marie, starts_on=D(2016, 3, 1))
    counters.accrue()
    found = dict(LeaveMovement.objects.values_list("month", "days"))
    assert found[D(2026, 2, 1)] == Decimal("1.08")  # 13 jours : neuf ans révolus.
    assert found[D(2026, 3, 1)] == Decimal("1.17")  # 14 jours : dix ans.


def test_a_movement_never_changes(desk):
    row = desk.give(4)
    for change in (lambda: LeaveMovement.objects.filter(pk=row.pk).update(days=9), row.delete):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()
    refused("COMPTEUR_OUVERT", desk.give, 2)
    common_values = {"counter": "conge_annuel", "effective_on": TODAY}
    fix = counters.adjust
    pk = desk.marie.pk
    refused(
        "MOTIF_REQUIS", fix, pk, kind="ajustement", days=Decimal(1), reason=" ", **common_values
    )
    refused(
        "MOUVEMENT_INTERDIT", fix, pk, kind="pris", days=Decimal(1), reason="x", **common_values
    )
    fix(pk, kind="ajustement", days=Decimal("-1.5"), reason="Erreur de reprise", **common_values)
    assert desk.line() == (2.5, 0, 0, 2.5)


def test_a_thousand_random_movements_add_up(desk):
    """16.2 : le solde affiché est la somme des mouvements."""
    draw, total, rows = random.Random(7), Decimal(0), []  # noqa: S311
    for _ in range(1000):
        days = Decimal(draw.randint(-300, 300)) / 100
        total += days
        rows.append(
            LeaveMovement(
                organisation_id=desk.marie.organisation_id,
                employee=desk.marie,
                counter="conge_annuel",
                kind=draw.choice(["ajustement", "pris", "rendu"]),
                days=days,
                effective_on=D(2026, 1, 1) + draw.randint(0, 150) * DAY,
            )
        )
        if rows[-1].kind == "pris":
            rows[-1].request = None
    LeaveMovement.objects.bulk_create(rows)
    assert counters.balance(desk.marie.pk, "conge_annuel")["available"] == total
    assert counters.listing(desk.marie.pk, "conge_annuel")[-1]["balance"] == total


# Décompte et contrôles.


def test_days_follow_the_social_profile(desk):
    absences.add_holiday(day=D(2026, 6, 30), name="Indépendance")
    count = counters.count
    leave, sick = desk.type("conge_annuel"), desk.type("maladie")
    first, last = D(2026, 6, 26), D(2026, 7, 2)  # Vendredi à jeudi, un dimanche, un férié.
    assert count(desk.marie.pk, leave, desk.site.pk, first, last) == 5
    assert count(desk.marie.pk, sick, desk.site.pk, first, last) == 7
    refused("AUCUN_JOUR", count, desk.marie.pk, leave, desk.site.pk, D(2026, 6, 28), D(2026, 6, 28))


def test_leave_is_refused_without_a_counting_rule(site, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: TODAY)
    desk = Desk(site)
    desk.give(10)
    refused("REGLE_ABSENTE", desk.ask, D(2026, 6, 15))
    assert desk.ask(D(2026, 6, 15), code="formation").days == 1


def test_a_request_beyond_the_balance_is_refused(desk, site):
    refused("SOLDE_INSUFFISANT", desk.ask, D(2026, 6, 15))
    desk.give(3)
    desk.ask(D(2026, 6, 15), D(2026, 6, 16))
    refused("SOLDE_INSUFFISANT", desk.ask, D(2026, 6, 22), D(2026, 6, 23))  # Un seul reste.
    parameters.update(
        "etablissement",
        values={"hr.leave_advance_days": 1},
        establishment=site.tenant.establishment,
    )
    assert desk.ask(D(2026, 6, 22), D(2026, 6, 23)).days == 2


def test_dates_quota_and_seniority(desk, site):
    desk.give(10)
    refused("PERIODE_INVALIDE", desk.ask, D(2026, 6, 16), D(2026, 6, 15))
    refused("DATE_PASSEE", desk.ask, D(2026, 6, 9))
    refused("SANS_AFFECTATION", desk.enter, D(2025, 6, 9), None, "formation")
    birth = absences.create_type(name="Naissance", max_days=2, family=True)
    values = {"type_id": birth.pk, "starts_on": D(2026, 6, 15)}
    refused("QUOTA_DEPASSE", leaves.ask, desk.marie, ends_on=D(2026, 6, 17), **values)
    assert leaves.ask(desk.marie, ends_on=D(2026, 6, 16), **values).days == 2
    rule("annual_leave_min_months", 12)
    sign(site, desk.marie)
    refused("DROIT_NON_OUVERT", desk.ask, D(2026, 6, 22))


def test_an_absence_stays_within_the_contract(desk, site):
    end = D(2026, 6, 30)
    sign(site, desk.marie, kind="duree_determinee", ends_on=end, reason="Saison")
    refused("HORS_CONTRAT", desk.ask, end, end + DAY, "formation")
    assert desk.ask(end, code="formation").status == "soumise"


def test_preview_says_why_and_stores_nothing(desk):
    desk.give(3)
    values = {"type_id": desk.type("conge_annuel").pk, "starts_on": D(2026, 6, 15)}
    found = leaves.preview(desk.marie, ends_on=D(2026, 6, 16), **values)
    assert (found["days"], found["available"], found["left"], found["code"]) == (2, 3, 1, "")
    found = leaves.preview(desk.marie, ends_on=D(2026, 6, 20), **values)
    assert found["left"] == -3 and found["code"] == "SOLDE_INSUFFISANT" and found["message"]
    assert not LeaveRequest.objects.exists()


def test_a_closed_period_never_stops_sickness_or_family(desk):
    desk.give(10)
    values = {"starts_on": D(2026, 7, 1), "ends_on": D(2026, 7, 31), "reason": "Haute saison"}
    period = absences.close(desk.site.pk, **values)
    refused("PERIODE_FERMEE", desk.ask, D(2026, 6, 29), D(2026, 7, 1))
    for code in ("maladie", "evenement_familial", "maternite"):
        row = desk.ask(D(2026, 7, 6), code=code)
        desk.act("refuse", row, reason="Essai")
    absences.remove(type(period), period.pk)
    assert desk.ask(D(2026, 7, 6)).status == "soumise"


def test_the_maximum_of_absent_people_is_kept_until_the_answer(desk):
    values = {"starts_on": D(2026, 6, 1), "ends_on": None, "max_absent": 1, "reason": "Effectif"}
    absences.close(desk.site.pk, department_id=desk.site.floors.pk, **values)
    first = desk.enter(D(2026, 6, 15), D(2026, 6, 17), "formation")
    second = desk.enter(D(2026, 6, 17), D(2026, 6, 18), "formation", desk.paul)
    desk.act("approve", first)
    refused("ABSENTS_TROP_NOMBREUX", desk.act, "approve", second)
    refused("ABSENTS_TROP_NOMBREUX", desk.enter, D(2026, 6, 16), None, "sans_solde", desk.paul)


# Accords.


def test_the_chief_answers_alone_under_the_threshold(desk):
    desk.give(10)
    row = desk.ask(D(2026, 6, 15), D(2026, 6, 19))
    assert row.days == 5 and not row.needs_second
    assert Notification.objects.get(kind="employee.leave_asked").membership_id == desk.site.chief.pk
    assert desk.act("approve", row, "chief").status == "approuvee"
    told = Notification.objects.get(kind="employee.leave_approved")
    assert told.membership_id == desk.member.pk
    refused("DEMANDE_CLOSE", desk.act, "approve", row)


def test_a_long_leave_needs_two_different_people(desk):
    desk.give(10)
    row = desk.ask(D(2026, 6, 15), D(2026, 6, 20))
    assert row.needs_second
    row = desk.act("approve", row, "chief")
    assert row.status == "soumise" and row.first_by_id == desk.site.chief.user_id
    refused("SECOND_ACCORD_REQUIS", desk.act, "approve", row, "chief")
    asked = Notification.objects.filter(kind="employee.leave_second")
    assert {n.membership_id for n in asked} >= {desk.site.head.pk, desk.site.boss.pk}
    assert desk.site.chief.pk not in {n.membership_id for n in asked}
    assert desk.act("approve", row, "boss").status == "approuvee"
    refused("SECOND_ACCORD_REQUIS", desk.act, "cancel", row, "chief")  # RG-CGE-06
    assert desk.act("cancel", row, "head").status == "annulee"
    assert desk.line() == (10, 0, 0, 10)


def test_the_same_person_does_not_give_both_agreements(desk):
    row = desk.enter(D(2026, 6, 15), D(2026, 6, 25), "formation")
    desk.act("approve", row, "head")
    refused("APPROBATION_PROPRE", desk.act, "approve", row, "head")


def test_nobody_answers_their_own_request(desk):
    with acting(desk.site.chief):
        row = leaves.ask(
            desk.lead, type_id=desk.type("formation").pk, starts_on=TODAY + DAY, ends_on=TODAY + DAY
        )
    for action, values in (("approve", {}), ("refuse", {"reason": "x"}), ("cancel", {})):
        refused("APPROBATION_PROPRE", desk.act, action, row, "chief", **values)
    told = Notification.objects.filter(kind="employee.leave_asked")
    assert desk.site.chief.pk not in {n.membership_id for n in told} and told.exists()
    refused(
        "APPROBATION_PROPRE",
        leaves.enter,
        desk.chief,
        employee_id=desk.lead.pk,
        type_id=desk.type("formation").pk,
        starts_on=TODAY,
        ends_on=TODAY,
    )


def test_a_chief_only_sees_the_requests_of_their_departments(desk, site):
    cook = site.hire("Jean", "Mwamba", site.kitchen, site.cook)
    row = desk.enter(D(2026, 6, 15), code="formation", who=cook)
    assert not leaves.visible(desk.chief).exists() and leaves.visible(desk.boss).get() == row
    with pytest.raises(LeaveRequest.DoesNotExist):
        desk.act("approve", row, "chief")


def test_other_dates_are_offered_then_accepted(desk):
    desk.give(10)
    row = desk.ask(D(2026, 6, 15), D(2026, 6, 16))
    offer = {"starts_on": D(2026, 6, 22), "ends_on": D(2026, 6, 24), "reason": "Groupe le 15"}
    row = desk.act("offer", row, "chief", **offer)
    assert row.status == "a_revoir" and desk.line() == (10, 0, 2, 8)
    refused("REPONSE_ATTENDUE", desk.act, "approve", row, "chief")
    with acting(desk.member):
        row = leaves.accept(desk.marie, row.pk, expected_version=row.version)
    assert (row.starts_on, row.days, row.status) == (D(2026, 6, 22), 3, "soumise")
    assert desk.act("approve", row, "chief").status == "approuvee"
    alone = desk.enter(D(2026, 6, 15), code="formation", who=desk.paul)
    refused("SANS_COMPTE", desk.act, "offer", alone, "chief", **offer)


def test_withdrawing_before_and_after_the_agreement(desk):
    desk.give(10)
    row = desk.ask(D(2026, 6, 15))
    leaves.withdraw(desk.marie, row.pk, expected_version=row.version)
    assert desk.line() == (10, 0, 0, 10)
    row = desk.act("approve", desk.ask(D(2026, 6, 15)), "chief")
    row = leaves.withdraw(desk.marie, row.pk, expected_version=row.version)
    assert row.status == "approuvee" and row.cancel_asked
    assert leaves.waiting(desk.chief).get() == row
    assert desk.act("cancel", row, "chief").status == "annulee"
    event = DomainEvent.objects.get(kind="hr.absence_cancelled")
    assert set(event.payload) == {"request_id", "employee_id", "starts_on", "ends_on"}


# Chevauchement et maladie.


def test_two_absences_never_overlap(desk):
    row = desk.enter(D(2026, 6, 15), D(2026, 6, 17), "formation")
    refused("ABSENCE_CHEVAUCHANTE", desk.enter, D(2026, 6, 17), None, "sans_solde")
    desk.act("approve", row)
    twin = {f: getattr(row, f) for f in ("employee", "type", "department", "days")}
    with pytest.raises(IntegrityError), transaction.atomic():
        LeaveRequest.objects.create(
            starts_on=D(2026, 6, 17),
            ends_on=D(2026, 6, 20),
            status="approuvee",
            requested_by_id=row.requested_by_id,
            **twin,
        )


def test_sickness_interrupts_a_leave_when_the_profile_says_so(desk, monkeypatch):
    desk.give(12)
    leave = desk.grant(desk.ask(D(2026, 6, 15), D(2026, 6, 27)))  # Douze jours ouvrables.
    at(monkeypatch, D(2026, 6, 18))
    counters.follow_taken()
    refused("ABSENCE_CHEVAUCHANTE", desk.ask, D(2026, 6, 18), D(2026, 6, 20), "maladie")
    rule("sickness_suspends_leave", 1)
    desk.act("approve", desk.ask(D(2026, 6, 18), D(2026, 6, 20), "maladie"), "chief")
    leave.refresh_from_db()
    rows = LeaveRequest.objects.filter(type__counter="conge_annuel").order_by("starts_on")
    assert [(r.starts_on.day, r.ends_on.day, int(r.days)) for r in rows] == [
        (15, 17, 3),
        (21, 27, 6),
    ]
    assert desk.line() == (12, 3, 6, 3)


# Planning.


def test_an_approved_absence_frees_the_shifts(desk, site):
    board = object.__new__(Board)
    board.site, board.rights = site, site.rights
    board.week = planning.monday(TODAY) + 7 * DAY
    board.maria = desk.marie
    schedule = board.draft()
    for day in range(3):
        board.put(schedule, day=day)
    board.publish(schedule)
    draft = board.draft()
    board.put(draft, day=4)
    StaffingNeed.objects.create(
        department=site.floors,
        work_date=board.week,
        starts_at=datetime.time(8),
        ends_at=datetime.time(12),
        required=1,
    )
    row = desk.enter(board.week, board.week + DAY, "formation")
    around = leaves.surroundings(row)
    assert (around["shifts"], around["uncovered"], around["absent"]) == (2, 1, [])
    desk.act("approve", row, "chief")
    live = Schedule.objects.get(status="publie")
    held = live.shifts.order_by("work_date").values_list("employee", "in_force")
    assert list(held) == [(None, True), (None, True), (desk.marie.pk, True)]
    # Le brouillon en cours garde son travail, sans les créneaux libérés.
    kept = Schedule.objects.get(status="brouillon").shifts.order_by("work_date")
    assert [s.employee_id for s in kept] == [None, None, desk.marie.pk, desk.marie.pk]
    schedule.refresh_from_db()
    assert schedule.status == "remplace"
    assert schedule.shifts.filter(employee=desk.marie).count() == 3  # L'ancienne version reste.
    freed = Notification.objects.get(kind="employee.shifts_freed")
    assert freed.params["count"] == 2
    people = planning.People([desk.marie.pk], board.week, board.week)
    assert people.away(desk.marie.pk, board.week)


def test_an_unjustified_absence_is_recorded_at_once(desk):
    refused("DATE_INVALIDE", desk.enter, TODAY + DAY, None, "non_justifiee")
    with pytest.raises(AbsenceType.DoesNotExist):
        desk.ask(TODAY, code="non_justifiee")
    assert desk.enter(TODAY, code="non_justifiee").status == "approuvee"
    assert not Shift.objects.exists()


# Confidentialité et accès.


def test_the_type_of_a_sickness_is_only_read_by_human_resources(desk, site, api):
    row = desk.ask(D(2026, 6, 15), D(2026, 6, 17), "maladie")
    for member, name in ((site.chief, ""), (site.boss, ""), (site.head, "Maladie ou accident")):
        body = api(member, "get", "leave-requests")
        assert body["waiting"][0]["type"] == name
        assert bool(body["waiting"][0]["proof"]) == bool(name)
    refused("SANS_JUSTIFICATIF", desk.act, "receive", row, "chief", received_on=TODAY)
    row = desk.act("receive", row, "head", received_on=TODAY)
    assert row.proof_on == TODAY
    desk.act("approve", row, "chief")
    leaked = [
        *AuditLog.objects.filter(action__startswith="leave_request").values_list(
            "after", flat=True
        ),
        *DomainEvent.objects.filter(kind__startswith="hr.absence").values_list(
            "payload", flat=True
        ),
        *Notification.objects.values_list("params", flat=True),
    ]
    assert leaked and "alad" not in str(leaked) and str(row.type_id) not in str(leaked)


def test_who_may_do_what(desk, site, api):
    row = desk.enter(D(2026, 6, 15), code="formation")
    path = f"leave-requests/{row.pk}"
    api(site.chief, "get", "leave-balances", status=403)
    api(site.boss, "get", "leave-balances", status=403)
    api(site.chief, "get", "absence-types", status=403)
    period = {"starts_on": "2026-07-01", "ends_on": None, "max_absent": 0, "reason": "Saison"}
    api(site.chief, "post", "closed-periods", period, 403)
    pk = api(site.boss, "post", "closed-periods", period, 201)["id"]
    api(site.boss, "delete", f"closed-periods/{pk}", status=204)
    assert api(site.chief, "get", path)["absent"] == []
    refusal = api(site.chief, "post", f"{path}/refuse", {"version": 1, "reason": ""}, 409)
    assert refusal["code"] == "MOTIF_REQUIS"
    assert api(site.chief, "post", f"{path}/approve", {"version": 1})["status"] == "approuvee"


def test_the_counters_screen(desk, site, api):
    body = {
        "employee_id": str(desk.marie.pk),
        "counter": "conge_annuel",
        "kind": "reprise",
        "days": "4.5",
        "effective_on": "2026-01-01",
        "reason": "Registre",
    }
    assert api(site.head, "post", "leave-movements", body, 201)[0]["available"] == "4.50"
    found = api(site.head, "get", "leave-balances")
    assert not found["ready"] and len(found["rows"]) == 3
    lines = api(site.head, "get", f"leave-balances/{desk.marie.pk}?counter=conge_annuel")
    assert [(x["kind"], x["balance"]) for x in lines] == [("reprise", "4.50")]


def test_types_of_the_product_keep_their_name(desk, site, api):
    found = api(site.head, "get", "absence-types")
    assert len(found["types"]) == 8 and all(t["built_in"] for t in found["types"])
    leave = next(t for t in found["types"] if t["counter"] == "conge_annuel")
    path = f"absence-types/{leave['id']}"
    body = {"version": 1, "name": "Vacances", "pay": "totalite"}
    assert api(site.head, "patch", path, body, 409)["code"] == "TYPE_DE_BASE"
    day = {"day": "2026-06-30", "name": "Fête nationale"}
    pk = api(site.head, "post", "holidays", day, 201)["id"]
    api(site.head, "post", "holidays", day, 409)
    api(site.head, "delete", f"holidays/{pk}", status=204)


def test_own_leave_without_any_role(desk, site, client):
    from apps.core.models import User

    desk.give(4)
    client.force_login(User.objects.get(pk=desk.member.user_id))
    where = {"X-Organisation-Id": str(site.tenant.organisation.pk)}

    def call(method, path, body=None, status=200):
        extra = {"data": body, "content_type": "application/json"} if body is not None else {}
        response = getattr(client, method)(f"/api/v1/hr/me/leave{path}", headers=where, **extra)
        assert response.status_code == status, response.content
        return response.json()

    found = call("get", "")
    assert found["linked"] and not found["can_delegate"]
    assert "Absence non justifiée" not in {t["name"] for t in found["types"]}
    type_id = next(t["id"] for t in found["types"] if t["counter"] == "conge_annuel")
    body = {"type_id": type_id, "starts_on": "2026-06-15", "ends_on": "2026-06-16"}
    assert call("post", "/preview", body)["left"] == "2.00"
    row = call("post", "", body, 201)
    others = desk.enter(D(2026, 6, 15), code="formation", who=desk.paul)
    call("post", f"/{others.pk}/withdraw", {"version": 1}, 404)
    assert call("post", f"/{row['id']}/withdraw", {"version": 1})["status"] == "annulee"


# Simultanéité.


@pytest.mark.django_db(transaction=True)
def test_the_same_balance_is_never_spent_twice(tenants, monkeypatch):
    """Deux demandes au même moment pour trois jours disponibles : une seule passe."""
    monkeypatch.setattr(common, "today", lambda: TODAY)
    ids = {"organisation_id": tenants[0].organisation.id, "user_id": tenants[0].user.id}
    with tenant_context(**ids):
        site = open_site(tenants[0])
        marie = site.hire("Marie", "Ilunga")
        rule("leave_days_per_week", 6)
        counters.adjust(
            marie.pk,
            counter="conge_annuel",
            kind="reprise",
            days=Decimal(3),
            effective_on=D(2026, 1, 1),
            reason="Registre",
        )
        type_id = absences.types().get(code="conge_annuel").pk
    done, gate = [], threading.Barrier(2)

    def ask(first):
        try:
            gate.wait(20)
            with tenant_context(**ids):
                leaves.ask(marie, type_id=type_id, starts_on=first, ends_on=first + DAY)
            done.append("ok")
        except Refused as error:
            done.append(error.detail.code)
        except Exception as error:  # noqa: BLE001
            done.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=ask, args=(D(2026, 6, day),)) for day in (15, 22)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(done) == ["SOLDE_INSUFFISANT", "ok"]

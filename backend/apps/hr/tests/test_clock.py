"""Pointage et feuilles de temps : tablette, hors ligne, corrections, accords (section 5)."""

import base64
import datetime
import json
import threading
import uuid

import pytest
from cryptography.hazmat.primitives import serialization
from django.core.cache import cache
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import AuditLog, Notification, User
from apps.core.services import rights
from apps.hr.models import (
    ClockAttempt,
    ClockCode,
    ClockTerminal,
    Schedule,
    Shift,
    TimeEntry,
    TimesheetDay,
)
from apps.hr.services import accounts, attendance, clock, lists, planning, timesheets

from .conftest import acting, open_site
from .test_employees import refused
from .test_own import accounts_without_role
from .test_planning import sign

pytestmark = pytest.mark.django_db
UTC, DAY = datetime.UTC, datetime.timedelta(days=1)
MONDAY = datetime.date(2026, 6, 8)
LATER = datetime.datetime(2026, 7, 1, tzinfo=UTC)
CODE = "2580"


def moment(day, text):
    """« 22:00 » du jour ; « +06:00 » du lendemain."""
    hour, minute = text.lstrip("+").split(":")
    return datetime.datetime.combine(
        day + DAY * text.startswith("+"), datetime.time(int(hour), int(minute)), UTC
    )


class Desk:
    """Marie travaille aux Étages, dirigés par Chloé ; toutes deux ont un compte."""

    def __init__(self, site):
        self.site = site
        self.marie, self.paul = site.hire("Marie", "Ilunga"), site.hire("Paul", "Kabila")
        self.member = accounts_without_role("marie")
        accounts.link(self.marie.pk, expected_version=1, membership_id=self.member.pk)
        self.lead = site.hire("Chloé", "Mbuyi")
        accounts.link(self.lead.pk, expected_version=1, membership_id=site.chief.pk)
        lists.update_department(
            site.floors.pk, expected_version=1, name="Étages", manager_id=self.lead.pk
        )
        site.floors.refresh_from_db()
        self.marie.refresh_from_db()

    def tablet(self, place=None, name="Entrée"):
        row, code = clock.create_terminal(place or self.site.pk, name=name)
        return clock.pair(code)

    def shift(self, starts, ends, day=MONDAY, who=None, pause=0, department=None):
        department = department or self.site.floors
        week = planning.monday(day)
        plan = Schedule.objects.filter(department=department, week=week).first()
        if plan is None:
            plan = Schedule.objects.create(department=department, week=week)
        Schedule.objects.filter(pk=plan.pk).update(status="brouillon")
        return Shift.objects.create(
            schedule=plan,
            employee=who or self.marie,
            position=self.site.maid,
            work_date=day,
            starts_at=moment(day, starts),
            ends_at=moment(day, ends),
            break_minutes=pause,
            in_force=True,
        )

    def punch(self, *times, day=MONDAY, who=None, place=None, **values):
        """arrivee, pause, reprise, depart : « a07:55 », « d+06:02 »."""
        kinds = {"a": "arrivee", "p": "pause", "r": "reprise", "d": "depart"}
        rows = []
        for text in times:
            at = moment(day, text[1:])
            rows.append(
                TimeEntry.objects.create(
                    employee=who or self.marie,
                    establishment_id=place or self.site.pk,
                    kind=kinds[text[0]],
                    method="terminal",
                    at=at,
                    received_at=at,
                    idempotency_key=uuid.uuid4(),
                    **values,
                )
            )
        return rows[-1]

    def sheet(self, day=MONDAY, who=None, department=None, now=LATER):
        department = department or self.site.floors
        return attendance.find((who or self.marie).pk, department.pk, day, now)

    def act(self, name, by="chief", day=MONDAY, who=None, department=None, **values):
        member = getattr(self.site, by)
        with acting(member):
            return getattr(timesheets, name)(
                rights.for_membership(member.pk),
                employee_id=(who or self.marie).pk,
                department_id=(department or self.site.floors).pk,
                day=day,
                **values,
            )

    def validate(self, by="chief", day=MONDAY, who=None, worked=None):
        who, member = who or self.marie, getattr(self.site, by)
        if worked is None:
            worked = self.sheet(day, who).figures["worked"]
        key = {
            "employee_id": who.pk,
            "department_id": self.site.floors.pk,
            "day": day,
            "worked": worked,
        }
        with acting(member):
            return timesheets.validate(rights.for_membership(member.pk), [key])

    def told(self, kind, member=None):
        rows = Notification.objects.filter(kind=f"employee.{kind}")
        return rows.filter(membership=member).count() if member else rows.count()


@pytest.fixture
def desk(site):
    cache.clear()
    return Desk(site)


def person(terminal, employee, code=CODE):
    return clock.verify(terminal, employee.number, code)


def figure(desk, *names, **options):
    values = desk.sheet(**options).figures
    return tuple(values[name] for name in names)


# Calcul.


def test_a_plain_day_deducts_the_planned_break(desk):
    desk.shift("08:00", "16:30", pause=30)
    desk.punch("a07:55", "d16:33")
    sheet = desk.sheet()
    assert figure(desk, "planned", "worked", "break", "early", "extra") == (480, 480, 30, 5, 3)
    assert (sheet.figures["codes"], sheet.over, sheet.undecided) == ([], True, False)


def test_the_night_of_the_specifications(desk):
    """5.5 : de 22 h à 6 h avec trente minutes de pause, 7 h 30, comptées le jour du début."""
    desk.shift("22:00", "+06:00", pause=30)
    desk.punch("a21:58", "p+02:00", "r+02:30", "d+06:00")
    assert figure(desk, "worked", "break") == (450, 30)
    assert desk.sheet(MONDAY + DAY) is None


def test_the_punched_break_replaces_the_planned_one(desk):
    desk.shift("08:00", "16:30", pause=30)
    desk.punch("a08:00", "p12:00", "r12:50", "d16:30")
    assert figure(desk, "worked", "break") == (460, 50)


def test_lateness_starts_above_the_tolerance(desk):
    desk.shift("08:00", "16:00")
    desk.punch("a08:05", "d15:56")
    assert figure(desk, "worked", "late", "left", "codes") == (471, 0, 0, [])
    desk.shift("08:00", "16:00", MONDAY + DAY)
    desk.punch("a08:06", "d15:50", day=MONDAY + DAY)
    values = figure(desk, "worked", "late", "left", "codes", day=MONDAY + DAY)
    assert values == (464, 6, 10, ["RETARD", "DEPART_ANTICIPE"])


def test_hours_outside_the_shift_count_after_an_agreement(desk):
    desk.shift("08:00", "16:00")
    desk.punch("a07:30", "d17:15")
    assert figure(desk, "worked", "early", "extra", "codes") == (480, 30, 75, ["DEPASSEMENT"])
    refused("DECISION_ATTENDUE", desk.validate)
    desk.act("decide", extra_ok=True)
    assert figure(desk, "worked") == (555,)
    refused("MOTIF_REQUIS", desk.act, "decide", extra_ok=False)
    desk.act("decide", early_ok=True, extra_ok=False, note="Non demandé")
    sheet = desk.sheet()
    assert (sheet.figures["worked"], sheet.figures["extra"], sheet.row.note) == (
        510,
        75,
        "Non demandé",
    )
    assert desk.validate() == 1


def test_a_split_shift(desk):
    desk.shift("08:00", "12:00")
    desk.shift("14:00", "18:00")
    desk.punch("a07:58", "d12:20", "a13:50", "d18:00")
    assert figure(desk, "worked", "early", "extra", "late") == (480, 12, 20, 0)


def test_nothing_is_invented_for_a_forgotten_departure(desk):
    desk.shift("08:00", "16:00")
    desk.punch("a08:00")
    assert figure(desk, "worked", "codes") == (0, ["DEPART_MANQUANT"])
    refused("POINTAGE_INCOMPLET", desk.validate)
    # L'arrivée du lendemain ouvre une autre journée, même après une nuit.
    desk.shift("08:00", "16:00", MONDAY + DAY)
    desk.punch("a07:59", "d16:00", day=MONDAY + DAY)
    assert figure(desk, "worked", "codes", day=MONDAY + DAY) == (480, [])
    assert figure(desk, "codes") == (["DEPART_MANQUANT"],)


def test_a_departure_alone_and_a_break_never_ended(desk):
    desk.shift("08:00", "16:00")
    desk.punch("d16:00")
    assert figure(desk, "worked", "codes") == (0, ["ARRIVEE_MANQUANTE"])
    desk.shift("08:00", "16:00", MONDAY + DAY)
    desk.punch("a08:00", "p12:00", "d16:00", day=MONDAY + DAY)
    assert figure(desk, "worked", "break", day=MONDAY + DAY) == (240, 240)


def test_absence_and_presence_without_a_shift(desk):
    desk.shift("08:00", "16:00")
    assert figure(desk, "worked", "codes") == (0, ["ABSENCE_SANS_DEMANDE"])
    desk.punch("a08:00", "d12:00", day=MONDAY + DAY)
    assert figure(desk, "worked", "extra", "codes", day=MONDAY + DAY) == (0, 240, ["SANS_CRENEAU"])
    desk.act("decide", day=MONDAY + DAY, extra_ok=True, break_minutes=20, note="Pause vue")
    assert figure(desk, "worked", day=MONDAY + DAY) == (220,)


def test_a_day_still_running_is_not_validated(desk):
    shift = desk.shift("08:00", "16:00")
    desk.punch("a08:00")
    noon = moment(MONDAY, "12:00")
    sheet = desk.sheet(now=noon)
    assert (sheet.over, sheet.figures["codes"]) == (False, [])
    assert [e.pk for e in attendance.present(desk.site.floors, noon)] == [desk.marie.pk]
    assert shift.employee_id == desk.marie.pk


def test_two_services_the_same_day_make_two_sheets(desk):
    """Un renfort en cuisine : chaque chef valide ce qui le concerne."""
    desk.shift("08:00", "12:00")
    desk.shift("12:00", "16:00", department=desk.site.kitchen)
    desk.punch("a08:00", "d12:00", "a12:01", "d16:00")
    assert figure(desk, "worked") == (240,)
    assert figure(desk, "worked", department=desk.site.kitchen) == (239,)


def test_a_double_shift_without_punching_between(desk):
    """La nuit puis le matin : chaque journée garde ses heures."""
    desk.shift("22:00", "+06:00")
    desk.shift("06:00", "14:00", MONDAY + DAY)
    desk.punch("a22:00", "d+13:30")
    assert figure(desk, "worked", "extra") == (480, 0)
    assert figure(desk, "worked", "left", day=MONDAY + DAY) == (450, 30)


def test_one_presence_across_two_services_is_shared(desk):
    desk.shift("08:00", "12:00")
    desk.shift("12:00", "16:00", department=desk.site.kitchen)
    desk.punch("a08:00", "d16:00")
    assert figure(desk, "worked", "codes") == (240, [])
    assert figure(desk, "worked", "codes", department=desk.site.kitchen) == (240, [])


# Tablette.


def test_a_tablet_is_paired_once_then_revoked(desk):
    row, code = clock.create_terminal(desk.site.pk, name="Entrée")
    assert code.replace("-", "") not in str(ClockTerminal.objects.values())
    paired, key = clock.pair(code.lower())
    assert (paired.status, clock.identify(key).pk) == ("actif", row.pk)
    assert key not in str(ClockTerminal.objects.values())
    refused("CODE_INVALIDE", clock.pair, code)
    refused("CODE_EXISTANT", clock.create_terminal, desk.site.pk, name="entrée")
    clock.identify(key, 3)
    refused("FILE_NON_VIDE", clock.revoke, row.pk)
    clock.revoke(row.pk, reason="Volée")
    refused("TERMINAL_REVOQUE", clock.identify, key)
    refused("TERMINAL_INCONNU", clock.identify, "autre")


def test_the_provisional_code_is_replaced_by_its_owner(desk):
    terminal, _ = desk.tablet()
    _, code = clock.give(desk.marie.pk)
    assert code not in str(ClockCode.objects.values()) + str(list(AuditLog.objects.values("after")))
    employee, held, refusal = person(terminal, desk.marie, code)
    assert employee == desk.marie and refusal is None and held.provisional_until
    refused("CODE_TROP_SIMPLE", clock.choose, employee, held, "1234")
    refused("CODE_TROP_SIMPLE", clock.choose, employee, held, code)
    clock.choose(employee, held, CODE)
    assert person(terminal, desk.marie, code)[2].detail.code == "MATRICULE_OU_CODE"
    assert person(terminal, desk.marie)[0] == desk.marie
    assert clock.situation(desk.marie) == "choisi"
    clock.give(desk.paul.pk)
    ClockCode.objects.filter(employee=desk.paul).update(provisional_until=timezone.now())
    assert clock.situation(desk.paul) == "expire"


def give(employee, code=CODE):
    clock._set(employee, code, "clock_code.define")


def test_five_wrong_codes_lock_this_tablet_only(desk):
    first, _ = desk.tablet()
    second, _ = desk.tablet(name="Sous-sol")
    give(desk.marie)
    codes = [person(first, desk.marie, "9999")[2].detail.code for _ in range(5)]
    assert codes == ["MATRICULE_OU_CODE"] * 4 + ["CODE_BLOQUE"]
    assert person(first, desk.marie)[2].detail.code == "CODE_BLOQUE"
    assert person(second, desk.marie)[0] == desk.marie
    ClockAttempt.objects.update(locked_until=timezone.now())
    assert person(first, desk.marie)[0] == desk.marie
    assert clock.verify(first, "INCONNU", CODE)[2].detail.code == "MATRICULE_OU_CODE"


def test_the_digits_of_the_number_are_enough(desk):
    terminal, _ = desk.tablet()
    give(desk.marie)
    digits = desk.marie.number.lstrip("S0")
    assert clock.verify(terminal, digits, CODE)[0] == desk.marie
    assert clock.verify(terminal, "0", CODE)[0] is None
    desk.site.hire("Luc", "Mbala", number=f"B-{digits}")
    assert clock.verify(terminal, digits, CODE)[2].detail.code == "MATRICULE_OU_CODE"
    assert clock.verify(terminal, desk.marie.number, CODE)[0] == desk.marie


def test_the_button_follows_the_situation(desk):
    terminal, _ = desk.tablet()
    assert clock.shown(terminal, desk.marie)["options"] == ["arrivee"]
    refused(
        "POINTAGE_IMPOSSIBLE", clock.punch, terminal, desk.marie, kind="depart", key=uuid.uuid4()
    )
    key = uuid.uuid4()
    one = clock.punch(terminal, desk.marie, kind="arrivee", key=key)
    # Trois envois, puis un second appui aussitôt : un seul pointage.
    again = [clock.punch(terminal, desk.marie, kind="arrivee", key=key).pk for _ in range(2)]
    twin = clock.punch(terminal, desk.marie, kind="arrivee", key=uuid.uuid4())
    assert {one.pk, *again, twin.pk} == {one.pk} and TimeEntry.objects.count() == 1
    assert clock.shown(terminal, desk.marie)["options"] == ["depart", "pause"]
    clock.punch(terminal, desk.marie, kind="pause", key=uuid.uuid4())
    assert clock.shown(terminal, desk.marie)["options"] == ["reprise", "depart"]


def test_the_ticket_belongs_to_one_tablet(desk):
    first, _ = desk.tablet()
    second, _ = desk.tablet(name="Sous-sol")
    ticket = clock.ticket(first, desk.marie)
    assert clock.holder(first, ticket) == desk.marie
    refused("A_REFAIRE", clock.holder, second, ticket)
    refused("A_REFAIRE", clock.holder, first, ticket + "x")


def test_an_entry_never_changes(desk):
    entry = desk.punch("a08:00")
    for act in (
        lambda: TimeEntry.objects.filter(pk=entry.pk).update(reason="x"),
        lambda: TimeEntry.objects.filter(pk=entry.pk).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            act()


def test_another_hotel_is_accepted_and_both_chiefs_know(desk, elsewhere):
    terminal, _ = desk.tablet(elsewhere.establishment_id, "Hôtel deux")
    clock.punch(terminal, desk.marie, kind="arrivee", key=uuid.uuid4())
    assert desk.told("clock_elsewhere", desk.site.chief) == 1
    assert desk.told("clock_elsewhere", desk.site.head) == 1
    today = timezone.now().date()
    sheet = desk.sheet(today, now=timezone.now())
    assert "AUTRE_ETABLISSEMENT" in sheet.figures["codes"]


# Sans réseau.


def sealed(terminal, employee, kind, at, code=CODE, key=None):
    """Ce que fait la tablette, avec la seule clé publique."""
    key = key or uuid.uuid4()
    public = serialization.load_der_public_key(base64.b64decode(clock.public_key(terminal)))
    text = json.dumps(
        {"n": employee.number, "c": code, "k": kind, "t": at.isoformat(), "i": str(key)}
    )
    return {"id": key, "sealed": base64.b64encode(public.encrypt(text.encode(), clock.OAEP))}


def test_offline_entries_come_back_once_with_the_clock_corrected(desk):
    terminal, _ = desk.tablet()
    give(desk.marie)
    now = timezone.now()
    # La tablette retarde de dix minutes.
    device = now - datetime.timedelta(minutes=10)
    rows = [
        sealed(terminal, desk.marie, "arrivee", device - datetime.timedelta(hours=3)),
        sealed(terminal, desk.marie, "depart", device - datetime.timedelta(hours=1)),
    ]
    for _ in range(3):
        done = clock.receive(terminal, sent_at=device, entries=rows)
        assert [r["status"] for r in done] == ["recu", "recu"]
    first, last = TimeEntry.objects.order_by("at")
    assert abs((now - first.at).total_seconds() - 3 * 3600) < 30
    assert (last.kind, last.offline, abs(last.drift_seconds - 600) < 30) == ("depart", True, True)
    assert (
        "HORLOGE"
        in attendance.read([desk.marie.pk], now.date() - DAY, now.date())[0].figures["codes"]
    )


def test_offline_refusals(desk):
    terminal, _ = desk.tablet()
    other, _ = desk.tablet(name="Sous-sol")
    give(desk.marie)
    now = timezone.now()
    wrong = sealed(terminal, desk.marie, "arrivee", now, code="9999")
    foreign = sealed(other, desk.marie, "arrivee", now)
    moved = sealed(terminal, desk.marie, "arrivee", now) | {"id": uuid.uuid4()}
    done = clock.receive(terminal, sent_at=now, entries=[wrong, foreign, moved])
    assert [r["status"] for r in done] == ["refuse"] * 3
    assert not TimeEntry.objects.exists()
    assert desk.told("clock_refused", desk.site.chief) == 1
    for _ in range(4):
        person(terminal, desk.marie, "9999")
    good = sealed(terminal, desk.marie, "arrivee", now)
    assert clock.receive(terminal, sent_at=now, entries=[good])[0]["status"] == "attend"
    ClockAttempt.objects.update(locked_until=None)
    assert clock.receive(terminal, sent_at=now, entries=[good])[0]["status"] == "recu"


# Corriger, valider, contester.


def test_a_correction_adds_a_line_and_tells_the_person(desk):
    desk.shift("08:00", "16:00")
    old = desk.punch("a09:00")
    at = moment(MONDAY, "08:00")
    refused("MOTIF_REQUIS", desk.act, "correct", kind="depart", at=at, reason=" ")
    desk.act("correct", kind="depart", at=moment(MONDAY, "16:00"), reason="Oubli")
    desk.act("correct", kind="arrivee", at=at, reason="Vue à 8 h", replaces_id=old.pk)
    assert figure(desk, "worked", "codes") == (480, [])
    assert TimeEntry.objects.get(pk=old.pk).at == moment(MONDAY, "09:00")
    assert desk.told("hours_corrected", desk.member) == 2
    log = AuditLog.objects.filter(action="time_entry.correct").latest("created_at")
    assert (log.actor_id, log.after["reason"]) == (desk.site.chief.user_id, "Vue à 8 h")
    with pytest.raises(TimeEntry.DoesNotExist):
        desk.act("correct", kind="annulation", reason="x", replaces_id=old.pk)


def test_nobody_touches_the_own_hours(desk):
    desk.shift("08:00", "16:00", who=desk.lead)
    desk.punch("a08:00", "d16:00", who=desk.lead)
    own = {"who": desk.lead}
    refused("AUTO_VALIDATION_INTERDITE", desk.validate, **own)
    refused("AUTO_VALIDATION_INTERDITE", desk.act, "decide", early_ok=True, **own)
    refused("AUTO_VALIDATION_INTERDITE", desk.act, "as_planned", reason="x", **own)
    assert desk.validate("head", who=desk.lead) == 1


def test_a_chief_reaches_only_the_own_team(desk):
    cook = desk.site.hire("Jean", "Mukendi", desk.site.kitchen, desk.site.cook)
    desk.shift("08:00", "16:00", who=cook, department=desk.site.kitchen)
    desk.punch("a08:00", "d16:00", who=cook)
    with pytest.raises(type(desk.site.kitchen).DoesNotExist):
        desk.act("decide", who=cook, department=desk.site.kitchen, early_ok=True)
    with pytest.raises(type(cook).DoesNotExist):
        desk.act("correct", who=cook, kind="arrivee", at=LATER, reason="x")


def test_as_planned_fills_the_list_of_presence(desk):
    desk.shift("08:00", "12:00")
    desk.shift("14:00", "18:00")
    desk.act("as_planned", reason="Tablette en panne")
    assert figure(desk, "worked", "codes") == (480, [])
    assert set(TimeEntry.objects.values_list("method", "reason")) == {
        ("manuel", "Tablette en panne")
    }
    refused("POINTAGE_EXISTANT", desk.act, "as_planned", reason="x")


def test_a_validated_day_keeps_its_hours_until_something_arrives(desk):
    contract = sign(desk.site, desk.marie)
    shift = desk.shift("08:00", "16:00")
    desk.punch("a08:00", "d16:00")
    desk.validate()
    row = TimesheetDay.objects.get()
    assert (row.status, row.figures["worked"], row.contract_id) == ("validee", 480, contract.pk)
    refused("JOURNEE_VALIDEE", desk.validate)
    # Un planning changé ensuite ne touche pas ce qui est validé.
    Schedule.objects.update(status="brouillon")
    Shift.objects.filter(pk=shift.pk).update(ends_at=moment(MONDAY, "12:00"))
    assert figure(desk, "worked") == (480,)
    timesheets.follow(desk.punch("a17:00"))
    row.refresh_from_db()
    assert (row.status, row.figures, row.validated_by) == ("ouverte", {}, None)
    assert desk.told("day_reopened", desk.site.chief) == 1


def test_validating_needs_what_the_screen_showed(desk):
    from apps.core.services.legal_entities import VersionConflict

    desk.shift("08:00", "16:00")
    desk.punch("a08:00", "d16:00")
    with pytest.raises(VersionConflict):
        desk.validate(worked=479)
    assert not TimesheetDay.objects.filter(status="validee").exists()


def test_a_dispute_then_a_second_one_goes_to_hr(desk):
    desk.shift("08:00", "16:00")
    desk.punch("a08:00", "d15:00")
    day = {"department_id": desk.site.floors.pk, "day": MONDAY}
    desk.validate()

    def dispute(note):
        with acting(desk.member):
            return timesheets.dispute(desk.marie, note=note, **day)

    refused("MOTIF_REQUIS", dispute, "")
    dispute("Partie à 16 h")
    assert desk.told("dispute", desk.site.chief) == 1
    refused("JOURNEE_CONTESTEE", desk.validate)
    desk.act("maintain", answer="Vue partir à 15 h")
    dispute("Non")
    assert desk.told("dispute_second", desk.site.head) == 1
    assert desk.told("dispute_second", desk.site.chief) == 0
    at = moment(MONDAY, "16:00")
    refused("SECOND_ACCORD_REQUIS", desk.act, "maintain", answer="x")
    refused("SECOND_ACCORD_REQUIS", desk.act, "correct", kind="depart", at=at, reason="x")
    old = TimeEntry.objects.get(kind="depart")
    desk.act("correct", "head", kind="depart", at=at, reason="Témoin", replaces_id=old.pk)
    desk.validate("head")
    assert figure(desk, "worked") == (480,)
    assert desk.told("dispute_corrected", desk.member) == 1
    refused("DECISION_FINALE", dispute, "Encore")


# Rappels.


def test_missing_entries_are_told_once(desk):
    desk.shift("08:00", "16:00")
    desk.shift("08:00", "16:00", who=desk.paul)
    at = moment(MONDAY, "08:20")
    assert timesheets.warn(at) == 0  # Aucune tablette : personne ne pointe ici.
    desk.tablet()
    desk.punch("a08:01")
    assert timesheets.warn(moment(MONDAY, "08:10")) == 0
    assert (timesheets.warn(at), timesheets.warn(at)) == (1, 0)
    assert desk.told("clock_missing", desk.site.chief) == 1
    assert timesheets.warn(moment(MONDAY, "17:00")) == 0
    late = moment(MONDAY, "18:05")
    assert (timesheets.warn(late), timesheets.warn(late)) == (1, 0)
    assert desk.told("exit_missing", desk.site.chief) == 1
    assert desk.told("exit_missing_own", desk.member) == 1


def test_the_chief_is_reminded_on_monday(desk):
    desk.tablet()
    desk.shift("08:00", "16:00", day=MONDAY + DAY)
    desk.punch("a08:00", "d16:00", day=MONDAY + DAY)
    again = MONDAY + 7 * DAY
    assert timesheets.warn(moment(again, "07:00")) == 0
    assert (timesheets.warn(moment(again, "08:01")), timesheets.warn(moment(again, "09:00"))) == (
        1,
        0,
    )
    assert desk.told("sheets_waiting", desk.site.chief) == 1


# Routes.


@pytest.fixture
def tablet(desk, client):
    terminal, key = desk.tablet()
    give(desk.marie)

    def call(method, path, body=None, status=200, key=key):
        extra = {"data": body, "content_type": "application/json"} if body is not None else {}
        response = getattr(client, method)(
            f"/api/v1/hr/clock{path}", headers={"X-Clock-Key": key}, **extra
        )
        assert response.status_code == status, response.content
        return response.json() if response.content else None

    call.terminal = terminal
    return call


def test_the_tablet_needs_no_session(desk, tablet, client):
    client.logout()
    _, code = clock.create_terminal(desk.site.pk, name="Autre")
    paired = client.post(
        "/api/v1/hr/clock/pair", {"code": code}, content_type="application/json"
    ).json()
    assert tablet("get", "?pending=2", key=paired["key"])["name"] == "Autre"
    assert tablet("get", "", status=409, key="faux")["code"] == "TERMINAL_INCONNU"
    who = {"number": desk.marie.number.lower(), "code": CODE}
    seen = tablet("post", "/person", who)
    assert (seen["name"], seen["options"], seen["photo"]) == ("Marie Ilunga", ["arrivee"], "")
    body = {"ticket": seen["ticket"], "kind": "arrivee", "id": str(uuid.uuid4())}
    assert tablet("post", "/entries", body)["kind"] == "arrivee"
    tablet("post", "/entries", body | {"kind": "annulation"}, status=400)
    # Une session ouverte sur la même tablette n'y change rien, et la clé n'ouvre rien d'autre.
    assert client.get("/api/v1/hr/timesheets", headers={"X-Clock-Key": paired["key"]}).status_code
    assert TimeEntry.objects.get().created_by is None


def test_a_wrong_code_stays_counted(desk, tablet):
    who = {"number": desk.marie.number, "code": "9999"}
    codes = [tablet("post", "/person", who, status=409)["code"] for _ in range(6)]
    assert codes == ["MATRICULE_OU_CODE"] * 4 + ["CODE_BLOQUE"] * 2


def test_the_screens_of_the_chief(desk, api):
    today = timezone.now().date()
    desk.punch("a00:00", day=today)
    seen = api(desk.site.chief, "get", "attendance/today")
    assert [d["name"] for d in seen["departments"]] == ["Étages"]
    states = {p["employee"]: p["state"] for p in seen["departments"][0]["people"]}
    assert states["Marie Ilunga"] in ("present", "parti")
    desk.shift("08:00", "16:00")
    desk.punch("a08:00", "d17:00")
    week = api(desk.site.chief, "get", f"timesheets?week={MONDAY}")
    row = next(r for r in week["rows"] if r["day"] == str(MONDAY))
    assert (row["worked"], row["extra"], row["undecided"], row["own"]) == (480, 60, True, False)
    key = {
        "employee_id": str(desk.marie.pk),
        "department_id": str(desk.site.floors.pk),
        "day": str(MONDAY),
    }
    done = api(desk.site.chief, "post", "timesheets/decide", key | {"extra_ok": True})
    assert (done["worked"], done["undecided"]) == (540, False)
    body = key | {"kind": "depart", "time": "17:30", "reason": "Vue"}
    body["replaces_id"] = row["entries"][-1]["id"]
    done = api(desk.site.chief, "post", "time-entries", body)
    shown = [(e["time"], e["replaced"], e["author"]) for e in done["entries"]]
    assert [s[:2] for s in shown[1:]] == [("17:00", True), ("17:30", False)]
    assert shown[-1][2] == "chloe T"
    assert done["undecided"]
    api(desk.site.chief, "post", "timesheets/decide", key | {"extra_ok": False, "note": "Non"})
    api(desk.site.chief, "post", "timesheets/validate", {"rows": [key | {"worked": 480}]})
    api(desk.site.boss, "post", "time-entries", body, status=403)


def test_one_reads_and_disputes_the_own_hours(desk, api):
    desk.shift("08:00", "16:00")
    desk.punch("a08:00", "d16:00")
    desk.validate()
    mine = api(desk.member, "get", f"me/timesheets?week={MONDAY}")
    assert [(r["worked"], r["status"]) for r in mine["rows"]] == [(480, "validee")]
    body = {"department_id": str(desk.site.floors.pk), "day": str(MONDAY), "note": "Erreur"}
    api(desk.member, "post", "me/timesheets/dispute", body, status=204)
    assert TimesheetDay.objects.get().status == "contestee"
    user = User.objects.get(pk=desk.member.user_id)
    with acting(desk.member):
        user.set_password("Un-mot-de-passe-7")
        user.save()
    api(desk.member, "post", "me/clock-code", {"password": "faux", "code": CODE}, status=400)
    good = {"password": "Un-mot-de-passe-7", "code": CODE}
    api(desk.member, "post", "me/clock-code", good, status=204)
    assert clock.situation(desk.marie) == "choisi"


def test_the_code_is_given_by_hr_and_shown_once(desk, api):
    path = f"employees/{desk.paul.pk}/clock-code"
    code = api(desk.site.head, "post", path, {}, status=201)["code"]
    assert len(code) == 6
    assert api(desk.site.head, "get", path) == {"state": "provisoire"}
    api(desk.site.chief, "post", path, {}, status=403)
    api(desk.site.head, "delete", path, status=204)
    assert api(desk.site.head, "get", path) == {"state": "aucun"}


def test_a_neighbour_is_never_reached(desk, api, tablet, tenants):
    """Même matricule, même code chez le voisin : la clé ne montre que sa propre organisation."""
    beta = tenants[1]
    with tenant_context(organisation_id=beta.organisation.id, user_id=beta.user.id):
        place = open_site(beta)
        ana = place.hire("Ana", "Voisine")
        give(ana)
        key = clock.pair(clock.create_terminal(place.pk, name="Entrée")[1])[1]
        foreign = {"employee_id": str(ana.pk), "department_id": str(place.floors.pk)}
    assert ana.number == desk.marie.number
    who = {"number": ana.number, "code": CODE}
    assert tablet("post", "/person", who)["name"] == "Marie Ilunga"
    seen = tablet("post", "/person", who, key=key)
    assert seen["name"] == "Ana Voisine"
    body = {"ticket": seen["ticket"], "kind": "arrivee", "id": str(uuid.uuid4())}
    assert tablet("post", "/entries", body, status=409)["code"] == "A_REFAIRE"
    for path, extra in (
        ("time-entries", {"kind": "arrivee", "time": "08:00", "reason": "x"}),
        ("time-entries/as-planned", {"reason": "x"}),
        ("timesheets/decide", {"early_ok": True}),
        ("timesheets/maintain", {"answer": "x"}),
    ):
        body = foreign | {"day": str(MONDAY)} | extra
        api(desk.site.head, "post", path, body, status=404)
    rows = [foreign | {"day": str(MONDAY), "worked": 0}]
    api(desk.site.head, "post", "timesheets/validate", {"rows": rows}, status=404)
    mine = {"department_id": foreign["department_id"], "day": str(MONDAY), "note": "x"}
    api(desk.member, "post", "me/timesheets/dispute", mine, status=404)


# Envois simultanés.


@pytest.mark.django_db(transaction=True)
def test_a_burst_of_the_same_entry_creates_one(tenants):
    tenant = tenants[0]
    context = {"organisation_id": tenant.organisation.id, "user_id": tenant.user.id}
    with tenant_context(**context):
        place = open_site(tenant)
        marie = place.hire()
        terminal = clock.pair(clock.create_terminal(place.pk, name="Entrée")[1])[0]
    key, found = uuid.uuid4(), []

    def send():
        try:
            with tenant_context(organisation_id=tenant.organisation.id):
                found.append(clock.punch(terminal, marie, kind="arrivee", key=key).pk)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=send) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with tenant_context(**context):
        assert len(found) == 8 and set(found) == {TimeEntry.objects.get().pk}

"""Échanges de créneaux : deux accords, puis le chef et les contrôles (4.5, RG-PLN-04)."""

import datetime

import pytest
from django.db import IntegrityError, transaction

from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import rights
from apps.core.services.legal_entities import VersionConflict
from apps.hr.models import Schedule, ScheduleNotice, Shift, ShiftSwap
from apps.hr.services import accounts, assignments, contracts, lists, planning, social, swaps

from .conftest import acting
from .test_clock import accounts_without_role
from .test_employees import refused
from .test_planning import DAY, Board, rule, sign, week  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


class Room(Board):
    """Maria et Rose aux Étages, dirigés par Chloé ; Paul est en cuisine."""

    def __init__(self, site, week):  # noqa: F811
        super().__init__(site, week)
        self.rose = site.hire("Rose", "Mbala")
        for name in ("maria", "rose"):
            member = accounts_without_role(name)
            accounts.link(getattr(self, name).pk, expected_version=1, membership_id=member.pk)
            getattr(self, name).refresh_from_db()
            setattr(self, f"{name}_member", member)
        self.lead = site.hire("Chloé", "Mbuyi")
        accounts.link(self.lead.pk, expected_version=1, membership_id=site.chief.pk)
        lists.update_department(
            site.floors.pk, expected_version=1, name="Étages", manager_id=self.lead.pk
        )
        self.chief = rights.for_membership(site.chief.pk)
        for who in (self.maria, self.rose, self.lead):
            sign(site, who)
        plan = self.draft()
        self.put(plan, day=0)
        self.put(plan, day=2, who="rose")
        self.plan = self.publish(plan)

    def shift(self, who="maria", day=0):
        found = Shift.objects.filter(
            employee=getattr(self, who), in_force=True, work_date=self.week + day * DAY
        )
        return found.first()

    def propose(self, who="maria", shift=None, **values):
        shift = shift or self.shift(who)
        return swaps.propose(getattr(self, who), shift_id=shift.pk, **values)

    def accepted(self, **values):
        row = self.propose(colleague_id=self.rose.pk, **values)
        return swaps.accept(self.rose, row.pk, expected_version=1)

    def approve(self, row, by="chief", **values):
        row.refresh_from_db()
        member = getattr(self.site, by)
        with acting(member):
            held = rights.for_membership(member.pk)
            return swaps.approve(held, row.pk, expected_version=row.version, **values)


@pytest.fixture
def room(site, week):  # noqa: F811
    return Room(site, week)


def told(kind):
    return Notification.objects.filter(kind=f"employee.{kind}").count()


def test_the_shift_moves_only_once_the_chief_agrees(room):
    row = room.propose(colleague_id=room.rose.pk, note="Rendez-vous")
    assert (told("swap_offered"), room.shift().employee_id) == (1, room.maria.pk)
    refused("ECHANGE_SANS_ACCORD", room.approve, row)
    swaps.accept(room.rose, row.pk, expected_version=1)
    assert (told("swap_accepted"), told("swap_to_approve")) == (1, 1)
    assert room.shift().employee_id == room.maria.pk  # RG-PLN-04
    done = room.approve(row)
    assert (done.status, done.decided_by_id) == ("validee", room.site.chief.user_id)
    assert room.shift() is None and room.shift("rose") is not None
    plans = Schedule.objects.filter(week=room.week).order_by("number")
    assert [p.status for p in plans] == ["remplace", "publie"]
    # Les deux l'ont demandé : personne n'a de changement à confirmer.
    assert not ScheduleNotice.objects.filter(schedule=plans[1], seen_at=None).exists()
    assert told("swap_approved") == 2
    assert DomainEvent.objects.filter(kind="hr.shift_swapped").count() == 1
    assert AuditLog.objects.filter(action__startswith="shift_swap.").count() == 3
    refused("ECHANGE_TERMINE", swaps.withdraw, room.maria, row.pk, expected_version=done.version)


def test_two_shifts_change_hands_together(room):
    back = room.shift("rose", 2)
    row = room.accepted(return_shift_id=back.pk)
    room.approve(row)
    assert room.shift("rose", 0) and room.shift("maria", 2)
    assert room.shift("maria", 0) is None and room.shift("rose", 2) is None


def test_the_draft_in_progress_follows(room):
    draft = room.draft()
    extra = room.put(draft, day=4)
    room.approve(room.accepted())
    kept = Schedule.objects.get(week=room.week, status="brouillon")
    rows = {(s.employee_id, s.work_date) for s in kept.shifts.all()}
    assert rows == {
        (room.rose.pk, room.week),
        (room.rose.pk, room.week + 2 * DAY),
        (room.maria.pk, extra.work_date),
    }
    # Une version publiée depuis recopie les créneaux : l'échange les retrouve.
    row = room.propose(shift=room.shift("rose", 2), who="rose")
    room.publish(kept)
    swaps.accept(room.maria, row.pk, expected_version=1)
    room.approve(row)
    assert room.shift("maria", 2)


def test_the_whole_team_sees_it_and_the_first_wins(room, site):
    late = site.hire("Zoé", "Late")
    assert [c["name"] for c in swaps.colleagues(room.maria, room.shift().pk)] == [
        "Chloé Mbuyi",
        "Rose Mbala",
    ]  # Zoé n'a pas de compte : elle ne pourrait pas répondre.
    row = room.propose()
    assert [r.pk for r in swaps.offered(room.rose)] == [row.pk]
    assert swaps.offered(room.maria) == [] == swaps.offered(room.paul)
    with pytest.raises(ShiftSwap.DoesNotExist):
        swaps.accept(room.paul, row.pk, expected_version=1)
    swaps.accept(room.rose, row.pk, expected_version=1)
    with pytest.raises(ShiftSwap.DoesNotExist):
        swaps.accept(late, row.pk, expected_version=2)
    with pytest.raises(VersionConflict):
        swaps.withdraw(room.maria, row.pk, expected_version=1)
    refused("ECHANGE_EXISTANT", room.propose)
    swaps.withdraw(room.maria, row.pk, expected_version=2)
    assert told("swap_withdrawn") == 1
    assert room.propose().status == "proposee"


def test_someone_away_is_neither_asked_nor_able_to_take_it(room, site):
    row = room.propose()
    contract = room.rose.contracts.get()
    contracts.terminate(
        contract.pk,
        expected_version=contract.version,
        ended_on=datetime.date.today(),
        end_reason="demission",
    )
    assert swaps.offered(room.rose) == []
    with pytest.raises(ShiftSwap.DoesNotExist):
        swaps.accept(room.rose, row.pk, expected_version=1)
    assert swaps.waiting(room.chief).count() == 0  # Rien à valider sans accord.


def test_a_colleague_says_no_even_after_yes(room):
    row = room.accepted()
    swaps.decline(room.rose, row.pk, expected_version=2)
    row.refresh_from_db()
    assert (row.status, told("swap_declined")) == ("refusee", 1)
    with pytest.raises(ShiftSwap.DoesNotExist):
        swaps.decline(room.maria, row.pk, expected_version=3)


def test_only_someone_who_can_hold_the_job(room, site):
    names = [c["name"] for c in swaps.colleagues(room.maria, room.shift().pk)]
    assert names == ["Chloé Mbuyi", "Rose Mbala"]
    refused("ELEMENT_INCONNU", room.propose, colleague_id=room.paul.pk)
    refused("ELEMENT_INCONNU", room.propose, colleague_id=room.maria.pk)
    refused("ELEMENT_INCONNU", room.propose, return_shift_id=room.shift("rose", 2).pk)
    # Le créneau d'un autre ne se propose pas, un brouillon non plus.
    with pytest.raises(Shift.DoesNotExist):
        swaps.propose(room.rose, shift_id=room.shift().pk)
    # Rose change de fonction entre-temps : l'accord tombe.
    row = room.accepted()
    post = room.rose.assignments.get()
    assignments.update(
        post.pk,
        expected_version=post.version,
        position_id=site.cook.pk,
        starts_on=post.starts_on,
        ends_on=None,
        is_main=True,
    )
    refused("ECHANGE_IMPOSSIBLE", room.approve, row)


def test_the_checks_run_again_for_both(room, site):
    rule(social.REST, 11)
    plan = room.draft()
    room.put(plan, day=1, starts=1, ends=6, who="rose")
    room.publish(plan)
    row = room.accepted()  # Lundi 7 h-15 h, puis mardi 1 h : dix heures de repos.
    issues = swaps.preview(room.chief, row.pk)
    assert [(i["code"], i["employee_id"]) for i in issues] == [("REPOS_INSUFFISANT", room.rose.pk)]
    assert room.shift().employee_id == room.maria.pk  # L'aperçu ne garde rien.
    refused("REPOS_INSUFFISANT", room.approve, row)
    refused("ALERTE_SANS_DROIT", _without_override, room, row)
    done = room.approve(row, override_reason="Accord des deux")
    plan = Schedule.objects.get(week=room.week, status="publie")
    assert (done.reason, plan.override_codes) == ("Accord des deux", ["REPOS_INSUFFISANT"])


def _without_override(room, row):
    class Held:
        """Les droits du chef, sans celui de passer outre."""

        def __getattr__(self, name):
            return getattr(room.chief, name)

        def has(self, code, place):
            return code != planning.OVERRIDE and room.chief.has(code, place)

    row.refresh_from_db()
    with transaction.atomic():
        swaps.approve(Held(), row.pk, expected_version=row.version, override_reason="x")


def test_an_overlap_blocks(room):
    plan = room.draft()
    room.put(plan, day=0, starts=10, ends=18, who="rose")
    room.publish(plan)
    row = room.accepted()
    refused("CRENEAU_CHEVAUCHANT", room.approve, row, override_reason="Tant pis")
    assert Schedule.objects.get(week=room.week, status="publie").number == 2


def test_nobody_validates_their_own_swap(room):
    row = room.propose(colleague_id=room.lead.pk)
    swaps.accept(room.lead, row.pk, expected_version=1)
    # Le chef est concerné : la demande va à qui publie pour tout l'établissement.
    asked = Notification.objects.filter(kind="employee.swap_to_approve")
    members = set(asked.values_list("membership", flat=True))
    assert room.site.chief.pk not in members and room.site.boss.pk in members
    refused("AUTO_VALIDATION_INTERDITE", room.approve, row)
    refused(
        "AUTO_VALIDATION_INTERDITE",
        swaps.refuse,
        room.chief,
        row.pk,
        expected_version=2,
        reason="x",
    )
    assert room.approve(row, by="boss").status == "validee"


def test_the_chief_refuses_with_a_reason(room):
    row = room.accepted()
    refused("MOTIF_OBLIGATOIRE", swaps.refuse, room.chief, row.pk, expected_version=2, reason=" ")
    done = swaps.refuse(room.chief, row.pk, expected_version=2, reason="Trop juste")
    assert (done.status, told("swap_refused")) == ("refusee", 2)


def test_it_expires_when_the_shift_is_gone(room):
    row = room.propose(colleague_id=room.rose.pk)
    assert swaps.expire() == 0
    plan = room.draft()
    planning.remove(room.rights, plan.shifts.get(employee=room.maria).pk)
    room.publish(plan)
    refused("ECHANGE_IMPOSSIBLE", swaps.accept, room.rose, row.pk, expected_version=1)
    assert (swaps.expire(), swaps.expire()) == (1, 0)
    row.refresh_from_db()
    assert (row.status, told("swap_expired")) == ("expiree", 2)


def test_the_base_keeps_one_open_proposal(room):
    room.propose()
    with pytest.raises(IntegrityError), transaction.atomic():
        ShiftSwap.objects.create(shift=room.shift(), giver=room.maria)
    with pytest.raises(IntegrityError), transaction.atomic():
        ShiftSwap.objects.create(
            shift=room.shift("rose", 2), giver=room.rose, taker=room.rose, status="acceptee"
        )


def test_through_the_api(room, site, api):
    shift = room.shift()
    options = api(room.maria_member, "get", f"me/swaps/options?shift={shift.pk}")
    rose = next(o for o in options if o["name"] == "Rose Mbala")
    assert [s["day"] for s in rose["shifts"]] == [str(room.week + 2 * DAY)]
    body = {"shift_id": str(shift.pk), "colleague_id": rose["id"], "note": "Examen"}
    api(room.maria_member, "post", "me/swaps", body, 204)
    (mine,) = api(room.maria_member, "get", "me/swaps")
    (hers,) = api(room.rose_member, "get", "me/swaps")
    assert (mine["side"], hers["side"], hers["shift"]["starts"]) == ("donne", "recoit", "07:00")
    path = f"me/swaps/{mine['id']}/answer"
    api(site.boss, "post", path, {"action": "accepter", "version": 1}, 404)
    api(room.rose_member, "post", path, {"action": "accepter", "version": 1}, 204)
    shown = api(site.chief, "get", "shift-swaps")
    assert [r["id"] for r in shown["waiting"]] == [mine["id"]]
    assert api(site.chief, "get", f"shift-swaps/{mine['id']}/check") == {"issues": []}
    api(room.rose_member, "post", f"shift-swaps/{mine['id']}/approve", {"version": 2}, 404)
    api(site.chief, "post", f"shift-swaps/{mine['id']}/approve", {"version": 2}, 204)
    assert api(site.chief, "get", "shift-swaps")["recent"][0]["status"] == "validee"
    # Un autre chef ne voit pas ce service.
    other = site.person("lea", "chef_de_service")
    assert api(other, "get", "shift-swaps") == {"waiting": [], "recent": []}
    api(other, "post", f"shift-swaps/{mine['id']}/refuse", {"version": 3, "reason": "x"}, 404)
    assert datetime.date.fromisoformat(mine["shift"]["day"]) == room.week

"""Matériel, arrivées et départs : tâches, dates portées partout, accès, annulation (8.2 à 8.5)."""

import datetime

import pytest

from apps.core.models import AuditLog, DomainEvent, Membership, Notification
from apps.core.services import rights, roles, users
from apps.core.tenant import NotFound, enter_organisation
from apps.hr import manifest
from apps.hr.models import Contract, Employee, Journey, LeaveRequest, Shift
from apps.hr.services import (
    absences,
    accounts,
    assignments,
    common,
    contracts,
    departures,
    employees,
    items,
    journeys,
    leaves,
)

from .conftest import acting
from .test_clock import Desk
from .test_employees import refused
from .test_planning import DAY, common_today, sign

pytestmark = pytest.mark.django_db
D = datetime.date


class Exit(Desk):
    def __init__(self, site):
        super().__init__(site)
        self.contract = sign(site, self.marie)
        self.head = rights.for_membership(site.head.pk)
        self.day = common_today() + 20 * DAY

    def leave(self, who=None, day=None, by=None, **values):
        values = {
            "reason": "demission",
            "announced_on": min(common_today(), day or self.day),
            "access": "fin_journee",
            **values,
        }
        return departures.announce(
            by or self.head, (who or self.marie).pk, day=day or self.day, **values
        )

    def fresh(self):
        self.contract.refresh_from_db()
        self.marie.refresh_from_db()
        self.member.refresh_from_db()
        return self.contract.ended_on, self.marie.assignments.get().ends_on, self.member.valid_to


@pytest.fixture
def desk(site):
    return Exit(site)


def step(kind="depart", label="Rendre le badge", owner="rh", **values):
    return journeys.add_step(kind=kind, label=label, owner=owner, **values)


def settle(held, task, done=True, reason=""):
    task.refresh_from_db()
    return journeys.settle(
        held, task.pk, expected_version=task.version, done=done, waived_reason=reason
    )


# Matériel.


def test_items_are_returned_or_explained(site):
    marie, today = site.hire(), common.today()
    badge = items.issue(marie.pk, label="Badge", reference="12", issued_on=today - DAY)
    refused("DATE_INVALIDE", items.issue, marie.pk, label="Clé", issued_on=today + DAY)
    values = {"expected_version": 1, "closed_on": today}
    refused("MOTIF_REQUIS", items.close, badge.pk, returned=False, **values)
    refused("DATE_INVALIDE", items.close, badge.pk, returned=True, expected_version=1,
            closed_on=today - 2 * DAY)  # fmt: skip
    row = items.close(badge.pk, returned=False, note="Perdu", **values)
    assert row.status == "non_rendu"
    refused("OBJET_CLOS", items.close, badge.pk, returned=True, expected_version=2, closed_on=today)
    assert items.uniforms(marie) is None  # Aucune blanchisserie active.


# Arrivée.


def test_a_first_contract_opens_the_arrival(site):
    chief = Desk(site)
    sign(site, chief.paul)
    assert not Journey.objects.exists()  # Aucune tâche type : aucune liste imposée.
    journeys.adopt("arrivee")
    journeys.adopt("arrivee")
    step("arrivee", "Seulement en cuisine", position_id=site.cook.pk)
    sign(site, chief.marie)
    row = Journey.objects.get(employee=chief.marie)
    assert (row.kind, row.status, row.tasks.count()) == ("arrivee", "en_cours", 6)
    last = row.tasks.order_by("due_on").last()
    assert last.due_on == row.day + 30 * DAY
    told = Notification.objects.get(membership=site.chief, kind="employee.tasks_arrivee")
    assert told.params["count"] == 3
    refused("PARCOURS_EN_COURS", journeys.arrive, chief.marie.pk, common.today())

    head = rights.for_membership(site.head.pk)
    for task in row.tasks.all():
        settle(head, task)
    row.refresh_from_db()
    assert row.status == "termine"
    refused("PARCOURS_CLOS", settle, head, last, False)


def test_who_may_settle_a_task(site):
    desk = Desk(site)
    helper = site.hire("Ali", "Aide")
    with pytest.raises(Exception, match="compte actif"):
        step("arrivee", "Ouvrir le compte", "personne", person_id=helper.pk)
    account = site.person("ali", "femme_de_chambre")
    accounts.link(helper.pk, expected_version=1, membership_id=account.pk)
    step("arrivee", "Ouvrir le compte", "personne", person_id=helper.pk)
    step("arrivee", "Montrer le service", "chef")
    step("arrivee", "Dossier")
    row = journeys.arrive(desk.marie.pk, common.today())
    held = {n: rights.for_membership(m.pk) for n, m in
            {"ali": account, "chief": site.chief, "marie": desk.member}.items()}  # fmt: skip
    tasks = {t.owner: t for t in row.tasks.all()}
    assert [t.owner for t in journeys.of_member(account.pk)] == ["personne"]
    assert [t.owner for t in journeys.of_member(site.chief.pk)] == ["chef"]
    assert journeys.of_member(desk.member.pk) == []
    refused("TACHE_AUTRE_PERSONNE", settle, held["ali"], tasks["chef"])
    refused("TACHE_AUTRE_PERSONNE", settle, held["marie"], tasks["rh"])
    refused("TACHE_AUTRE_PERSONNE", settle, held["chief"], tasks["rh"])
    settle(held["ali"], tasks["personne"])
    # Le chef fait sa tâche ; l'écarter revient au service RH.
    refused("APPROBATION_PROPRE", settle, held["chief"], tasks["chef"], False, "Inutile")
    settle(held["chief"], tasks["chef"])
    assert journeys.remind() == 1  # Le dossier reste dû aujourd'hui, une seule fois.
    assert journeys.remind() == 0


def test_an_abandoned_contract_closes_its_arrival(site):
    marie = site.hire()
    step("arrivee", "Dossier")
    row = sign(site, marie, starts_on=common_today() + 5 * DAY)
    contracts.abandon(row.pk, expected_version=row.version)
    assert Journey.objects.get().status == "annule"


# Départ.


def test_a_departure_carries_its_date_everywhere(site, desk):
    step("depart", "Rendre le badge", "chef", offset_days=1)
    kept, freed = (
        desk.shift("07:00", "15:00", desk.day),
        desk.shift("07:00", "15:00", desk.day + DAY),
    )
    type_ = absences.types().get(code="formation")
    values = {"type_id": type_.pk, "employee_id": desk.marie.pk}
    around = leaves.enter(desk.head, starts_on=desk.day - DAY, ends_on=desk.day + 2 * DAY, **values)
    after = leaves.enter(
        desk.head, starts_on=desk.day + 5 * DAY, ends_on=desk.day + 6 * DAY, **values
    )

    seen = departures.preview(
        desk.marie, day=desk.day, reason="demission", announced_on=common_today()
    )
    assert (seen["leaves"], seen["last_admin"], len(seen["contracts"])) == (2, False, 1)
    assert seen["notice"] == {"applies": True, "days": None, "earliest": None}

    row = desk.leave()
    ended_on, ends_on, until = desk.fresh()
    assert ended_on == ends_on == desk.day
    assert desk.contract.end_reason == "demission"
    assert until.date() in (desk.day, desk.day + DAY)  # Minuit, à l'heure du siège.
    assert not Shift.objects.filter(
        employee=desk.marie, in_force=True, work_date__gt=desk.day
    ).exists()
    around.refresh_from_db()
    after.refresh_from_db()
    assert (around.ends_on, after.status) == (desk.day, "annulee")
    assert row.tasks.get().due_on == desk.day + DAY
    assert Notification.objects.filter(kind="employee.tasks_depart").count() == 1
    assert kept.pk and freed.pk

    # La date ne se contourne pas depuis le contrat, l'affectation ou le compte.
    code = "DEPART_EN_COURS"
    refused(code, contracts.terminate, desk.contract.pk, expected_version=desk.contract.version,
            ended_on=None)  # fmt: skip
    refused(code, assignments.add, desk.marie, site.rights, department_id=site.kitchen.pk,
            position_id=site.cook.pk, starts_on=common_today(), is_main=False)  # fmt: skip
    refused(code, accounts.link, desk.marie.pk, expected_version=desk.marie.version,
            membership_id=None)  # fmt: skip
    refused(code, desk.leave)
    assert manifest.blockers(site.pk) == ["départs en cours : 1"]


def test_a_departure_moves_then_is_cancelled(site, desk):
    step("arrivee", "Dossier")
    arrival = journeys.arrive(desk.marie.pk, common_today())
    step("depart", "Rendre le badge", offset_days=-1)
    row = desk.leave()
    arrival.refresh_from_db()
    assert arrival.status == "annule"
    later = desk.day + 10 * DAY
    row = departures.change(
        desk.head, row.pk, expected_version=row.version, day=later, reason="retraite",
        access="immediat",
    )  # fmt: skip
    ended_on, ends_on, until = desk.fresh()
    assert ended_on == ends_on == later
    assert users.access_over(desk.member)
    assert row.tasks.get().due_on == later - DAY

    departures.cancel(desk.head, row.pk, expected_version=row.version)
    assert desk.fresh() == (None, None, None)
    arrival.refresh_from_db()
    assert arrival.status == "en_cours"
    assert Journey.objects.get(kind="depart").status == "annule"
    assert manifest.blockers(site.pk) == []


def test_a_departure_ends_after_its_day_once_every_task_is_settled(site, desk, monkeypatch):
    step("depart", "Rendre le badge")
    step("depart", "Entretien")
    row = desk.leave()
    held = {"expected_version": row.version}
    refused("DEPART_A_VENIR", departures.complete, desk.head, row.pk, **held)
    monkeypatch.setattr(common, "today", lambda: desk.day + DAY)
    assert departures.follow() == 1
    assert departures.follow() == 0
    event = DomainEvent.objects.get(kind="hr.employee_departed")
    assert event.payload["membership_id"] == str(desk.member.pk)
    row.refresh_from_db()
    held = {"expected_version": row.version}
    refused("DEPART_PASSE", departures.cancel, desk.head, row.pk, **held)
    refused("TACHES_EN_COURS", departures.complete, desk.head, row.pk, **held)
    first, second = row.tasks.order_by("created_at")
    settle(desk.head, first)
    settle(desk.head, second, False, "Refusé par la personne")
    departures.complete(desk.head, row.pk, **held)
    row.refresh_from_db()
    desk.fresh()
    assert (row.status, desk.marie.status, desk.contract.status) == (
        "termine", "archive", "termine",
    )  # fmt: skip


def test_a_past_departure_starts_at_once(site, desk):
    row = desk.leave(day=common_today() - 3 * DAY)
    assert row.status == "en_cours"
    assert DomainEvent.objects.filter(kind="hr.employee_departed").exists()
    with pytest.raises(NotFound):
        enter_organisation(desk.member.user, str(site.tenant.organisation.pk))


def test_limits_of_a_departure(site, desk, elsewhere):
    # Pas le sien, ni celui d'une personne hors périmètre.
    me = site.hire("Rita", "K")
    accounts.link(me.pk, expected_version=1, membership_id=site.head.pk)
    refused("APPROBATION_PROPRE", desk.leave, me)
    here = site.person("lia", "responsable_rh", [elsewhere.establishment_id])
    with pytest.raises(Employee.DoesNotExist):
        desk.leave(by=rights.for_membership(here.pk))
    refused("DATE_INVALIDE", desk.leave, announced_on=common_today() + DAY)
    # Contrat signé qui n'a pas commencé, ou déjà fini avant.
    coming = site.hire("Ana", "Après", starts_on=common_today() + DAY)
    sign(site, coming, starts_on=common_today() + 30 * DAY)
    refused("CONTRAT_A_VENIR", desk.leave, coming)
    short = site.hire("Zoé", "Court")
    end = common_today() + 5 * DAY
    sign(site, short, kind="duree_determinee", ends_on=end, reason="Saison")
    refused("DATE_INVALIDE", desk.leave, short)
    row = desk.leave(short, day=end, reason="terme")
    assert Contract.objects.get(employee=short).ended_on is None  # Le terme prévu suffit.
    assert row.restore["contracts"] == {}


def test_the_last_administrator_is_announced_then_refused(site, desk):
    others = roles.permanent_admins().exclude(membership=site.tenant.membership)
    others.update(valid_to=datetime.datetime.now(datetime.UTC) + DAY)
    boss = site.hire("Ada", "Admin")
    accounts.link(boss.pk, expected_version=1, membership_id=site.tenant.membership.pk)
    boss.refresh_from_db()
    values = {"day": desk.day, "reason": "demission", "announced_on": common_today()}
    assert departures.preview(boss, **values)["last_admin"]
    refused("DERNIER_ADMINISTRATEUR", desk.leave, boss)
    assert not Journey.objects.filter(employee=boss).exists()


def test_access_is_never_extended_and_can_be_reopened(site, desk):
    soon = datetime.datetime.now(datetime.UTC) + DAY
    Membership.objects.filter(pk=desk.member.pk).update(valid_to=soon)
    row = desk.leave()
    assert desk.fresh()[2] == soon
    departures.cancel(desk.head, row.pk, expected_version=row.version)
    assert desk.fresh()[2] == soon
    users.end_access(desk.member.pk, datetime.datetime.now(datetime.UTC))
    desk.member.refresh_from_db()
    assert users.access_over(desk.member)
    users.set_status(desk.member, "active")  # De retour : l'administrateur rouvre.
    desk.member.refresh_from_db()
    assert desk.member.valid_to is None


def test_notice_comes_only_from_the_social_profile(site, desk):
    from .test_planning import rule

    rule("notice_dismissal_days", 14)
    rule("notice_dismissal_days_per_year", 7)
    day = D(2028, 3, 1)  # Deux ans révolus depuis le 1er janvier 2026.
    seen = departures.notice(desk.marie, "licenciement", day)
    assert seen == {"applies": True, "days": 28, "earliest": day + 28 * DAY}
    assert departures.notice(desk.marie, "demission", day)["days"] is None
    assert not departures.notice(desk.marie, "deces", day)["applies"]


# Routes.


def test_routes(site, api, desk):
    head, chief = site.head, site.chief
    api(chief, "get", "journey-steps", status=403)
    found = api(head, "post", "journey-steps/adopt", {"kind": "depart"})
    assert (len(found["steps"]), found["proposed"]) == (3, ["arrivee"])
    made = {"kind": "depart", "label": "Casier", "owner": "chef", "offset_days": 0}
    found = api(head, "post", "journey-steps", made, 201)
    last = next(s for s in found["steps"] if s["label"] == "Casier")
    api(head, "put", f"journey-steps/{last['id']}", {**made, "version": 1, "archived": True})

    path = f"employees/{desk.marie.pk}"
    item = api(chief, "post", f"{path}/items", {"label": "Clé 4", "issued_on": "2026-06-01"}, 201)
    assert api(chief, "get", f"{path}/items/receipt").content.startswith(b"%PDF")
    assert not api(head, "get", f"{path}/items")["laundry"]

    day = {"day": str(desk.day), "reason": "licenciement", "announced_on": str(common_today())}
    seen = api(head, "get", f"{path}/departure?" + "&".join(f"{k}={v}" for k, v in day.items()))
    assert [i["label"] for i in seen["items"]] == ["Clé 4"]
    api(chief, "post", f"{path}/departure", {**day, "access": "fin_journee"}, 403)
    row = api(head, "post", f"{path}/departure", {**day, "access": "fin_journee"}, 201)
    assert (row["reason"], row["can_change"], row["can_run"]) == ("licenciement", True, True)
    assert len(row["to_return"]["items"]) == 1

    # Le chef suit la liste sans lire le motif ; la personne ne se voit pas dans l'écran.
    mine = api(chief, "get", f"journeys/{row['id']}")
    assert (mine["reason"], mine["can_change"]) == ("", False)
    assert [i["label"] for i in mine["to_return"]["items"]] == ["Clé 4"]
    can = [t for t in mine["tasks"] if t["can_do"]]
    assert [t["owner"] for t in can] == ["chef"]
    own = api(chief, "get", "me")["employee"]
    assert [t["id"] for t in own["tasks"]] == [can[0]["id"]]
    api(chief, "post", f"me/tasks/{can[0]['id']}", {"version": 1}, 204)
    other = next(t for t in mine["tasks"] if t["owner"] == "rh")
    api(chief, "post", f"me/tasks/{other['id']}", {"version": 1}, 404)
    api(chief, "post", f"journey-tasks/{other['id']}", {"version": 1, "done": True}, 409)
    assert api(desk.member, "get", "me")["employee"]["items"][0]["id"] == item["id"]

    listed = api(chief, "get", "journeys")
    assert (listed[0]["tasks_done"], listed[0]["tasks_total"]) == (1, 3)
    row = api(
        head, "post", f"journeys/{row['id']}/tasks",
        {"label": "Pot de départ", "owner": "rh", "due_on": str(desk.day)}, 201,
    )  # fmt: skip
    api(head, "post", f"journeys/{row['id']}/complete", {"version": row["version"]}, 409)
    row = api(head, "post", f"journeys/{row['id']}/cancel", {"version": row["version"]})
    assert row["status"] == "annule"
    assert api(head, "get", "journeys") == []
    assert len(api(head, "get", "journeys?closed=true")) == 1
    refused("PARCOURS_CLOS", journeys.add_task, desk.head, row["id"],
            label="x", owner="rh", due_on=desk.day)  # fmt: skip
    api(head, "get", f"contracts/{desk.contract.pk}/end-document", status=409)
    with acting(head):
        assert AuditLog.objects.filter(action="journey.announce").count() == 1


def test_one_does_not_see_one_s_own_departure(site, api, desk):
    row = desk.leave(desk.lead)
    api(site.chief, "get", f"journeys/{row.pk}", status=404)
    assert api(site.chief, "get", "journeys") == []


def test_archiving_waits_for_the_departure(site, desk):
    desk.leave(day=common_today() - DAY)
    desk.marie.refresh_from_db()
    refused("DEPART_EN_COURS", employees.set_archived, desk.marie.pk,
            expected_version=desk.marie.version, archived=True)  # fmt: skip
    assert LeaveRequest.objects.count() == 0

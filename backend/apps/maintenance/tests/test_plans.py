"""Plans d'entretien : rythmes, ordres créés d'avance, retards et sauts (5.1, 5.2, 17.1)."""

import datetime

import pytest
from django.db import IntegrityError, transaction

from apps.core.models import AuditLog
from apps.core.services import domain_events, parameters
from apps.maintenance import tasks
from apps.maintenance.models import Location, Plan, PlanTarget, WorkOrder
from apps.maintenance.services import common, contracts, equipment, lists, locations, orders, plans
from apps.pms.services import rooms
from apps.pms.tests.test_reservations import book, prepare
from apps.socle.services import customers

from .test_api import api, picture  # noqa: F401
from .test_places import edited, refused
from .test_work import done, told

pytestmark = pytest.mark.django_db
D = datetime.date


@pytest.fixture
def clock(monkeypatch):
    """`clock(jour)` : la maintenance vit ce jour-là."""

    def at(day):
        monkeypatch.setattr(common, "today", lambda establishment_id: day)
        monkeypatch.setattr(common, "local_day", lambda establishment_id, moment: day)

    at(D(2026, 1, 1))
    return at


def plan_for(site, item=None, **values):
    site.act(site.head)
    if item is not None:
        values = {"scope": "equipement", "equipment_id": item.pk, **values}
    values = {
        "name": "Nettoyer les filtres",
        "interval": 3,
        "unit": "mois",
        "starts_on": D(2026, 1, 10),
        "tasks": [{"label": "Couper le courant"}, {"label": "Laver le filtre"}],
        **values,
    }
    return plans.create(site.pk, **values)


def target(plan, item=None):
    rows = plan.targets.filter(equipment=item) if item else plan.targets
    return rows.get()


def finish(site, order):
    for task in order.tasks.all():
        site.act(site.tech)
        order.refresh_from_db()
        if order.started_at is None:
            orders.start(order.pk)
        orders.set_task(order.pk, task.pk, "faite")
    if not order.tasks.exists():
        return done(site, order)
    return orders.finish(order.pk)


def close(site, order):
    order = finish(site, order)
    site.act(site.head)
    return orders.close(order.pk, expected_version=order.version)


MINE = {"assignee_kind": "technicien"}


def test_quarterly_plan_over_two_passages(site, clock):
    """Scénario de recette : un plan trimestriel, deux passages."""
    plan = plan_for(site, site.machine(), user_id=site.tech.user_id, expected_minutes=45, **MINE)
    assert (plans.run(site.pk), plans.run(site.pk)) == (1, 0)
    first = plan.orders.get()
    assert (first.kind, first.status, first.due_on, first.planned_on) == (
        "preventif",
        "planifie",
        D(2026, 1, 10),
        D(2026, 1, 10),
    )
    assert [t.label for t in first.tasks.order_by("position")] == [
        "Couper le courant",
        "Laver le filtre",
    ]
    assert first.expected_minutes == 45
    assert "maintenance.order_assigned" in told(site.tech)
    close(site, first)
    clock(D(2026, 3, 26))
    assert plans.run(site.pk) == 0
    clock(D(2026, 3, 27))  # Quatorze jours avant.
    assert (tasks.prepare_work(), tasks.prepare_work()) == (1, 0)
    assert plan.orders.latest("created_at").due_on == D(2026, 4, 10)


def test_database_refuses_two_orders_for_one_passage(site, clock):
    plan = plan_for(site, site.machine())
    plans.run(site.pk)
    order = plan.orders.get()
    order.pk = None
    order.number, order._state.adding = "OT-BIS", True
    with pytest.raises(IntegrityError), transaction.atomic():
        order.save()


def test_open_order_stops_the_next_and_counts_missed(site, clock):
    plan = plan_for(site, site.machine(), interval=1, user_id=site.tech.user_id, **MINE)
    plans.run(site.pk)
    order = plan.orders.get()
    clock(D(2026, 2, 5))  # Le suivant approche : rien n'est encore manqué.
    assert plans.run(site.pk) == 0
    order.refresh_from_db()
    assert order.missed == 0
    clock(D(2026, 3, 10))
    assert (plans.run(site.pk), plans.run(site.pk)) == (0, 0)
    order.refresh_from_db()
    assert order.missed == 2 and plan.orders.count() == 1
    site.act(site.tech)
    orders.start(order.pk)
    late = orders.late(orders.of_place(site.pk), D(2026, 3, 10))
    assert order.pk in late.values_list("pk", flat=True)
    order.refresh_from_db()
    close(site, order)
    clock(D(2026, 3, 28))
    assert plans.run(site.pk) == 1
    assert plan.orders.latest("created_at").due_on == D(2026, 4, 10)


def test_finished_but_unclosed_work_is_not_missed(site, clock):
    plan = plan_for(site, site.machine(), interval=1, user_id=site.tech.user_id, **MINE)
    plans.run(site.pk)
    order = finish(site, plan.orders.get())
    clock(D(2026, 2, 12))
    assert plans.run(site.pk) == 0
    order.refresh_from_db()
    assert order.missed == 0
    site.act(site.head)
    orders.close(order.pk, expected_version=order.version)
    assert plans.run(site.pk) == 1


@pytest.mark.parametrize(
    ("anchor", "next_due"), [("prevue", D(2026, 4, 10)), ("realisation", D(2026, 4, 25))]
)
def test_next_date_counts_from_the_plan_or_the_work(site, clock, anchor, next_due):
    plan = plan_for(site, site.machine(), anchor=anchor, user_id=site.tech.user_id, **MINE)
    plans.run(site.pk)
    clock(D(2026, 1, 25))
    close(site, plan.orders.get())
    assert target(plan).next_due_on == next_due


def test_end_of_month_does_not_drift():
    plan = Plan(interval=1, unit="mois", avoided_months=[])
    start = D(2026, 1, 31)
    assert plans.following(plan, start, after=start) == D(2026, 2, 28)
    assert plans.following(plan, start, after=D(2026, 2, 28)) == D(2026, 3, 31)


def test_avoided_months_push_the_passage(site, clock):
    plan = plan_for(site, site.machine(), avoided_months=[4, 5])
    plans.run(site.pk)
    assert target(plan).next_due_on == D(2026, 6, 1)
    refused(
        "DECLENCHEUR_INVALIDE",
        plan_for,
        site,
        site.machine("Autre"),
        name="Jamais",
        avoided_months=list(range(1, 13)),
    )


# Compteur.


def test_first_reached_wins(site, clock):
    engine = site.machine("Groupe", meter_unit="heures")
    equipment.read_meter(engine.pk, value=1000)
    plan = plan_for(site, engine, starts_on=D(2026, 6, 1), meter_step=250, interval=6)
    assert plans.run(site.pk) == 0
    equipment.read_meter(engine.pk, value=1249)
    assert plans.run(site.pk) == 0
    equipment.read_meter(engine.pk, value=1260)
    assert (plans.run(site.pk), plans.run(site.pk)) == (1, 0)
    row = target(plan)
    # La période repart du passage au compteur, et le palier suivant est à 1 500.
    assert (row.next_due_on, row.meter_base) == (D(2026, 7, 1), 1250)


def test_replaced_meter_keeps_what_was_run(site, clock):
    engine = site.machine("Groupe", meter_unit="heures")
    equipment.read_meter(engine.pk, value=1000)
    plan = plan_for(site, engine, meter_step=250, interval=None, unit="", starts_on=None)
    equipment.read_meter(engine.pk, value=1200)
    equipment.read_meter(engine.pk, value=0, replaced=True)
    assert plans.run(site.pk) == 0
    equipment.read_meter(engine.pk, value=49)
    assert plans.run(site.pk) == 0
    equipment.read_meter(engine.pk, value=50)
    assert plans.run(site.pk) == 1
    assert plan.orders.get().due_on == D(2026, 1, 1)


def test_rhythm_must_make_sense(site, clock):
    pump = site.machine("Pompe")
    none = {"interval": None, "unit": "", "starts_on": None}
    refused("DECLENCHEUR_OBLIGATOIRE", plan_for, site, pump, **none)
    refused("DECLENCHEUR_INVALIDE", plan_for, site, pump, meter_step=10)
    refused("DATE_OBLIGATOIRE", plan_for, site, pump, starts_on=None)


# Portée.


def test_family_in_a_place_follows_its_equipment(site, clock):
    floor = site.place("Étage 2", "etage")
    room, other = site.place("201", parent=floor), site.place("Réserve")
    cool = site.families["Climatisation"].pk
    first = site.machine("Clim 201", room, family_id=cool)
    site.machine("Clim réserve", other, family_id=cool)
    plan = plan_for(site, scope="famille", family_id=cool, location_id=floor.pk)
    assert target(plan).equipment_id == first.pk
    second = site.machine("Clim couloir", floor, family_id=cool)
    assert plans.run(site.pk) == 2
    assert {o.location_id for o in plan.orders.all()} == {room.pk, floor.pk}
    # RG-EQU-02 : sorti, déplacé ou d'une autre famille, l'équipement n'est plus suivi.
    for order in plan.orders.all():
        orders.cancel(order.pk, expected_version=order.version, reason="Essai")
    equipment.set_status(first.pk, "sorti", reason="Usé")
    equipment.move(second.pk, location_id=other.pk)
    clock(D(2026, 4, 1))
    assert plans.run(site.pk) == 0
    assert not plan.targets.filter(active=True).exists()
    equipment.set_status(first.pk, "en_service")
    assert plans.run(site.pk) == 1


def test_changing_a_plan_leaves_created_orders(site, clock):
    """RG-MPR-02."""
    boiler = site.machine()
    plan = plan_for(site, boiler)
    plans.run(site.pk)
    values = {"scope": "equipement", "equipment_id": boiler.pk, "name": "Détartrer"}
    plan = plans.update(
        plan.pk,
        expected_version=plan.version,
        interval=1,
        unit="mois",
        starts_on=D(2026, 1, 10),
        tasks=[{"label": "Vider"}],
        **values,
    )
    order = plan.orders.get()
    assert order.title == "Nettoyer les filtres" and order.tasks.count() == 2
    assert target(plan).next_due_on == D(2026, 2, 10)
    plan = plans.archive(plan.pk, expected_version=plan.version, archived=True)
    clock(D(2026, 5, 1))
    assert plans.run(site.pk) == 0
    order.refresh_from_db()
    assert order.status == "a_planifier" and order.missed == 0


# Exécutant.


def test_contract_provider_and_warranty(site, clock):
    contract = contracts.create(
        site.pk, name="Froid", supplier_name="Froid SA", starts_on=D(2026, 1, 1)
    )
    old = site.machine("Ancien")
    new = site.machine("Neuf", warranty_until=D(2027, 1, 1))
    outside = {"assignee_kind": "prestataire", "contract_id": contract.pk}
    first = plan_for(site, old, **outside)
    second = plan_for(site, new, name="Neuf", **outside)
    refused(
        "ELEMENT_UTILISE",
        contracts.archive,
        contract.pk,
        expected_version=contract.version,
        archived=True,
    )
    plans.run(site.pk)
    order = first.orders.get()
    assert (order.status, order.provider_name) == ("planifie", "Froid SA")
    # RG-EQU-04 : sous garantie, un responsable le décide avec un motif.
    order = second.orders.get()
    assert (order.status, order.assignee_kind) == ("a_planifier", "")
    assert order.planned_on == D(2026, 1, 10)


def test_team_and_departed_people(site, clock):
    team = lists.save_team(site.pk, name="Jour", user_ids=[site.tech.user_id])
    plan = plan_for(site, site.machine(), assignee_kind="equipe", team_id=team.pk)
    refused("EXECUTANT_INCONNU", plan_for, site, site.machine(), user_id=site.desk.user_id, **MINE)
    lists.save_team(
        site.pk, name="Jour", user_ids=[], team_id=team.pk, expected_version=team.version
    )
    plans.run(site.pk)
    assert plan.orders.get().status == "a_planifier"


def test_task_with_a_photo(site, clock):
    plan = plan_for(
        site,
        site.machine(),
        user_id=site.tech.user_id,
        tasks=[{"label": "Filtre propre", "needs_photo": True}],
        **MINE,
    )
    plans.run(site.pk)
    order = plan.orders.get()
    refused("PHOTO_OBLIGATOIRE", finish, site, order)
    orders.add_photo(order.pk, "apres", picture().read())
    assert orders.finish(order.pk).status == "termine"


# Sauter.


def test_skip_needs_a_reason_and_moves_on(site, clock):
    plan = plan_for(site, site.machine())
    refused("MOTIF_OBLIGATOIRE", plans.skip, plan.pk, expected_version=1, reason=" ")
    plan = plans.skip(plan.pk, expected_version=1, reason="Hôtel complet")
    row = target(plan)
    assert row.next_due_on == D(2026, 4, 10)
    assert row.skips.get().due_on == D(2026, 1, 10)
    assert AuditLog.objects.filter(action="maintenance_plan.skip").count() == 1
    assert plans.run(site.pk) == 0


def test_meter_passage_not_reached_cannot_be_skipped(site, clock):
    engine = site.machine("Groupe", meter_unit="heures")
    equipment.read_meter(engine.pk, value=10)
    plan = plan_for(site, engine, meter_step=250, interval=None, unit="", starts_on=None)
    refused("ETAT_INCOMPATIBLE", plans.skip, plan.pk, expected_version=1, reason="x")


# Chambre, charge, réglage.


def test_room_gets_a_day_it_is_free(site, monkeypatch):
    customers.update_sensitive(
        site.tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0003"}]
    )
    hotel = prepare(site.tenant, room_count=1)
    domain_events.deliver()
    room = hotel["rooms"][0]
    today = rooms.today(site.pk)
    due = today + datetime.timedelta(days=6)
    book(hotel, offset=4, room_id=room.pk, nights=5)
    place = Location.objects.get(source_ref=str(room.pk))
    plan = plan_for(site, scope="lieu", location_id=place.pk, starts_on=due)
    plans.run(site.pk)
    order = plan.orders.get()
    assert (order.due_on, order.planned_on) == (due, due - datetime.timedelta(days=3))


def test_load_adds_orders_and_coming_passages(site, clock):
    plan_for(
        site,
        site.machine(),
        interval=2,
        unit="semaine",
        starts_on=D(2026, 1, 5),
        expected_minutes=30,
        user_id=site.tech.user_id,
        **MINE,
    )
    plans.run(site.pk)
    found = plans.load(site.pk)
    assert found["weeks"][0] == D(2025, 12, 29)
    assert found["rows"][0]["minutes"] == [0, 30, 0, 30, 0, 30, 0, 30]


def test_lead_time_is_adjustable(site, clock):
    plan_for(site, site.machine())
    parameters.update(
        "etablissement",
        values={"maintenance.plan_lead_days": 5},
        establishment=site.tenant.establishment,
    )
    assert plans.run(site.pk) == 0
    clock(D(2026, 1, 5))
    assert plans.run(site.pk) == 1


def test_planned_place_and_equipment_are_kept(site, clock):
    room = site.place("Cuve")
    plan_for(site, scope="lieu", location_id=room.pk)
    refused("ELEMENT_UTILISE", locations.remove, room.pk)
    pump = site.machine("Pompe")
    plan_for(site, pump, name="Pompe")
    refused("ELEMENT_UTILISE", equipment.remove, pump.pk)
    assert edited(pump, name="Pompe 2").name == "Pompe 2"


# Routes.


def test_plan_routes(api, site, clock):  # noqa: F811
    boiler = site.machine()
    rita = api(site.head)
    body = {
        "name": "Filtres",
        "scope": "equipement",
        "equipment_id": str(boiler.pk),
        "interval": 3,
        "unit": "mois",
        "starts_on": "2026-01-10",
        "assignee_kind": "technicien",
        "user_id": str(site.tech.user_id),
        "expected_minutes": 60,
        "tasks": [{"label": "Laver", "needs_photo": True}],
    }
    made = rita("post", "plan-list", body=body)
    assert made.status_code == 201, made.content
    plan = made.json()
    assert (plan["next_due_on"], plan["followed"], plan["assignee"]) == ("2026-01-10", 1, "theo T")
    assert rita("post", "plan-run").json() == {"created": 1}
    shown = rita("get", "plan", plan["id"]).json()
    assert shown["targets"][0]["order"]["status"] == "planifie"
    order = rita("get", "order", shown["targets"][0]["order"]["id"]).json()
    assert order["plan"] == {"id": plan["id"], "name": "Filtres"}
    assert (order["due_on"], order["tasks"][0]["needs_photo"]) == ("2026-01-10", True)
    skipped = rita(
        "post", "plan-skip", plan["id"], body={"version": shown["version"], "reason": "Fermé"}
    ).json()
    assert skipped["next_due_on"] == "2026-07-10" and skipped["skips"][0]["by"] == "rita T"
    load = rita("get", "plan-load").json()
    assert load["rows"][0]["name"] == "theo T" and sum(load["rows"][0]["minutes"]) == 60
    assert len(rita("get", "plan-options").json()["technicians"]) >= 2
    changed = {**body, "version": skipped["version"], "name": "Filtres 2"}
    assert rita("put", "plan", plan["id"], body=changed).json()["name"] == "Filtres 2"
    gone = {"version": skipped["version"] + 1, "archived": True}
    assert rita("post", "plan-archive", plan["id"], body=gone).json()["status"] == "archive"
    assert rita("get", "plan-list").json() == []
    assert len(rita("get", "plan-list", archived="1").json()) == 1
    assert api(site.tech)("get", "plan-list").status_code == 403


def test_states_stay_consistent(site, clock):
    """Une cible a une seule ligne par plan."""
    plan = plan_for(site, site.machine())
    row = target(plan)
    with pytest.raises(IntegrityError), transaction.atomic():
        PlanTarget.objects.create(plan=plan, equipment=row.equipment)
    assert WorkOrder.objects.count() == 0

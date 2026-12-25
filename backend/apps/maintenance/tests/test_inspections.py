"""Contrats, contrôles obligatoires et alertes (3.3, RG-MPR-03, 17.1)."""

import datetime

import pytest
from django.db import DatabaseError, transaction

from apps.core.models import DomainEvent
from apps.maintenance import tasks
from apps.maintenance.models import Inspection, InspectionReport
from apps.maintenance.services import contracts, deadlines, equipment, inspections, orders

from .test_api import api, picture  # noqa: F401
from .test_places import refused
from .test_plans import clock  # noqa: F401
from .test_work import told

pytestmark = pytest.mark.django_db
D = datetime.date
PDF = b"%PDF-1.4 essai"


def check_for(site, **values):
    site.act(site.head)
    if "equipment_id" not in values:
        values.setdefault("location_id", site.boiler_room.pk)
    values = {
        "name": "Extincteurs",
        "interval_months": 12,
        "next_due_on": D(2026, 1, 10),
        "body_name": "Bureau Sûr",
        **values,
    }
    return inspections.create(site.pk, **values)


def deposit(row, **values):
    row.refresh_from_db()
    values = {"done_on": D(2026, 1, 1), "outcome": "conforme", **values}
    return inspections.report(row.pk, PDF, expected_version=row.version, **values)


def work(site, order):
    site.act(site.head)
    orders.start(order.pk, manager=True)
    return orders.finish(order.pk, solution="Vérifié", manager=True)


def test_order_waits_for_the_report(site, clock):  # noqa: F811
    """RG-MPR-03."""
    row = check_for(site)
    assert (inspections.run(), inspections.run()) == (1, 0)
    order = row.orders.get()
    assert order.warranty_reason == ""  # Rien sous garantie : aucune mention.
    assert (order.kind, order.status, order.provider_name) == (
        "controle",
        "planifie",
        "Bureau Sûr",
    )
    refused(
        "CONTROLE_OBLIGATOIRE",
        orders.cancel,
        order.pk,
        expected_version=order.version,
        reason="Pas le temps",
    )
    order = work(site, order)
    refused("RAPPORT_OBLIGATOIRE", orders.close, order.pk, expected_version=order.version)
    filed = deposit(row)
    assert (filed.order_id, filed.due_on, filed.next_due_on) == (
        order.pk,
        D(2026, 1, 10),
        D(2027, 1, 1),
    )
    assert orders.close(order.pk, expected_version=order.version).status == "cloture"
    row.refresh_from_db()
    assert row.next_due_on == D(2027, 1, 1)
    clock(D(2026, 12, 20))
    assert inspections.run() == 1


def test_overdue_check_warns_until_the_report(site, clock):  # noqa: F811
    """Scénario de recette : laisser dépasser un contrôle obligatoire."""
    row = check_for(site, next_due_on=D(2026, 1, 5))
    clock(D(2026, 1, 6))
    assert (tasks.warn_deadlines(), tasks.warn_deadlines()) == (1, 0)
    assert told(site.head).count("maintenance.inspection_overdue") == 1
    event = DomainEvent.objects.get(kind="maintenance.inspection_overdue")
    assert event.payload["inspection_id"] == str(row.pk)
    assert inspections.overdue(site.pk, D(2026, 1, 6)).get() == row
    deposit(row)
    assert not inspections.overdue(site.pk, D(2026, 1, 6)).exists()


def test_alerts_leave_once_per_step(site, clock):  # noqa: F811
    contracts.create(
        site.pk,
        name="Froid",
        supplier_name="Froid SA",
        starts_on=D(2025, 1, 1),
        ends_on=D(2026, 3, 2),
    )
    site.machine("Neuf", warranty_until=D(2026, 3, 2))
    clock(D(2025, 12, 31))
    assert deadlines.warn(site.pk) == 0
    sent = []
    for day in (D(2026, 1, 1), D(2026, 1, 2), D(2026, 1, 31), D(2026, 2, 23), D(2026, 3, 1)):
        clock(day)
        sent.append(deadlines.warn(site.pk))
    assert sent == [2, 0, 2, 2, 0]
    kinds = told(site.head)
    assert kinds.count("maintenance.deadline_contrat") == 3
    assert kinds.count("maintenance.deadline_garantie") == 3
    # Une garantie finie sort de la liste, un contrat fini y reste jusqu'à son renouvellement.
    late = deadlines.upcoming(site.pk, D(2026, 3, 5))
    assert [(d["kind"], d["days"]) for d in late] == [("contrat", -3)]


def test_postponing_is_skipping(site, clock):  # noqa: F811
    row = check_for(site, next_due_on=D(2026, 3, 1))

    def move(day):
        row.refresh_from_db()
        return inspections.update(
            row.pk,
            expected_version=row.version,
            name=row.name,
            interval_months=12,
            next_due_on=day,
            body_name=row.body_name,
        )

    move(D(2026, 4, 1))  # Une saisie à corriger, bien avant l'échéance.
    move(D(2026, 1, 10))
    inspections.run()
    refused("CONTROLE_OBLIGATOIRE", move, D(2026, 6, 1))
    clock(D(2026, 2, 1))
    refused("CONTROLE_OBLIGATOIRE", move, D(2026, 6, 1))


def test_check_that_no_longer_applies(site, clock):  # noqa: F811
    lift = site.machine("Ascenseur")
    row = check_for(site, equipment_id=lift.pk)
    inspections.run()
    order = row.orders.get()
    refused("MOTIF_OBLIGATOIRE", inspections.archive, row.pk, expected_version=1, archived=True)
    inspections.archive(row.pk, expected_version=1, archived=True, reason="Ascenseur démonté")
    orders.cancel(order.pk, expected_version=order.version, reason="Démonté")
    equipment.set_status(lift.pk, "sorti", reason="Démonté")
    other = site.machine("Monte-charge")
    check_for(site, equipment_id=other.pk, name="Monte-charge")
    equipment.set_status(other.pk, "sorti", reason="Vendu")
    clock(D(2026, 5, 1))
    assert inspections.run() == 0 and deadlines.warn(site.pk) == 0


def test_report_rules(site, clock):  # noqa: F811
    row = check_for(site, body_name="")
    refused("DATES_INVALIDES", deposit, row, done_on=D(2026, 1, 2))
    refused("ORGANISME_OBLIGATOIRE", deposit, row)
    refused("DATES_INVALIDES", deposit, row, body_name="Bureau", next_due_on=D(2026, 1, 1))
    # Non conforme : l'organisme fixe lui-même la contre-visite.
    filed = deposit(row, body_name="Bureau", outcome="non_conforme", next_due_on=D(2026, 1, 12))
    refused("DATES_INVALIDES", deposit, row, body_name="Bureau", done_on=D(2025, 12, 1))
    inspections.run()
    assert row.orders.get().due_on == D(2026, 1, 12)
    with pytest.raises(DatabaseError), transaction.atomic():
        InspectionReport.objects.filter(pk=filed.pk).update(outcome="conforme")
    refused("LIEU_OBLIGATOIRE", check_for, site, location_id=None)


def test_contract_covers_equipment(site, clock):  # noqa: F811
    unit = site.machine("Chambre froide")
    values = {"name": "Froid", "supplier_name": "Froid SA", "starts_on": D(2025, 1, 1)}
    refused("DATES_INVALIDES", contracts.create, site.pk, **values, ends_on=D(2024, 1, 1))
    refused("FOURNISSEUR_INCONNU", contracts.create, site.pk, **{**values, "supplier_name": " "})
    row = contracts.create(site.pk, **values, ends_on=D(2026, 6, 1), equipment_ids=[unit.pk])
    assert contracts.covering(unit) == [row]
    clock(D(2026, 7, 1))
    assert contracts.covering(unit) == []
    row = contracts.update(
        row.pk, expected_version=row.version, **values, ends_on=D(2027, 6, 1), equipment_ids=[]
    )
    assert not row.covered.exists()
    equipment.remove(unit.pk)


def test_contract_and_check_routes(api, site, clock):  # noqa: F811
    unit = site.machine("Chambre froide")
    rita = api(site.head)
    options = rita("get", "contract-options").json()
    body = {
        "name": "Froid",
        "supplier_name": "Froid SA",
        "starts_on": "2025-01-01",
        "ends_on": "2026-02-01",
        "amount": "1200",
        "response_hours": 4,
        "equipment_ids": [str(unit.pk)],
    }
    made = rita("post", "contract-list", body=body)
    assert made.status_code == 201, made.content
    contract = made.json()
    assert (contract["days_left"], contract["currency"]) == (31, options["currency"])
    assert contract["amount"].startswith("1200") and not contract["has_file"]
    assert rita("get", "contract-file", contract["id"]).status_code == 204
    sent = rita("post", "contract-file", contract["id"], body={"file": picture()}, raw=True)
    assert sent.status_code == 200 and sent.json()["has_file"]
    assert rita("get", "contract-file", contract["id"]).status_code == 200
    covered = rita("get", "equipment", unit.pk).json()["contracts"]
    assert covered[0]["response_hours"] == 4 and "amount" not in covered[0]

    row = rita(
        "post",
        "inspection-list",
        body={
            "name": "Gaz",
            "interval_months": 6,
            "next_due_on": "2025-12-30",
            "location_id": str(site.boiler_room.pk),
        },
    ).json()
    board = rita("get", "board").json()
    assert [d["name"] for d in board["overdue_inspections"]] == ["Gaz"]
    assert [d["name"] for d in board["deadlines"]] == ["Froid"]
    # Le technicien voit le contrôle dépassé, pas les contrats.
    theirs = api(site.tech)("get", "board").json()
    assert theirs["overdue_inspections"] and theirs["deadlines"] == []
    assert api(site.tech)("get", "contract-list").status_code == 403
    rita = api(site.head)
    filed = rita(
        "post",
        "inspection-reports",
        row["id"],
        body={
            "file": picture(),
            "version": row["version"],
            "done_on": "2025-12-31",
            "outcome": "avec_reserves",
            "body_name": "Bureau",
            "remarks": "Joint à changer",
        },
        raw=True,
    )
    assert filed.status_code == 201, filed.content
    data = filed.json()
    assert (data["next_due_on"], data["days_left"]) == ("2026-06-30", 180)
    assert rita("get", "inspection-report", data["reports"][0]["id"]).status_code == 200
    assert rita("get", "board").json()["overdue_inspections"] == []
    assert Inspection.objects.count() == 1

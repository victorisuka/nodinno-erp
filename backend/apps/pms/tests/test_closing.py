"""Clôture de journée et rapports (spécifications du PMS, section 11 ; lot P-L8)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.core.context import tenant_context
from apps.core.models import Notification
from apps.pms.models import Charge, Closure, HousekeepingTask
from apps.pms.services import closing, exports, folios, reservations, rooms, stays
from apps.socle.services import cash, customers

from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        customers.update_sensitive(
            tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0004"}]
        )
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=3)


def clock(monkeypatch, h, days):
    """L'horloge de l'hôtel avance ; la date d'exploitation, elle, attend la clôture."""
    monkeypatch.setattr(rooms, "clock_day", lambda establishment_id: h["start"] + days * DAY)


def staying(h, nights=3, room=0):
    return stays.check_in(book(h, offset=0, nights=nights).pk, room_id=h["rooms"][room].pk)


# Date d'exploitation (11.1, RG-PMS-04, RG-CLO-05).


def test_the_operating_date_moves_only_at_closure(h, monkeypatch):
    assert rooms.today(h["eid"]) == h["start"]
    closing.close(h["eid"])
    assert rooms.today(h["eid"]) == h["start"] + DAY
    clock(monkeypatch, h, 3)  # Deux clôtures oubliées : on travaille sur l'ancienne date.
    assert rooms.today(h["eid"]) == h["start"] + DAY
    assert "2 journées à clôturer" in closing.checks(h["eid"])["warnings"][0]


def test_a_day_not_yet_begun_is_not_closed(h):
    closing.close(h["eid"])
    error = refused("CLOTURE_BLOQUEE", closing.close, h["eid"])
    assert "pas encore commencée" in str(error.detail)


# Contrôles bloquants (11.2, RG-CLO-03).


def test_pending_arrivals_departures_and_cash_block_the_closure(h, monkeypatch):
    expected = book(h, offset=0, nights=1)
    leaving = staying(h, nights=1, room=1)
    error = refused("CLOTURE_BLOQUEE", closing.close, h["eid"])
    assert expected.number in str(error.detail)
    reservations.no_show(expected.pk, held=held(h))
    closing.close(h["eid"])  # Le client de la 102 dort cette nuit.
    clock(monkeypatch, h, 1)
    error = refused("CLOTURE_BLOQUEE", closing.close, h["eid"])
    assert f"Départ non enregistré : {leaving.number}" in str(error.detail)
    assert not Closure.objects.filter(day=h["start"] + DAY).exists()  # Rien n'a changé.


def test_an_open_cash_session_blocks_the_closure(h):
    register = cash.add_register(
        establishment_id=h["eid"], code="R1", name="Réception", currency="USD"
    )
    cash.open(register.pk, user_id=h["tenant"].user.id, floats={"USD": 0})
    error = refused("CLOTURE_BLOQUEE", closing.close, h["eid"])
    assert "Caisse encore ouverte : Réception" in str(error.detail)


# Postage et rapport figé (11.2, 11.3, RG-CLO-01, RG-CLO-02, RG-CLO-06).


def test_closure_posts_one_night_and_freezes_the_figures(h):
    stay = staying(h, nights=3).stay
    closure = closing.close(h["eid"])
    nights = Charge.objects.filter(stay=stay, origin="nuit")
    assert [(c.night_date, c.operating_date) for c in nights] == [(h["start"], h["start"])]
    report = closure.report
    assert (report["available"], report["occupied"], report["occupancy"]) == (3, 1, "0.3333")
    assert (report["room_revenue"], report["adr"], report["revpar"]) == ("80.00", "80.00", "26.67")
    assert report["by_type"] == {"DBL": {"rooms": 1, "revenue": "80.00"}}
    assert report["charges"]["hebergement"] == {"total_ht": "80.00", "total": "92.80"}
    assert folios.post_due_nights(stay.reservation_id) == []  # Déjà postée.
    with pytest.raises(DatabaseError), transaction.atomic():
        Closure.objects.filter(pk=closure.pk).update(report={})
    with pytest.raises(DatabaseError), transaction.atomic():
        Closure.objects.filter(pk=closure.pk).delete()


def test_closure_prepares_the_next_housekeeping_list(h):
    staying(h, nights=3)
    closing.close(h["eid"])
    tasks = HousekeepingTask.objects.filter(day=h["start"] + DAY)
    assert [(t.room.number, t.reason) for t in tasks] == [("101", "recouche")]


def test_out_of_service_rooms_are_not_available(h):
    rooms.block(h["rooms"][2].pk, reason="Travaux", start_date=h["start"])
    report = closing.close(h["eid"]).report
    assert (report["out_of_service"], report["available"]) == (1, 2)


# Rapports sur une période (11.3).


def test_period_report_adds_up_the_frozen_days(h, monkeypatch):
    staying(h, nights=3, room=0)
    staying(h, nights=3, room=1)
    closing.close(h["eid"])
    clock(monkeypatch, h, 1)
    closing.close(h["eid"])
    report = closing.period(h["eid"], h["start"], h["start"] + DAY)
    assert [d["occupied"] for d in report["days"]] == [2, 2]
    totals = report["totals"]
    assert (totals["occupied"], totals["available"], totals["occupancy"]) == (4, 6, "0.6667")
    assert (totals["room_revenue"], totals["adr"], totals["revpar"]) == ("320.00", "80.00", "53.33")
    assert report["by_type"] == [{"code": "DBL", "rooms": 4, "revenue": "320.00"}]
    balances = closing.balances(h["eid"])
    assert [row["balance"] for row in balances] == ["185.60", "185.60"]


def test_the_workbook_repeats_the_reports(h):
    staying(h, nights=3)
    closing.close(h["eid"])
    made = exports.operations(h["eid"], h["start"], h["start"])
    sheets = {sheet.name: sheet.rows for sheet in made["sheets"]}
    (day,) = sheets["Journées"]
    assert day[:4] == [h["start"], 3, 1, D("0.3333")] and day[5] == D("80.00")
    assert sheets["Par type"] == [[h["start"], "DBL", 1, "USD", D("80.00")]]
    assert sheets["Par famille"][0][3] == D("80.00")
    assert [row[-1] for row in sheets["Soldes à ce jour"]] == [D("92.80")]
    assert made["content"].startswith(b"PK")


def test_an_invoiced_night_keeps_the_kind_of_its_tax(h):
    new, old = book(h, offset=0, nights=1), book(h, offset=0, nights=1)
    for night in old.nights.all():  # Réservée avant la correction.
        night.taxes = [{k: t[k] for k in ("code", "name", "rate", "amount")} for t in night.taxes]
        night.save()
    for rank, reservation in enumerate((new, old)):
        stays.check_in(reservation.pk, room_id=h["rooms"][rank].pk)
    closing.close(h["eid"])
    nights = Charge.objects.filter(origin=Charge.Origin.NIGHT)
    assert [[(t["kind"], t["mode"]) for t in charge.taxes] for charge in nights] == [
        [("pourcentage", "ajoutee")]
    ] * 2


def test_forgotten_closure_notifies_once(h, monkeypatch):
    closing.close(h["eid"])
    assert closing.remind(h["eid"]) == 0  # À jour.
    clock(monkeypatch, h, 2)
    assert closing.remind(h["eid"]) >= 1
    assert closing.remind(h["eid"]) == 0
    assert Notification.objects.filter(kind="closure.late").exists()


def test_api_check_and_close(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    book(h, offset=0, nights=1)
    check = client.get("/api/v1/pms/closure/check", headers=headers).json()
    assert check["day"] == str(h["start"]) and len(check["blockers"]) == 1
    refused_close = client.post("/api/v1/pms/closures", headers=headers)
    assert refused_close.json()["code"] == "CLOTURE_BLOQUEE"
    assert not Closure.objects.exists()
    response = client.get(
        f"/api/v1/pms/reports/period?start={h['start']}&end={h['start']}", headers=headers
    )
    assert response.status_code == 200 and response.json()["days"] == []

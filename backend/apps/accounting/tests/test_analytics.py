"""Analytique et résultat de l'hôtel (Comptabilité, sections 11.1 à 11.3, lot C-L8)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounting.models import (
    AnalyticEntry,
    AnalyticLine,
    PostingRule,
    RuleLine,
    RuleVersion,
)
from apps.accounting.services import (
    analytics,
    closing_checks,
    departments,
    entries,
    hotel_results,
    periods,
)
from apps.core.models import AuditLog
from apps.core.services import modules
from apps.core.services.legal_entities import VersionConflict
from apps.pms.models import Closure

from .conftest import load
from .test_entries import book, fix, line, service, with_mfa, write
from .test_ledger import account, close, colleague, headers, month, refused, second_place

pytestmark = pytest.mark.django_db
D = Decimal
START, TODAY = datetime.date(2026, 3, 1), datetime.date(2026, 3, 10)


@pytest.fixture
def hotel(active):
    load(
        active,
        "numéro;intitulé\n4711;Attente\n18;Liaison\n601;Boissons\n602;Matières\n66;Personnel\n"
        "68;Dotations\n701;Boissons vendues\n702;Repas\n",
    )
    fix("accounting.self_validation_limit", 100000)
    fix("accounting.attachment_threshold", 100000)
    return active


@pytest.fixture
def annex(alpha):
    return second_place(alpha)


def moved(ledger, tenant, number, amount, code="ADM", place=None, **more):
    """Charge ou produit, contre le compte d'attente du même établissement."""
    where = {"establishment_id": (place or tenant.establishment).pk}
    amount = D(amount)
    sides = ({"debit": amount}, {"credit": amount})
    mine, other = sides if number[0] == "6" else reversed(sides)
    rows = [
        line(ledger, tenant, number, **mine, department_id=service(ledger, code).pk, **where),
        line(ledger, tenant, "4711", **other, **where),
    ]
    entry = book(ledger, tenant, rows, **more)
    return entry.lines.get(account__number=number)


def share(place, value=None, department=None):
    return {
        "establishment_id": place.pk,
        "department_id": department and department.pk,
        "value": value and D(value),
    }


def key(ledger, *shares, basis="pourcentage", label="Clé"):
    return analytics.create_key(ledger.pk, label=label, basis=basis, shares=list(shares))


def allocation(ledger, tenant, used, code="ADM", accounts=(), label="Siège"):
    return analytics.create_allocation(
        ledger.pk,
        label=label,
        establishment_id=tenant.establishment.pk,
        department_id=service(ledger, code).pk,
        accounts=list(accounts),
        key_id=used.pk,
    )


def run(ledger, number=3):
    return analytics.run(ledger.pk, month(ledger, number).pk)["count"]


def state(ledger, number=3):
    rows = analytics.situation(ledger, month(ledger, number).pk)["rows"]
    return [(row["state"], row["planned"], row["written"]) for row in rows]


def written(ledger):
    """{(établissement, service): montant} des écritures analytiques en vigueur."""
    found = {}
    for row in analytics.active_lines(ledger).select_related("establishment", "department"):
        mark = (row.establishment.code, row.department.code)
        found[mark] = found.get(mark, 0) + row.amount
    return found


def result(ledger, *places, start=START, end=TODAY):
    return hotel_results.show(ledger, start=start, end=end, sites={p.pk for p in places})


def totals(found):
    return {name: total["amount"] for name, total in found["totals"].items()}


def allowed(tenant, ledger, line_id, amount=None, code="RES", reason="Mauvais service"):
    return analytics.reclassify(
        ledger.pk,
        line_id,
        establishment_id=tenant.establishment.pk,
        department_id=service(ledger, code).pk,
        amount=amount and D(amount),
        reason=reason,
    )


# Clés.


def test_a_percentage_key_makes_a_hundred(hotel, alpha, annex):
    home = alpha.establishment
    refused("CLE_INCOMPLETE", key, hotel, share(home, 60), share(annex, 39))
    refused("CLE_INCOMPLETE", key, hotel, share(home, 60), share(annex))
    refused("CLE_INCOMPLETE", key, hotel)
    refused("PART_EN_DOUBLE", key, hotel, share(home, 50), share(home, 50))
    made = key(hotel, share(home, 60), share(annex, 40))
    assert [s.value for s in made.shares.all()] == [60, 40]
    refused("CODE_EXISTANT", key, hotel, share(home, 100))
    # Par chambres, deux services du même hôtel auraient le même poids.
    twice = (share(home), share(home, department=service(hotel, "HEB")))
    refused("PART_EN_DOUBLE", key, hotel, *twice, basis="chambres_occupees", label="Autre")


def test_a_key_changes_with_its_version_and_trace(hotel, alpha, annex):
    made = key(hotel, share(alpha.establishment, 60), share(annex, 40))
    with pytest.raises(VersionConflict):
        analytics.update_key(hotel.pk, made.pk, expected_version=9, label="X")
    # Changer de base garde les parts, si elles suffisent.
    analytics.update_key(hotel.pk, made.pk, expected_version=1, basis="surface")
    refused("CLE_INCOMPLETE", analytics.update_key, hotel.pk, made.pk, expected_version=2,
            basis="pourcentage", shares=[share(annex, 50)])  # fmt: skip
    allocation(hotel, alpha, made)
    refused(
        "CLE_UTILISEE",
        analytics.update_key,
        hotel.pk,
        made.pk,
        expected_version=2,
        status="archive",
    )
    trace = AuditLog.objects.get(action="allocation_key.shares")
    assert trace.after["shares"][0]["value"] == "60.0000"


# Répartitions.


def test_a_shared_cost_follows_its_key(hotel, alpha, annex):
    moved(hotel, alpha, "605", 100)
    allocation(hotel, alpha, key(hotel, share(alpha.establishment, 60), share(annex, 40)))
    assert state(hotel) == [("a_faire", 40, 0)]
    assert run(hotel) == 1
    assert state(hotel) == [("a_jour", 40, 40)]
    home = alpha.establishment.code
    assert written(hotel) == {(home, "ADM"): -40, ("H2", "ADM"): 40}
    assert run(hotel) == 0 and AnalyticEntry.objects.count() == 1
    entry = AnalyticEntry.objects.get()
    assert [row["weight"] for row in entry.weights] == ["60.0000", "40.0000"]


def test_the_rounding_goes_to_the_last_share():
    parts = analytics.spread(D(100), [D(1), D(1), D(1)], D("0.01"))
    assert parts == [D("33.33"), D("33.33"), D("33.34")] and sum(parts) == 100
    assert analytics.spread(D(-1), [D(2), D(1)], D(1)) == [-1, 0]


def test_a_new_charge_redoes_the_month(hotel, alpha, annex):
    moved(hotel, alpha, "605", 100)
    allocation(hotel, alpha, key(hotel, share(annex, 100)))
    run(hotel)
    moved(hotel, alpha, "66", 50)
    assert state(hotel) == [("a_refaire", 150, 100)]
    assert run(hotel) == 1 and state(hotel) == [("a_jour", 150, 150)]
    old, new = AnalyticEntry.objects.order_by("created_at")
    assert old.undone_reason == "Répartition refaite" and new.undone_at is None


def test_only_the_chosen_accounts_leave(hotel, alpha, annex):
    moved(hotel, alpha, "605", 100)
    moved(hotel, alpha, "66", 50)
    used = key(hotel, share(annex, 100))
    first = allocation(hotel, alpha, used, accounts=["66"])
    run(hotel)
    assert written(hotel)[("H2", "ADM")] == 50
    refused("CHARGE_DEJA_REPARTIE", allocation, hotel, alpha, used, label="Tout")
    refused("COMPTE_INVALIDE", allocation, hotel, alpha, used, accounts=["70"], label="B")
    refused("COMPTE_INVALIDE", allocation, hotel, alpha, used, accounts=["699"], label="B")
    assert allocation(hotel, alpha, used, accounts=["605"], label="Eau")
    # Archivée, elle rend sa charge au prochain passage.
    analytics.update_allocation(hotel.pk, first.pk, expected_version=1, status="archive")
    assert run(hotel) == 1
    assert written(hotel)[("H2", "ADM")] == 100


def test_rooms_and_revenue_give_the_weights(hotel, alpha, annex):
    moved(hotel, alpha, "605", 100)
    home = alpha.establishment
    by_rooms = key(hotel, share(home), share(annex), basis="chambres_occupees", label="Chambres")
    row = allocation(hotel, alpha, by_rooms)
    (found,) = analytics.situation(hotel, month(hotel, 3).pk)["rows"]
    assert "aucune valeur" in found["problem"] and found["state"] == "a_faire"
    assert run(hotel) == 0
    for place, rooms in ((home, 30), (annex, 10)):
        open_hotel(place)
        night(place, rooms)
    assert state(hotel) == [("a_faire", 25, 0)]
    moved(hotel, alpha, "706", 100, "HEB")
    moved(hotel, alpha, "702", 300, "RES")
    desk, kitchen = service(hotel, "HEB"), service(hotel, "RES")
    by_sales = key(
        hotel,
        share(home, department=desk),
        share(home, department=kitchen),
        basis="chiffre_affaires",
        label="Ventes",
    )
    analytics.update_allocation(hotel.pk, row.pk, expected_version=1, key_id=by_sales.pk)
    run(hotel)
    assert written(hotel) == {
        (home.code, "ADM"): -100,
        (home.code, "HEB"): 25,
        (home.code, "RES"): 75,
    }


def test_two_allocations_do_not_depend_on_their_order(hotel, alpha):
    """Ce qu'une répartition envoie n'est pas réparti à nouveau par une autre."""
    moved(hotel, alpha, "605", 100)
    moved(hotel, alpha, "605", 10, "ENT")
    home = alpha.establishment
    to_upkeep = key(hotel, share(home, 100, service(hotel, "ENT")), label="A")
    to_rooms = key(hotel, share(home, 100, service(hotel, "HEB")), label="B")
    allocation(hotel, alpha, to_upkeep, "ADM", label="Z")
    allocation(hotel, alpha, to_rooms, "ENT", label="A")
    assert run(hotel) == 2 and run(hotel) == 0
    assert written(hotel) == {
        (home.code, "ADM"): -100,
        (home.code, "ENT"): 90,
        (home.code, "HEB"): 10,
    }


def test_a_closed_month_keeps_its_allocations(hotel, alpha, annex):
    day = datetime.date(2026, 1, 15)
    moved(hotel, alpha, "605", 100, day=day)
    allocation(hotel, alpha, key(hotel, share(annex, 100)))
    january = month(hotel, 1)
    checks = {row["code"]: row for row in closing_checks.found(hotel, january.ends_on)}
    assert not checks["REPARTITION_A_FAIRE"]["blocking"]
    assert checks["REPARTITION_A_FAIRE"]["detail"] == "Siège"
    run(hotel, 1)
    codes = {row["code"] for row in closing_checks.found(hotel, january.ends_on)}
    assert "REPARTITION_A_FAIRE" not in codes
    assert AnalyticEntry.objects.get().day == january.ends_on
    close(hotel, 1, **justified(hotel, january))
    refused("PERIODE_FERMEE", run, hotel, 1)
    entry = AnalyticEntry.objects.get()
    refused("PERIODE_FERMEE", analytics.undo, hotel.pk, entry.pk, reason="x")


def justified(ledger, period):
    found = periods.checks(ledger, period)
    assert not [row for row in found if row["blocking"]], found
    return {"justifications": {row["code"]: "Vu" for row in found}}


# Reclassement.


def test_a_line_changes_service_in_part(hotel, alpha):
    row = moved(hotel, alpha, "605", 100)
    allowed(alpha, hotel, row.pk, 30)
    refused("MONTANT_INVALIDE", allowed, alpha, hotel, row.pk, 71)
    allowed(alpha, hotel, row.pk)
    home = alpha.establishment.code
    assert written(hotel) == {(home, "ADM"): -100, (home, "RES"): 100}
    refused("MONTANT_INVALIDE", allowed, alpha, hotel, row.pk)
    row.refresh_from_db()
    assert row.department.code == "ADM"  # La comptabilité générale n'a pas bougé.
    made = AnalyticEntry.objects.order_by("created_at").first()
    refused("MOTIF_OBLIGATOIRE", analytics.undo, hotel.pk, made.pk, reason=" ")
    analytics.undo(hotel.pk, made.pk, reason="Erreur")
    refused("DEJA_ANNULEE", analytics.undo, hotel.pk, made.pk, reason="Erreur")
    assert written(hotel) == {(home, "ADM"): -70, (home, "RES"): 70}


def test_what_cannot_be_reclassified(hotel, alpha):
    row = moved(hotel, alpha, "605", 100)
    refused("RECLASSEMENT_INUTILE", allowed, alpha, hotel, row.pk, code="ADM")
    refused("MOTIF_OBLIGATOIRE", allowed, alpha, hotel, row.pk, reason=" ")
    other = row.entry.lines.get(account__number="4711")
    refused("COMPTE_INVALIDE", allowed, alpha, hotel, other.pk)
    rows = [line(hotel, alpha, "605", 5), line(hotel, alpha, "4711", 0, 5)]
    draft = write(hotel, alpha, rows)
    refused("ECRITURE_NON_VALIDEE", allowed, alpha, hotel, draft.lines.first().pk)


def test_an_income_keeps_its_side(hotel, alpha):
    row = moved(hotel, alpha, "706", 80, "HEB")
    allowed(alpha, hotel, row.pk, 30)
    home = alpha.establishment.code
    assert written(hotel) == {(home, "HEB"): 30, (home, "RES"): -30}


def test_a_correction_takes_the_reclassification_back(hotel, alpha):
    row = moved(hotel, alpha, "605", 100)
    allowed(alpha, hotel, row.pk)
    entries.correct(hotel.pk, row.entry_id, expected_version=row.entry.version, reason="Doublon")
    assert written(hotel) == {}
    assert totals(result(hotel, alpha.establishment))["net"] == 0


def test_a_correction_after_closing_is_balanced_later(hotel, alpha):
    row = moved(hotel, alpha, "605", 100, day=datetime.date(2026, 1, 15))
    allowed(alpha, hotel, row.pk)
    close(hotel, 1, **justified(hotel, month(hotel, 1)))
    row.entry.refresh_from_db()
    entries.correct(hotel.pk, row.entry_id, expected_version=row.entry.version, reason="Doublon")
    assert set(written(hotel).values()) == {0}
    march = result(hotel, alpha.establishment)
    assert {s["code"]: s["result"] for s in march["services"]} == {"RES": 100}


# Résultat de l'hôtel.


def activity(hotel, alpha):
    moved(hotel, alpha, "706", 1000, "HEB")
    moved(hotel, alpha, "702", 500, "RES")
    moved(hotel, alpha, "602", 150, "RES")
    moved(hotel, alpha, "66", 300, "HEB")
    moved(hotel, alpha, "605", 200, "ENE")
    moved(hotel, alpha, "605", 100, "GES")
    moved(hotel, alpha, "68", 50, "ADM")


def test_the_result_reads_by_service(hotel, alpha):
    activity(hotel, alpha)
    found = result(hotel, alpha.establishment)
    assert totals(found) == {
        "income": 1500,
        "operated": 1050,
        "shared": -200,
        "gross": 850,
        "after": -100,
        "below": -50,
        "unsorted": 0,
        "net": 700,
    }
    assert [(s["code"], s["section"], s["result"]) for s in found["services"]] == [
        ("HEB", "exploite", 700),
        ("RES", "exploite", 350),
        ("ENE", "non_reparti", -200),
        ("GES", "apres_rbe", -100),
    ]
    desk = found["services"][0]
    assert [(row["code"], row["amount"]) for row in desk["lines"]] == [
        ("produits", 1000),
        ("personnel", -300),
    ]
    # Les dotations sont sous le résultat brut, même saisies dans un service.
    assert [(row["code"], row["amount"]) for row in found["below"]] == [("dotations", -50)]
    assert found["bridge"]["books"] == found["bridge"]["net"] == 700
    assert found["totals"]["net"]["previous"] is None


def test_drafts_and_unsorted_services_are_shown_apart(hotel, alpha):
    departments.create(hotel.pk, code="SPA", label="Spa")
    moved(hotel, alpha, "706", 100, "SPA")
    write(hotel, alpha, [line(hotel, alpha, "605", 5), line(hotel, alpha, "4711", 0, 5)])
    found = result(hotel, alpha.establishment)
    assert found["drafts"] == 1 and totals(found)["unsorted"] == 100
    assert totals(found)["net"] == 100 and totals(found)["income"] == 0


def test_the_general_total_never_changes(hotel, alpha, annex):
    """RG-ANA-01, et l'écart d'un établissement expliqué ligne par ligne (11.2)."""
    activity(hotel, alpha)
    allocation(hotel, alpha, key(hotel, share(alpha.establishment, 25), share(annex, 75)), "ENE")
    run(hotel)
    whole = result(hotel, alpha.establishment, annex)
    assert totals(whole)["net"] == whole["bridge"]["books"] == 700
    assert whole["bridge"]["moves"] == []
    mine, theirs = result(hotel, alpha.establishment), result(hotel, annex)
    assert mine["bridge"]["books"] == 700 and totals(mine)["net"] == 850
    assert [(m["label"], m["amount"]) for m in mine["bridge"]["moves"]] == [("Siège", 150)]
    assert theirs["bridge"]["books"] == 0 and totals(theirs)["net"] == -150
    for found in (mine, theirs):
        moves = sum(m["amount"] for m in found["bridge"]["moves"])
        assert found["bridge"]["books"] + moves == found["bridge"]["net"]


def test_last_year_stands_beside(hotel, alpha, today):
    moved(hotel, alpha, "706", 100, "HEB")
    today.day = datetime.date(2027, 3, 10)
    periods.add_next_year(hotel.pk)
    periods.open_due(hotel)
    moved(hotel, alpha, "706", 130, "HEB", day=datetime.date(2027, 3, 5))
    moved(hotel, alpha, "605", 10, "ENT", day=datetime.date(2027, 3, 5))
    start = datetime.date(2027, 3, 1)
    found = result(hotel, alpha.establishment, start=start, end=today.day)
    assert found["totals"]["income"] == {"amount": 130, "previous": 100, "budget": None}
    assert [(s["code"], s["previous"]) for s in found["services"]] == [("HEB", 100), ("ENT", 0)]


# Indicateurs.


def open_hotel(place):
    if modules.situation().state(place.pk, "pms") != modules.State.ACTIVE:
        modules.activate(place.pk, "pms")


def night(place, occupied, day=datetime.date(2026, 3, 9), available=50, revenue="1000.00"):
    return Closure.objects.create(
        establishment=place,
        day=day,
        report={
            "day": day.isoformat(),
            "currency": "USD",
            "available": available,
            "occupied": occupied,
            "room_revenue": revenue,
            "no_shows": 0,
            "by_type": {},
        },
    )


def ruled(ledger, kind, family, number, side, code):
    rule = PostingRule.objects.create(ledger=ledger, kind=kind, family=family)
    version = RuleVersion.objects.create(
        rule=rule, number=1, valid_from=datetime.date(2026, 1, 1), status="brouillon"
    )
    RuleLine.objects.create(
        rule_version=version,
        position=1,
        side=side,
        source="fixe",
        account=account(ledger, number),
        department=service(ledger, code),
    )
    return version


def test_indicators_read_the_closed_days(hotel, alpha, today):
    activity(hotel, alpha)
    found = result(hotel, alpha.establishment)
    assert all(value is None for key, value in found["indicators"].items() if key != "staff_share")
    open_hotel(alpha.establishment)
    night(alpha.establishment, 20)
    versions = [
        ruled(hotel, "sale", "hebergement", "706", "credit", "HEB"),
        ruled(hotel, "sale", "restauration", "702", "credit", "RES"),
        ruled(hotel, "stock_exit", "matieres", "602", "debit", "RES"),
    ]
    for version in versions:
        RuleVersion.objects.filter(pk=version.pk).update(
            status="publiee", published_at=timezone.now(), published_by=alpha.user
        )
    found = result(hotel, alpha.establishment)
    (row,) = found["hotels"]
    assert (row["occupied"], row["available"], row["adr"], row["revpar"]) == (
        20,
        50,
        "50.00",
        "20.00",
    )
    assert row["days"] == 1 and row["missing_days"] == 8  # Du 1er au 9 ; le 10 est en cours.
    # Un mois incomplet ne donne aucun chiffre par chambre, seulement les ratios.
    assert found["indicators"]["income_per_available"] is None
    assert found["indicators"]["cost_per_occupied"] is None
    for number in range(1, 9):
        day = datetime.date(2026, 3, number)
        night(alpha.establishment, 0, day, available=0, revenue="0.00")
    found = result(hotel, alpha.establishment)
    assert found["indicators"] == {
        "income_per_available": 30,
        "gross_per_available": 17,
        "cost_per_occupied": 15,
        "staff_share": D("0.2000"),
        "food_cost": D("0.3000"),
        "drink_cost": None,
    }


# Ce que la base garantit.


def test_the_database_keeps_totals_and_history(hotel, alpha):
    row = moved(hotel, alpha, "605", 100)
    made = allowed(alpha, hotel, row.pk)
    for change in (
        lambda: AnalyticEntry.objects.filter(pk=made.pk).update(label="X"),
        lambda: AnalyticLine.objects.filter(entry=made).update(amount=1),
        lambda: AnalyticLine.objects.filter(entry=made).delete(),
        lambda: AnalyticEntry.objects.filter(pk=made.pk).delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()
    with pytest.raises(DatabaseError, match="total d'aucun compte"), transaction.atomic():
        AnalyticLine.objects.create(
            entry=made,
            position=3,
            account=row.account,
            establishment=alpha.establishment,
            department=row.department,
            amount=5,
        )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


# API et droits.


def test_api_from_key_to_result(client, hotel, alpha, annex):
    client.force_login(alpha.user)

    def call(method, name, data=None, args=(), code=200):
        response = getattr(client, method)(
            reverse(f"accounting-{name}", args=args),
            data=data,
            headers=headers(alpha),
            **({} if method == "get" else {"content_type": "application/json"}),
        )
        assert response.status_code == code, response.content
        return response.json()

    row = moved(hotel, alpha, "605", 100)
    home, march = str(alpha.establishment.pk), str(month(hotel, 3).pk)
    shares = [
        {"establishment_id": home, "value": "60"},
        {"establishment_id": str(annex.pk), "value": "40"},
    ]
    body = {"label": "Clé", "basis": "pourcentage", "shares": shares}
    (made,) = call("post", "allocation-key-list", body, code=201)
    assert made["shares"][1]["establishment"] == "Second"
    body = {
        "label": "Siège",
        "establishment_id": home,
        "department_id": str(service(hotel).pk),
        "key_id": made["id"],
    }
    (rule,) = call("post", "allocation-list", body, code=201)
    assert rule["accounts"] == [] and rule["key"] == "Clé"
    assert call("get", "allocation-month", args=[march])["rows"][0]["planned"] == "40.00"
    found = call("post", "allocation-month", {}, [march])
    assert (found["rows"][0]["state"], found["name"], found["open"]) == (
        "a_jour",
        "03/2026",
        True,
    )
    body = {
        "line_id": str(row.pk),
        "establishment_id": home,
        "department_id": str(service(hotel, "HEB").pk),
        "amount": "25",
        "reason": "Lingerie",
    }
    entry = call("post", "analytic-entry-list", body, code=201)
    assert entry["lines"][0]["reference"] == "OD-2026-000001"
    assert call("get", "analytic-entry-list")["count"] == 2
    call("post", "analytic-entry-undo", {"reason": "Erreur"}, [entry["id"]])
    assert call("get", "analytic-entry-list", {"live": "true"})["count"] == 1
    period = {"start": "2026-03-01", "end": "2026-03-10"}
    whole = call("get", "hotel-result", period)
    assert whole["totals"]["net"] == {
        "amount": "-100.00",
        "previous": None,
        "budget": None,
    }
    mine = call("get", "hotel-result", {**period, "establishment": home})
    assert mine["totals"]["net"]["amount"] == "-60.00"
    assert mine["bridge"]["moves"][0]["amount"] == "40.00"


def test_a_manager_sees_one_place_only(client, hotel, alpha, annex):
    manager = colleague(alpha, "directeur")
    client.force_login(with_mfa(alpha, manager))
    url = reverse("accounting-hotel-result")
    assert client.get(url, headers=headers(alpha)).status_code == 409
    home = client.get(url, {"establishment": alpha.establishment.pk}, headers=headers(alpha))
    assert home.status_code == 200
    seen = home.json()
    assert (len(seen["places"]), seen["whole"], seen["start"]) == (1, False, "2026-03-01")
    away = client.get(url, {"establishment": annex.pk}, headers=headers(alpha))
    assert away.status_code == 404
    keys = client.get(reverse("accounting-allocation-key-list"), headers=headers(alpha))
    assert keys.status_code == 403

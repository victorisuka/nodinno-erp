"""Routes des immobilisations, des budgets, de la prévision et de la consolidation (lot C-L10)."""
# ruff: noqa: F811 — les fixtures viennent des essais voisins.

import datetime
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.accounting.models import Asset, FiscalYear

from .test_assets import family, park, pk, ready  # noqa: F401
from .test_budgets import paul  # noqa: F401
from .test_consolidations import group, linked  # noqa: F401
from .test_entries import books, service, with_mfa  # noqa: F401
from .test_ledger import colleague, headers

pytestmark = pytest.mark.django_db
DAY = datetime.date


@pytest.fixture
def ask(client, alpha):
    """Appelle une route par son nom et vérifie le code de réponse."""

    def call(method, name, data=None, args=(), code=200, files=False, person=None):
        client.force_login(person or alpha.user)
        extra = {} if method == "get" or files else {"content_type": "application/json"}
        url = reverse(f"accounting-{name}", args=args)
        response = getattr(client, method)(url, data=data, headers=headers(alpha), **extra)
        assert response.status_code == code, response.content
        if response.get("Content-Type") == "application/json":
            return response.json() if response.content else None
        return response

    return call


def test_an_asset_from_card_to_exit(ask, park, alpha):
    ready(park)
    kind = ask(
        "post",
        "asset-family-list",
        {
            "label": "Cuisine",
            "method": "lineaire",
            "months": 60,
            "asset_account_id": str(pk(park, "2411")),
            "depreciation_account_id": str(pk(park, "2841")),
            "charge_account_id": str(pk(park, "6813")),
        },
        code=201,
    )
    assert ask("get", "asset-family-list")[0]["charge_account"] == "6813"
    setup = ask("get", "asset-setup")
    assert setup["places"][0]["id"] == str(alpha.establishment.pk)
    body = {
        "label": "Four",
        "family_id": kind["id"],
        "establishment_id": str(alpha.establishment.pk),
        "department_id": str(service(park).pk),
        "acquired_on": "2026-04-01",
        "in_service_on": "2026-04-01",
        "costs": [{"amount": "12000"}],
        "components": [
            {
                "cost": "12000",
                "method": "lineaire",
                "months": 60,
                "depreciation_account_id": str(pk(park, "2841")),
                "charge_account_id": str(pk(park, "6813")),
            }
        ],
    }
    made = ask("post", "asset-list", body, code=201)
    me = [made["id"]]
    assert made["net"] == "12000.00"
    assert [row["amount"] for row in made["components"][0]["schedule"]][:2] == [
        "1800.00",
        "2400.00",
    ]
    assert ask("get", "asset-list", {"search": "four"})["count"] == 1
    assert ask("get", "asset-list", {"status": "sortie"})["count"] == 0
    # La dotation d'avril, puis son annulation.
    april = str(FiscalYear.objects.get(ledger=park).periods.get(starts_on=DAY(2026, 4, 1)).pk)
    assert ask("get", "depreciation-run", {"period": april})["waiting_total"] == "200.00"
    done = ask("post", "depreciation-run", {"period_id": april}, code=201)
    assert done["waiting"] == [] and done["entries"][0]["assets"] == 1
    assert ask("get", "asset", args=me)["started"]
    ask("post", "depreciation-cancel", {}, [done["entries"][0]["id"]], 204)
    # Photo, lieu, puis sortie sans prix.
    image = io.BytesIO()
    Image.new("RGB", (20, 20), "red").save(image, "PNG")
    photo = SimpleUploadedFile("four.png", image.getvalue(), "image/png")
    assert ask("post", "asset-photo", {"file": photo}, me, files=True)["has_photo"]
    assert ask("get", "asset-photo", args=me)["Content-Type"].startswith("image/")
    version = ask("get", "asset", args=me)["version"]
    place = {k: body[k] for k in ("label", "establishment_id", "department_id")}
    moved = ask("patch", "asset", {**place, "location": "Cuisine 2", "version": version}, me)
    assert moved["location"] == "Cuisine 2"
    chief = with_mfa(alpha, colleague(alpha, "chef_comptable"))
    seen = ask("get", "asset-dispose", {"day": "2026-05-31"}, me, person=chief)
    assert seen["value"]["number"] == "812"
    out = {"kind": "rebut", "day": "2026-05-31", "reason": "Brûlé", "version": moved["version"]}
    out["value_account_id"] = seen["value"]["id"]
    gone = ask("post", "asset-dispose", out, me, person=chief)
    assert (gone["status"], gone["net"], gone["exit_draft"]) == ("sortie", "0.00", True)
    back = {"version": gone["version"]}
    assert ask("post", "asset-dispose-cancel", back, me, person=chief)["status"] == "en_service"
    assert ask("get", "asset-control")["candidates"] == []


CSV = """code;bien;famille;établissement;service;date d'acquisition;mise en service;coût;déjà amorti
A-1;Frigo;Cuisine;{place};{code};01/01/2025;01/01/2025;6000,00;1200,00
A-2;Table;{family};{place};{code};15/01/2026;;300;
"""


def test_the_former_register_is_simulated_then_written(ask, park, alpha):
    family(park)
    kept = {"place": alpha.establishment.name, "code": service(park).code}

    def send(text, confirm):
        file = SimpleUploadedFile("biens.csv", text.encode(), "text/csv")
        return ask("post", "asset-import", {"file": file, "confirm": confirm}, files=True)

    rows = send(CSV.format(family="Salle", **kept), "false")
    assert [bool(row["message"]) for row in rows] == [False, True]
    assert "Salle" in rows[1]["message"]
    good = CSV.format(family="Cuisine", **kept)
    assert not any(row["message"] for row in send(good, "false"))
    assert not Asset.objects.exists()
    send(good, "true")
    old = Asset.objects.get(code="A-1").components.get()
    assert (old.opening, old.months) == (1200, 60)


def test_a_count_with_the_phone(ask, park, alpha):
    from .test_assets import made

    made(park, alpha)
    made(park, alpha, code="F-2", family_id=Asset.objects.get().family_id)
    row = ask(
        "post", "asset-count-list", {"establishment_id": str(alpha.establishment.pk)}, code=201
    )
    assert [a["state"] for a in row["assets"]] == ["", ""]
    ask("post", "asset-count-sighting", {"code": "X", "state": "bon"}, [row["id"]], 409)
    seen = ask("post", "asset-count-sighting", {"code": "F-1", "state": "bon"}, [row["id"]])
    assert seen["seen"] == 1
    ended = ask("post", "asset-count-close", {}, [row["id"]])
    assert ended["closed_by"] and {a["code"]: a["state"] for a in ended["assets"]} == {
        "F-1": "bon",
        "F-2": "",  # Pas vu : à chercher, sans conclure.
    }
    assert ask("get", "asset-count-list")[0]["seen"] == 1


def test_a_budget_from_grid_to_followup(ask, books, alpha, paul):
    year = str(FiscalYear.objects.get(ledger=books).pk)
    place = {"year_id": year, "establishment_id": str(alpha.establishment.pk)}
    made = ask("post", "budget-list", place, code=201)
    me = [made["id"]]
    rows = [
        {"department_id": str(service(books).pk), "prefix": "60", "amounts": ["10"] * 12},
    ]
    made = ask("put", "budget", {"version": made["version"], "rows": rows}, me)
    assert made["rows"][0]["amounts"][0] == "10.00" and made["months"][0] == "2026-01-01"
    file = ask("get", "budget-file", args=me).content
    sent = {"version": made["version"], "file": SimpleUploadedFile("b.csv", file, "text/csv")}
    made = ask("post", "budget-file", sent, me, files=True)
    chief = with_mfa(alpha, paul)
    done = ask("post", "budget-approve", {"version": made["version"]}, me, person=chief)
    assert done["status"] == "approuve" and done["approved_by"]
    period = {"start": "2026-01-01", "end": "2026-02-28"}
    found = ask("get", "budget-report", {**period, "establishment": place["establishment_id"]})
    assert (found["rows"][0]["budget"], found["rows"][0]["adverse"]) == ("20.00", False)
    ask("delete", "budget", args=me, code=409)
    listed = ask("get", "budget-list")
    assert [row["status"] for row in listed["budgets"]] == ["approuve"]


def test_a_draft_budget_disappears(ask, books, alpha):
    year = str(FiscalYear.objects.get(ledger=books).pk)
    place = {"year_id": year, "establishment_id": str(alpha.establishment.pk)}
    made = ask("post", "budget-list", place, code=201)
    ask("delete", "budget", args=[made["id"]], code=204)
    assert ask("get", "budget-list")["budgets"] == []


def test_the_cash_forecast_with_a_loan(ask, books, today):
    today.day = DAY(2026, 3, 10)
    loan = {
        "kind": "emprunt",
        "label": "Banque",
        "amount": "50",
        "currency": "USD",
        "frequency": "mois",
        "first_on": "2026-03-20",
    }
    row = ask("post", "cash-schedule-list", loan, code=201)
    assert row["amount"] == "50.00"
    found = ask("get", "cash-forecast", {"weeks": 7})
    (table,) = found["tables"]
    assert len(found["weeks"]) == 7
    lent = next(r for r in table["rows"] if r["source"] == "echeances")
    assert [float(a) for a in lent["amounts"]].count(-50) == 2
    changed = {**loan, "amount": "60", "version": row["version"]}
    assert ask("put", "cash-schedule", changed, [row["id"]])["amount"] == "60.00"
    ask("delete", "cash-schedule", args=[row["id"]], code=204)
    assert ask("get", "cash-schedule-list") == []


def test_a_consolidation_needs_the_right_in_every_company(ask, group, alpha):
    linked(group)
    ids = [str(group.alpha.pk), str(group.bravo.pk)]
    listed = ask("get", "consolidation-list")
    assert {row["ledger_id"] for row in listed["companies"]} == set(ids)
    assert listed["parties"][0]["company"] == "Bravo SA"
    body = {
        "label": "Groupe",
        "starts_on": "2026-01-01",
        "ends_on": "2026-03-31",
        "currency": "USD",
        "member_ids": ids,
    }
    me = [ask("post", "consolidation-list", body, code=201)["id"]]
    shown = ask("get", "consolidation", args=me)
    assert shown["members"][1]["closing"] == "3.00000000"
    asked = next(p for p in shown["proposals"] if p["kind"] == "creances_dettes")
    choice = {name: asked[name] for name in ("kind", "creditor_id", "debtor_id")}
    ask("post", "elimination-list", {**choice, "reason": "Change"}, me, 204)
    shown = ask("get", "consolidation", args=me)
    assert shown["eliminations"][0]["amount"] == "100.00"
    ask("delete", "elimination", args=[*me, shown["eliminations"][0]["id"]], code=204)
    assert ask("get", "consolidation-file", args=me).content.startswith(b"PK")
    # Une personne limitée à la première société ne voit ni l'autre, ni ce qui les réunit.
    local = with_mfa(alpha, colleague(alpha, "chef_comptable", "anne"))
    assert ask("get", "consolidation-list", person=local)["consolidations"] == []
    ask("get", "consolidation", args=me, code=404, person=local)
    ask("post", "consolidation-list", body, code=404, person=local)
    ask("delete", "group-party", args=[listed["parties"][0]["id"]], code=204)
    ask("put", "consolidation", {**body, "label": "G2", "version": 1}, me)
    ask("delete", "consolidation", args=me, code=204)

"""Immobilisations (Comptabilité, section 12.1, RG-IMM-01 à 03, lot C-L10)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.db.models import Sum

from apps.accounting.models import (
    Asset,
    AssetSighting,
    Depreciation,
    Entry,
    EntryLine,
    Journal,
    Period,
)
from apps.accounting.services import asset_register, assets, entries

from .conftest import load
from .test_entries import book, fix, moves, service
from .test_ledger import account, close, refused, second_place

pytestmark = pytest.mark.django_db
D, DAY = Decimal, datetime.date
START, SOLD = DAY(2026, 4, 1), DAY(2026, 9, 15)
PLAN = """numéro;intitulé
2411;Matériel de cuisine
249;Matériel en cours
22;Terrains
2841;Amortissements du matériel
6813;Dotations
812;Valeurs comptables des cessions
822;Produits des cessions
485;Créances sur cessions
4711;Attente
"""


@pytest.fixture
def park(active, today):
    load(active, PLAN)
    fix("accounting.self_validation_limit", 100000)
    fix("accounting.attachment_threshold", 100000)
    today.day = DAY(2026, 12, 31)
    return active


def pk(ledger, number):
    return account(ledger, number).pk


def plan(ledger, months=60, **more):
    return {
        "method": "lineaire",
        "months": months,
        "depreciation_account_id": pk(ledger, "2841"),
        "charge_account_id": pk(ledger, "6813"),
        **more,
    }


def family(ledger, label="Cuisine", **more):
    data = {"label": label, "asset_account_id": pk(ledger, "2411"), **plan(ledger), **more}
    return assets.save_family(ledger.pk, data)


def details(ledger, tenant, cost=12000, service_on=START, **more):
    cost = D(cost)
    found = {
        "family_id": more.pop("family_id", None) or family(ledger).pk,
        "label": "Four",
        "establishment_id": tenant.establishment.pk,
        "department_id": service(ledger).pk,
        "acquired_on": service_on or DAY(2026, 1, 15),
        "in_service_on": service_on,
        "costs": [{"amount": cost}],
        "components": [{"cost": cost, **plan(ledger)}],
    }
    return {**found, **more}


def made(ledger, tenant, code="F-1", **more):
    return assets.create(ledger.pk, {"code": code, **details(ledger, tenant, **more)})


def month(ledger, number, year=2026):
    return Period.objects.get(
        year__ledger=ledger, kind=Period.Kind.MONTH, starts_on=DAY(year, number, 1)
    )


def run(ledger, number):
    return assets.run(ledger.pk, month(ledger, number).pk)


def ready(ledger):
    """Tous les mois ouverts, comme en fin d'année."""
    Period.objects.filter(year__ledger=ledger, kind="mois").update(status="ouverte")
    return ledger


def figures(entry):
    rows = entry.lines.select_related("account").order_by("position")
    return [(row.account.number, row.debit, row.credit) for row in rows]


def total(asset):
    rows = Depreciation.objects.filter(component__asset=asset, active=True)
    return rows.aggregate(total=Sum("amount"))["total"] or 0


def test_the_agreed_example(park, alpha):
    """12 000 sur cinq ans, en service le 1er avril : 1 800 la première année."""
    ready(park)
    asset = made(park, alpha)
    entry = run(park, 4)
    assert figures(entry) == [("6813", 200, 0), ("2841", 0, 200)]
    assert (entry.status, entry.journal.code, entry.entry_date) == (
        "brouillard",
        "IM",
        DAY(2026, 4, 30),
    )
    refused("RIEN_A_CONSTATER", run, park, 4)
    for number in range(5, 13):
        run(park, number)
    assert total(asset) == 1800
    rows = assets.schedule(asset.components.get(), "USD")
    assert [(r["year"], r["amount"]) for r in rows] == [
        (2026, 1800),
        (2027, 2400),
        (2028, 2400),
        (2029, 2400),
        (2030, 2400),
        (2031, 600),
    ]
    assert rows[-1]["net"] == 0


def test_a_forgotten_month_is_caught_up(park, alpha):
    ready(park)
    asset = made(park, alpha)
    assert run(park, 6).total == 600
    late = made(park, alpha, "F-2", family_id=asset.family_id)
    assert run(park, 5).total == 400 and total(late) == 400  # Seul le bien sans dotation.
    assert run(park, 7).total == 600


def test_rounding_never_exceeds_the_base(park, alpha):
    """1 000 sur sept mois, 100 de valeur résiduelle : exactement 900 à la fin (RG-IMM-01)."""
    ready(park)
    data = [{"cost": D(1000), **plan(park, 7, residual=D(100))}]
    asset = made(park, alpha, cost=1000, service_on=DAY(2026, 3, 1), components=data)
    amounts = [run(park, number).total for number in range(3, 10)]
    assert sum(amounts) == 900 and max(amounts) - min(amounts) <= D("0.01")
    refused("RIEN_A_CONSTATER", run, park, 10)
    row = Depreciation.objects.filter(component__asset=asset).first()
    with pytest.raises(DatabaseError, match="base amortissable"), transaction.atomic():
        Depreciation(
            component=row.component, period=month(park, 11), amount=1, entry=row.entry
        ).save()
    with pytest.raises(DatabaseError, match="ne se modifie pas"), transaction.atomic():
        Depreciation.objects.filter(pk=row.pk).update(amount=1)


def test_components_have_their_own_plans(park, alpha):
    ready(park)
    rows = [
        {"label": "Cuve", "cost": D(9000), **plan(park, 90)},
        {"label": "Moteur", "cost": D(3000), **plan(park, 30)},
    ]
    asset = made(park, alpha, components=rows)
    assert run(park, 4).total == 200 and asset.components.count() == 2
    rows[0]["cost"] = D(8000)
    refused("COMPOSANT_INVALIDE", made, park, alpha, "F-2", family_id=asset.family_id,
            components=rows)  # fmt: skip


def test_a_land_never_depreciates(park, alpha):
    ready(park)
    land = family(park, "Terrain", asset_account_id=pk(park, "22"), method="non_amortissable")
    assert land.months is None
    rows = [{"cost": D(5000), "method": "non_amortissable"}]
    made(park, alpha, cost=5000, family_id=land.pk, components=rows)
    refused("RIEN_A_CONSTATER", run, park, 4)


@pytest.mark.parametrize(
    ("code", "change"),
    [
        ("COMPTE_INVALIDE", {"account_id": "6813"}),
        ("DATE_INVALIDE", {"in_service_on": DAY(2026, 1, 1)}),
        ("DATE_INVALIDE", {"in_service_on": DAY(2027, 1, 1)}),
        ("MONTANT_INVALIDE", {"costs": [{"amount": D("12000.001")}]}),
        ("COUT_INVALIDE", {"costs": []}),
        ("NOM_OBLIGATOIRE", {"label": " "}),
        ("DUREE_INVALIDE", {"months": 0}),
        ("COMPOSANT_INVALIDE", {"residual": D(12001)}),
        ("PLAN_INCOHERENT", {"opening": D(10)}),
    ],
)
def test_a_wrong_card_is_refused(park, alpha, code, change):
    data = details(park, alpha)
    if "account_id" in change:
        change = {"account_id": pk(park, change["account_id"])}
    if set(change) & {"months", "residual", "opening"}:
        data["components"][0].update(change)
    else:
        data.update(change)
    refused(code, assets.create, park.pk, data)
    assert not Asset.objects.exists()


def test_a_code_is_unique_and_can_be_numbered(park, alpha):
    first = made(park, alpha, code="")
    assert first.code.startswith("IMM-")
    refused("CODE_EXISTANT", made, park, alpha, first.code.lower(), family_id=first.family_id)


def test_costs_come_from_booked_entries(park, alpha):
    """Une dépense d'investissement attend sa fiche, puis ne se compte qu'une fois."""
    ready(park)
    entry = book(park, alpha, moves(park, alpha, "2411", "4711", 1000), day=DAY(2026, 2, 1))
    bought = entry.lines.get(debit__gt=0)
    sites = {alpha.establishment.pk}
    assert [(line.pk, left) for line, left in asset_register.candidates(park, sites)] == [
        (bought.pk, 1000)
    ]
    assert [row["gap"] for row in asset_register.gaps(park, DAY(2026, 12, 31))] == [1000]
    costs = [
        {"line_id": bought.pk, "amount": D(700)},
        {"line_id": bought.pk, "amount": D(200), "kind": "frais", "label": "Transport"},
    ]
    rows = [{"cost": D(900), **plan(park)}]
    asset = made(park, alpha, cost=900, costs=costs, components=rows)
    assert asset.cost == 900
    assert [left for _, left in asset_register.candidates(park, sites)] == [100]
    more = [{"line_id": bought.pk, "amount": D(101)}]
    refused("COUT_INVALIDE", made, park, alpha, "F-2", family_id=asset.family_id, costs=more)
    ask = {"reason": "Erreur", "entry_date": DAY(2026, 2, 2), "expected_version": entry.version}
    refused("BIEN_LIE", entries.correct, park.pk, entry.pk, **ask)


def test_an_asset_in_progress_enters_service(park, alpha):
    ready(park)
    asset = made(park, alpha, service_on=None, account_id=pk(park, "249"))
    refused("RIEN_A_CONSTATER", run, park, 4)
    asset = assets.put_in_service(
        park.pk, asset.pk, day=DAY(2026, 4, 20), expected_version=asset.version
    )
    assert figures(asset.service_entry) == [("2411", 12000, 0), ("249", 0, 12000)]
    assert run(park, 4).total == 200  # Le mois de la mise en service compte en entier.
    refused("BIEN_EN_SERVICE", assets.put_in_service, park.pk, asset.pk, day=DAY(2026, 4, 20),
            expected_version=asset.version)  # fmt: skip


def test_an_old_asset_keeps_what_was_already_depreciated(park, alpha):
    """Repris de l'ancien système : quarante mois restent, à partir du cumul repris."""
    ready(park)
    rows = [{"cost": D(12000), **plan(park)}]
    old = {"service_on": DAY(2024, 5, 10), "components": rows}
    refused("CUMUL_ABSENT", made, park, alpha, **old)
    rows[0]["opening"] = D(4000)
    asset = made(park, alpha, family_id=asset_family(park), **old)
    part = asset.components.get()
    assert (part.plan_from, part.plan_months, part.carried) == (DAY(2026, 1, 1), 40, 4000)
    assert run(park, 1).total == 200
    assert [r["amount"] for r in assets.schedule(part, "USD")] == [2400, 2400, 2400, 800]


def asset_family(ledger):
    from apps.accounting.models import AssetFamily

    return AssetFamily.objects.get(ledger=ledger, label="Cuisine").pk


def test_a_new_duration_only_changes_the_future(park, alpha):
    """RG-IMM-02 : 600 déjà passés sur trois mois, le reste s'étale sur la nouvelle durée."""
    ready(park)
    asset = made(park, alpha)
    first = run(park, 6)
    part = asset.components.get()
    ask = {"months": 41, "residual": D(0), "reason": "Usure", "expected_version": asset.version}
    refused("MOTIF_OBLIGATOIRE", assets.replan, park.pk, asset.pk, part.pk, **{**ask, "reason": ""})
    refused("DUREE_INVALIDE", assets.replan, park.pk, asset.pk, part.pk, **{**ask, "months": 3})
    assets.replan(park.pk, asset.pk, part.pk, **ask)
    part.refresh_from_db()
    assert (part.plan_from, part.plan_months, part.carried) == (DAY(2026, 7, 1), 38, 600)
    assert first.total == 600 and run(park, 7).total == D(300)
    refused("MOIS_SUIVANT_DOTE", assets.cancel_run, park.pk, first.pk)


def test_a_draft_run_is_cancelled_and_a_booked_one_corrected(park, alpha):
    ready(park)
    asset = made(park, alpha)
    entry = run(park, 4)
    assets.cancel_run(park.pk, entry.pk)
    assert not Entry.objects.exists() and total(asset) == 0
    Journal.objects.filter(code="IM").update(auto_validate=True)
    entry = run(park, 4)
    refused("ECRITURE_IMMUABLE", assets.cancel_run, park.pk, entry.pk)
    ask = {"reason": "Erreur", "entry_date": DAY(2026, 4, 30), "expected_version": entry.version}
    refused("ECRITURE_CALCULEE", entries.correct, park.pk, entry.pk, exact={"label": "X"}, **ask)
    entries.correct(park.pk, entry.pk, **ask)
    assert total(asset) == 0 and run(park, 4).total == 200


def leave(ledger, asset, day=SOLD, kind="cession", price=5000, **more):
    asset.refresh_from_db()
    ask = {
        "reason": "Remplacé",
        "value_account_id": pk(ledger, "812"),
        "income_account_id": pk(ledger, "822"),
        "receivable_account_id": pk(ledger, "485"),
        "expected_version": asset.version,
    }
    return assets.dispose(
        ledger.pk, asset.pk, kind=kind, day=day, price=D(price), **{**ask, **more}
    )


def test_a_sale_takes_out_cost_and_depreciation(park, alpha):
    """Vendu le 15 septembre : cinq mois amortis, septembre inachevé ne compte pas."""
    ready(park)
    asset = made(park, alpha)
    run(park, 6)
    assert assets.preview_exit(park, asset, DAY(2026, 9, 15))["net"] == 11000
    asset = leave(park, asset)
    assert total(asset) == 1000 and asset.status == "sortie"
    assert figures(asset.exit_entry) == [
        ("2841", 1000, 0),
        ("2411", 0, 1000),
        ("812", 11000, 0),
        ("2411", 0, 11000),
        ("485", 5000, 0),
        ("822", 0, 5000),
    ]
    refused("BIEN_SORTI", leave, park, asset)
    refused("RIEN_A_CONSTATER", run, park, 10)
    # Tout est encore en brouillard, et l'achat n'a pas d'écriture dans cet essai.
    assert asset_register.gaps(park, DAY(2026, 12, 31)) == [
        {"number": "2411", "books": 0, "cards": 12000, "gap": -12000}
    ]
    asset = assets.cancel_exit(park.pk, asset.pk, expected_version=asset.version)
    assert asset.status == "en_service" and total(asset) == 1000
    assert run(park, 9).total == 200


def test_the_last_day_of_a_month_counts_and_scrap_has_no_price(park, alpha):
    ready(park)
    asset = made(park, alpha)
    refused("MONTANT_INVALIDE", leave, park, asset, kind="rebut", price=1)
    asset = leave(park, asset, DAY(2026, 9, 30), "rebut", 0)
    assert total(asset) == 1200 and len(figures(asset.exit_entry)) == 4


def test_a_corrected_exit_brings_the_asset_back(park, alpha):
    ready(park)
    Journal.objects.filter(code="IM").update(auto_validate=True)
    asset = leave(park, made(park, alpha))
    refused("ECRITURE_IMMUABLE", assets.cancel_exit, park.pk, asset.pk,
            expected_version=asset.version)  # fmt: skip
    ask = {"reason": "Pas vendu", "entry_date": DAY(2026, 9, 20)}
    entry = asset.exit_entry
    entries.correct(park.pk, entry.pk, expected_version=entry.version, **ask)
    asset.refresh_from_db()
    assert (asset.status, asset.exit_on, asset.exit_entry_id) == ("en_service", None, None)


def test_a_depreciated_asset_keeps_its_value(park, alpha):
    ready(park)
    asset = made(park, alpha)
    data = details(park, alpha, cost=6000, family_id=asset.family_id)
    asset = assets.update(park.pk, asset.pk, data, expected_version=asset.version)
    assert asset.cost == 6000 and asset.components.get().cost == 6000
    run(park, 4)
    refused("BIEN_AMORTI", assets.update, park.pk, asset.pk, data, expected_version=asset.version)
    refused("BIEN_AMORTI", assets.remove, park.pk, asset.pk)
    moved = {**data, "label": "Four à pain", "location": "Sous-sol"}
    asset = assets.describe(park.pk, asset.pk, moved, expected_version=asset.version)
    assert (asset.label, asset.location) == ("Four à pain", "Sous-sol")
    other = second_place(alpha)
    refused("ETABLISSEMENT_FIXE", assets.describe, park.pk, asset.pk,
            {**moved, "establishment_id": other.pk}, expected_version=asset.version)  # fmt: skip


def test_a_closed_month_takes_no_run(park, alpha):
    ready(park)
    made(park, alpha)
    for number in range(1, 5):
        close(park, number)
    refused("PERIODE_FERMEE", run, park, 4)
    assert not EntryLine.objects.exists()


def test_cards_and_accounts_agree(park, alpha):
    """RG-IMM-03 : aucun écart quand l'achat et les dotations sont comptés."""
    ready(park)
    Journal.objects.filter(code="IM").update(auto_validate=True)
    entry = book(park, alpha, moves(park, alpha, "2411", "4711", 12000), day=DAY(2026, 4, 1))
    costs = [{"line_id": entry.lines.get(debit__gt=0).pk, "amount": D(12000)}]
    asset = made(park, alpha, costs=costs)
    end = DAY(2026, 12, 31)
    assert asset_register.undepreciated(park, end) == ["F-1"]
    run(park, 12)
    assert asset_register.gaps(park, end) == [] and not asset_register.undepreciated(park, end)
    rows = list(
        asset_register.rows(park, DAY(2026, 1, 1), end, {alpha.establishment.pk}, D("0.01"))
    )
    assert len(rows) == 1 and rows[0][12:18] == (
        D("12000.00"),
        D("0.00"),
        D("0.00"),
        D("1800.00"),
        D("1800.00"),
        D("10200.00"),
    )
    leave(park, asset, end, "rebut", 0)
    assert asset_register.gaps(park, end) == []


def test_a_physical_count(park, alpha):
    asset = made(park, alpha)
    made(park, alpha, "F-2", family_id=asset.family_id)
    place = alpha.establishment.pk
    count = asset_register.start_count(park.pk, place)
    refused("INVENTAIRE_EN_COURS", asset_register.start_count, park.pk, place)
    refused("BIEN_INCONNU", asset_register.sight, park.pk, count.pk, code="Z", state="bon")
    asset_register.sight(park.pk, count.pk, code=" f-1 ", state="abime", location="Cave")
    asset_register.sight(park.pk, count.pk, code="F-1", state="bon", location="Cuisine")
    asset.refresh_from_db()
    assert AssetSighting.objects.count() == 1 and asset.location == "Cuisine"
    assert asset_register.expected(count).count() == 2
    asset_register.close_count(park.pk, count.pk)
    refused("INVENTAIRE_TERMINE", asset_register.sight, park.pk, count.pk, code="F-2", state="bon")
    asset_register.start_count(park.pk, place)

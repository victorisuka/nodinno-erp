"""Budgets, prévision de trésorerie et taux moyen (Comptabilité, 9.4 et 11.5, lot C-L10)."""
# ruff: noqa: F811 — les fixtures viennent des essais voisins.

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.accounting.models import Budget, BudgetAlert, BudgetLine, FiscalYear
from apps.accounting.services import budgets, entries, forecasts, hotel_results, periods
from apps.core.models import Notification
from apps.pms.models import Reservation
from apps.pms.services import reservations
from apps.socle.models import ExchangeRate
from apps.socle.services import money

from .conftest import load
from .test_analytics import hotel, moved  # noqa: F401
from .test_entries import book, books, fix, line, party, service  # noqa: F401
from .test_ledger import account, as_colleague, colleague, refused, second_place

pytestmark = pytest.mark.django_db
D, DAY = Decimal, datetime.date
START, END = DAY(2026, 3, 1), DAY(2026, 3, 31)


@pytest.fixture
def paul(alpha):
    return colleague(alpha, "chef_comptable")


def flat(amount, **more):
    return {"amounts": [D(amount)] * 12, **more}


def draft(ledger, tenant, rows=(), **more):
    year = FiscalYear.objects.get(ledger=ledger)
    made = budgets.create(
        ledger.pk, year_id=year.pk, establishment_id=tenant.establishment.pk, **more
    )
    if rows:
        made = budgets.save_lines(ledger.pk, made.pk, list(rows), expected_version=made.version)
    return made


def agreed(ledger, tenant, member, rows=(), **more):
    made = draft(ledger, tenant, rows, **more)
    with as_colleague(tenant, member):
        return budgets.approve(ledger.pk, made.pk, expected_version=made.version)


def lines_of(ledger):
    """Personnel 500, boissons vendues 1 000 et dotations 100, chaque mois."""
    adm, bar = service(ledger).pk, service(ledger, "RES").pk
    return [
        flat(500, department_id=adm, prefix="66"),
        flat(1000, department_id=bar, prefix="701"),
        flat(100, department_id=adm, prefix="68"),
    ]


def test_a_budget_is_approved_by_someone_else_then_frozen(hotel, alpha, paul):
    made = draft(hotel, alpha, lines_of(hotel))
    assert (made.number, BudgetLine.objects.filter(budget=made).count()) == (1, 36)
    # Une dotation se suit pour l'établissement, sans service.
    assert not BudgetLine.objects.exclude(department=None).filter(prefix="68").exists()
    ask = {"expected_version": made.version}
    refused("AUTO_APPROBATION", budgets.approve, hotel.pk, made.pk, **ask)
    refused("VERSION_EN_COURS", draft, hotel, alpha)
    with as_colleague(alpha, paul):
        made = budgets.approve(hotel.pk, made.pk, **ask)
    refused("BUDGET_FIGE", budgets.save_lines, hotel.pk, made.pk, [], expected_version=made.version)
    for change in (
        lambda: BudgetLine.objects.filter(budget=made).update(amount=1),
        lambda: Budget.objects.filter(pk=made.pk).update(note="X"),
        lambda: BudgetLine.objects.filter(budget=made).delete(),
    ):
        with pytest.raises(DatabaseError, match="approuvé"), transaction.atomic():
            change()
    second = agreed(hotel, alpha, paul, source="approuve")
    made.refresh_from_db()
    assert (second.number, second.lines.count(), made.status) == (2, 36, "remplace")


@pytest.mark.parametrize(
    "change",
    [
        {"prefix": "4"},
        {"prefix": "6"},
        {"prefix": "601A"},
        {"department_id": None},
        {"amounts": [D(1)] * 11},
        {"amounts": [D("0.001")] * 12},
        {"prefix": "661"},
    ],
)
def test_a_wrong_line_is_refused(hotel, alpha, change):
    adm = service(hotel).pk
    rows = [flat(1, department_id=adm, prefix="66"), flat(1, department_id=adm, prefix="60")]
    rows[1].update(change)
    refused("BUDGET_INVALIDE", draft, hotel, alpha, rows)


def test_the_grid_goes_to_a_spreadsheet_and_back(hotel, alpha):
    made = draft(hotel, alpha, lines_of(hotel))
    content = budgets.template(made)
    before = budgets.grid(made)
    text = content.decode("utf-8-sig").replace("500,00", "650,00")
    made = budgets.import_lines(hotel.pk, made.pk, text.encode(), expected_version=made.version)
    after = budgets.grid(made)
    assert [row["prefix"] for row in after] == [row["prefix"] for row in before]
    assert sum(sum(row["amounts"]) for row in after) == 12 * (650 + 1000 + 100)
    for bad in (
        "service;compte\nADM;66\n",
        text.replace("RES", "ZZZ"),
        text.replace("650,00", "x"),
    ):
        refused("IMPORT_INVALIDE", budgets.import_lines, hotel.pk, made.pk, bad.encode(),
                expected_version=made.version)  # fmt: skip


def test_a_budget_starts_from_last_year(hotel, alpha, today):
    refused("ANNEE_PASSEE_ABSENTE", draft, hotel, alpha, source="annee_passee")
    moved(hotel, alpha, "66", 400, day=DAY(2026, 3, 5))
    moved(hotel, alpha, "701", 1000, "RES", day=DAY(2026, 2, 5))
    moved(hotel, alpha, "68", 30, day=DAY(2026, 2, 5))
    today.day = DAY(2027, 1, 5)
    year = FiscalYear.objects.filter(ledger=hotel).order_by("-starts_on").first()
    if year.starts_on.year == 2026:
        year = periods.add_next_year(hotel.pk)
    made = budgets.create(
        hotel.pk,
        year_id=year.pk,
        establishment_id=alpha.establishment.pk,
        source="annee_passee",
        percent=D("5"),
    )
    found = {row["prefix"]: row["amounts"] for row in budgets.grid(made)}
    assert found["66"][2] == 420 and sum(found["66"]) == 420
    assert found["701"][1] == 1050 and found["68"][1] == D("31.5")


def test_the_follow_up_compares_and_shows_what_was_not_planned(hotel, alpha, paul):
    agreed(hotel, alpha, paul, lines_of(hotel))
    moved(hotel, alpha, "66", 600)
    moved(hotel, alpha, "701", 900, "RES")
    moved(hotel, alpha, "601", 70, "RES")
    ask = {"establishment_id": alpha.establishment.pk, "start": START, "end": END}
    found = budgets.followup(hotel, **ask)
    rows = {row["prefix"]: row for row in found["rows"]}
    staff, sales, other = rows["66"], rows["701"], rows["601"]
    assert (staff["gap"], staff["percent"], staff["adverse"]) == (100, D("20.0"), True)
    assert (sales["gap"], sales["percent"], sales["adverse"]) == (-100, D("-10.0"), True)
    assert (other["planned"], other["budget"], other["percent"]) == (False, 0, None)
    assert staff["previous"] is None and not found["has_previous"]
    result = next(row for row in found["totals"] if row["code"] == "resultat")
    assert (result["actual"], result["budget"]) == (230, 400)
    refused("DATE_INVALIDE", budgets.followup, hotel, **{**ask, "end": DAY(2026, 3, 30)})
    other_place = second_place(alpha).pk
    refused("BUDGET_ABSENT", budgets.followup, hotel, **{**ask, "establishment_id": other_place})


def test_the_hotel_result_shows_the_budget(hotel, alpha, paul):
    sites = {alpha.establishment.pk}
    assert (
        hotel_results.show(hotel, start=START, end=END, sites=sites)["totals"]["net"]["budget"]
        is None
    )
    agreed(hotel, alpha, paul, lines_of(hotel))
    moved(hotel, alpha, "66", 600)
    found = hotel_results.show(hotel, start=START, end=END, sites=sites)
    assert found["totals"]["net"] == {"amount": -600, "previous": None, "budget": 400}
    assert found["totals"]["below"]["budget"] == -100
    adm = next(row for row in found["services"] if row["code"] == "ADM")
    assert (adm["result"], adm["budget"]) == (-600, -500)
    assert adm["lines"][0]["budget"] == -500
    cut = hotel_results.show(hotel, start=START, end=DAY(2026, 3, 10), sites=sites)
    assert cut["totals"]["net"]["budget"] is None  # Un mois coupé ne se compare pas.
    both = hotel_results.show(hotel, start=START, end=END, sites={*sites, second_place(alpha).pk})
    assert both["totals"]["net"]["budget"] is None


def test_an_overrun_is_told_once(hotel, alpha, paul):
    agreed(hotel, alpha, paul, lines_of(hotel))
    moved(hotel, alpha, "66", 550)
    assert budgets.watch() == 0  # Dix pour cent pile.
    moved(hotel, alpha, "66", 1)
    assert budgets.watch() == 1 and budgets.watch() == 0
    alert = BudgetAlert.objects.get()
    assert (alert.actual, alert.line.month) == (551, START)
    told = Notification.objects.filter(kind="accounting.budget_overrun", membership=paul)
    assert told.get().params["accounts"] == "66"
    fix("accounting.budget_alert", 0)
    moved(hotel, alpha, "68", 1000)
    assert budgets.watch() == 0


# Taux moyen.


def test_the_average_rate_weighs_each_day(alpha, euro):
    refused("TAUX_CHANGE_ABSENT", money.average, "EUR", "USD", START, END)
    zone = timezone.get_current_timezone()

    def add(day, rate, source="EUR", target="USD"):
        at = datetime.datetime.combine(day, datetime.time(9), zone)
        ExchangeRate.objects.create(source=source, target=target, rate=D(rate), valid_at=at)

    add(START, 1)
    add(DAY(2026, 3, 11), "2")
    assert money.average("EUR", "USD", START, DAY(2026, 3, 20)) == D("1.5")
    add(DAY(2026, 3, 16), "0.25", "USD", "EUR")
    assert money.average("EUR", "USD", START, DAY(2026, 3, 20)) == 2
    assert money.average("USD", "USD", START, END) == 1


# Prévision.


@pytest.fixture
def cash(books, alpha):
    load(books, "numéro;intitulé\n101;Capital\n513;Chèques à encaisser\n")
    fix("accounting.self_validation_limit", 100000)
    fix("accounting.attachment_threshold", 100000)
    book(books, alpha, [line(books, alpha, "521", 5000), line(books, alpha, "101", 0, 5000)])
    return books


def table_of(found, currency="USD"):
    return next(row for row in found["tables"] if row["currency"] == currency)


def amounts(found, source, currency="USD"):
    rows = table_of(found, currency)["rows"]
    return next((row["amounts"] for row in rows if row["source"] == source), None)


def sale(ledger, tenant, amount, day, due):
    client = party(ledger, "411", "C1")
    rows = [
        line(ledger, tenant, "411", amount, third_party_id=client.pk, due_on=due),
        line(ledger, tenant, "706", 0, amount),
    ]
    return book(ledger, tenant, rows, day=day)


def test_the_forecast_adds_up(cash, alpha):
    """Aujourd'hui, mardi 10 mars 2026 : la première semaine finit le dimanche 15."""
    found = forecasts.show(cash)
    assert len(found["weeks"]) == 13 and found["weeks"][0] == {
        "start": DAY(2026, 3, 10),
        "end": DAY(2026, 3, 15),
    }
    assert table_of(found)["closing"] == [5000] * 13
    sale(cash, alpha, 300, DAY(2026, 3, 1), DAY(2026, 3, 18))
    sale(cash, alpha, 70, DAY(2026, 2, 1), DAY(2026, 2, 20))
    book(cash, alpha, [line(cash, alpha, "513", 40), line(cash, alpha, "101", 0, 40)])
    found = forecasts.show(cash, weeks=4)
    assert amounts(found, "clients") == [0, 300, 0, 0]
    assert amounts(found, "en_chemin") == [40, 0, 0, 0]
    assert table_of(found)["late"] == 70
    assert table_of(found)["closing"] == [5040, 5340, 5340, 5340]
    refused("DUREE_INVALIDE", forecasts.show, cash, weeks=2)


def test_repeated_deadlines_and_the_floor(cash, alpha):
    data = {
        "kind": "paie",
        "label": "Salaires",
        "amount": D(2000),
        "currency": "USD",
        "frequency": "mois",
        "first_on": DAY(2026, 1, 31),
    }
    row = forecasts.save_schedule(cash.pk, data)
    assert forecasts.occurrences(row, DAY(2026, 1, 1), DAY(2026, 5, 1)) == [
        DAY(2026, 1, 31),
        DAY(2026, 2, 28),
        DAY(2026, 3, 31),
        DAY(2026, 4, 30),
    ]
    fix("accounting.cash_floor", 1500)
    table = table_of(forecasts.show(cash, weeks=8))
    assert table["closing"] == [5000, 5000, 5000, 3000, 3000, 3000, 3000, 1000]
    assert (table["low"], table["floor"]) == ([7], 1500)
    refused("MONTANT_INVALIDE", forecasts.save_schedule, cash.pk, {**data, "amount": D(0)})
    refused("DATE_INVALIDE", forecasts.save_schedule, cash.pk, {**data, "last_on": DAY(2025, 1, 1)})
    row = forecasts.save_schedule(
        cash.pk, {**data, "frequency": "semaine", "last_on": DAY(2026, 2, 7)},
        schedule_id=row.pk, expected_version=row.version,
    )  # fmt: skip
    assert len(forecasts.occurrences(row, DAY(2026, 1, 1), DAY(2026, 5, 1))) == 2
    forecasts.remove_schedule(cash.pk, row.pk)
    assert amounts(forecasts.show(cash), "echeances") is None


def test_customers_pay_as_late_as_usual(cash, alpha):
    from apps.accounting.services import matchings

    old = sale(cash, alpha, 100, DAY(2026, 1, 5), DAY(2026, 1, 10))
    client = party(cash, "411", "C1")
    paid = book(
        cash,
        alpha,
        [line(cash, alpha, "521", 100), line(cash, alpha, "411", 0, 100, third_party_id=client.pk)],
        day=DAY(2026, 1, 20),
    )
    ids = [e.lines.get(account__number="411").pk for e in (old, paid)]
    made = matchings.match(cash.pk, ids)
    late = (made.settled_on - DAY(2026, 1, 10)).days
    assert forecasts.delays(cash, DAY(2026, 3, 10))[1] == late
    sale(cash, alpha, 300, DAY(2026, 3, 1), DAY(2026, 3, 11))
    due = DAY(2026, 3, 11) + datetime.timedelta(days=late)
    found = forecasts.show(cash)
    assert [row["day"] for row in found["details"] if row["source"] == "clients"] == [due]


def test_reservations_stay_apart(cash, alpha, monkeypatch):
    monkeypatch.setattr(forecasts, "_open", lambda place, module: module == "pms")
    monkeypatch.setattr(
        reservations, "expected_income", lambda *_: [(DAY(2026, 3, 17), "USD", D(250))]
    )
    table = table_of(forecasts.show(cash, weeks=4))
    assert table["possible"] == [0, 250, 0, 0] and table["closing"] == [5000] * 4
    assert not Reservation.objects.exists()


def test_an_account_in_another_currency_has_its_table(cash, alpha, euro):
    load(cash, "numéro;intitulé;devise\n522;Banque euro;EUR\n")
    foreign = {"currency": "EUR", "rate": D(2), "rate_date": DAY(2026, 3, 5)}
    rows = [
        line(cash, alpha, "522", 200, original_amount=D(100), **foreign),
        line(cash, alpha, "101", 0, 200),
    ]
    entries.validate(
        cash.pk,
        entries.create(
            cash.pk,
            {
                "journal_id": cash.journals.get(code="OD").pk,
                "entry_date": DAY(2026, 3, 5),
                "document_date": DAY(2026, 3, 5),
                "document_number": "",
                "label": "Dépôt",
                "lines": rows,
            },
        ).pk,
        expected_version=1,
    )
    assert table_of(forecasts.show(cash), "EUR")["opening"] == 100
    assert account(cash, "522").currency == "EUR"

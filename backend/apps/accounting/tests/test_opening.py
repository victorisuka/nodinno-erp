"""Reprise des soldes de l'ancien système (Comptabilité, lot C-L4)."""

import datetime
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounting.models import Account, Entry, EntryLine, ThirdParty
from apps.accounting.services import entries, ledgers, matchings, opening, periods, reports
from apps.core.services import parameters

from .conftest import PLAN, load
from .test_entries import colleague, with_mfa
from .test_ledger import headers, refused

pytestmark = pytest.mark.django_db
D = Decimal
GENERAL = """compte;intitulé;débit;crédit
521;Banque;1 000,50;
411;Clients;300;
401;Fournisseurs;;200,50
101;Capital;;1100
"""
DETAIL = """compte;code tiers;tiers;n° de pièce;date;échéance;débit;crédit
411;c1;Client un;F-1;01/12/2025;31/12/2025;250;
411;C1;Client un;F-2;20/12/2025;;100;
411;C2;Client deux;AV-1;;;;50
401;S1;Fournisseur;BL-9;15/11/2025;15/12/2025;;200,5
"""


@pytest.fixture
def ready(ledger):
    load(ledger, PLAN + "101;Capital;;\n")
    return ledgers.activate(ledger.pk, expected_version=1)


def run(ledger, tenant, general=GENERAL, detail=DETAIL, **options):
    return opening.run(
        ledger.pk,
        general.encode(),
        detail and detail.encode(),
        establishment_id=tenant.establishment.pk,
        **options,
    )


def test_the_totals_of_the_old_system_are_found_again(alpha, ready):
    report = run(ready, alpha)
    assert report["ready"] and report["issues"] == []
    assert (report["accounts"], report["parties"]) == (4, 3)
    assert report["debit"] == report["credit"] == D("1300.50")
    assert [(c["number"], c["gap"]) for c in report["controls"]] == [("401", 0), ("411", 0)]
    assert not Entry.objects.exists() and not ThirdParty.objects.exists()
    made = run(ready, alpha, confirm=True)
    entry = Entry.objects.get(pk=made["entry_id"])
    assert (entry.journal.code, entry.origin, entry.status) == ("AN", "ouverture", "brouillard")
    assert entry.entry_date == datetime.date(2026, 1, 1)
    # Un nouvel import remplace le brouillard ; les tiers ne se doublent pas.
    made = run(ready, alpha, confirm=True)
    entry = Entry.objects.get()
    assert ThirdParty.objects.count() == 3
    # Personne ne valide seul ce qu'il a importé (RG-ECR-07).
    check = (entries.validate, ready.pk, entry.pk)
    refused("AUTO_APPROBATION", *check, expected_version=entry.version)
    parameters.set_platform("accounting.self_validation_limit", 100_000)
    entry = entries.validate(ready.pk, entry.pk, expected_version=entry.version)
    # Une ouverture n'est pas un mouvement du premier mois.
    found = reports.balance(
        ready,
        start=datetime.date(2026, 1, 1),
        end=datetime.date(2026, 3, 31),
        sites={alpha.establishment.pk},
    )
    bank = next(row for row in found["rows"] if row["number"] == "521")
    assert (bank["opening_debit"], bank["debit"]) == (D("1000.50"), 0)
    totals, rows = reports.ledger_lines(
        ready,
        Account.objects.get(number="521"),
        start=datetime.date(2026, 1, 1),
        end=datetime.date(2026, 3, 31),
        sites={alpha.establishment.pk},
    )
    assert totals["opening"] == D("1000.50") and not rows
    refused("OUVERTURE_VALIDEE", run, ready, alpha)
    # Les échéances reprises alimentent la balance âgée.
    aged = matchings.aging(
        ready, "clients", on=datetime.date(2026, 1, 20), sites={alpha.establishment.pk}
    )
    assert [(r["code"], r["days_30"], r["days_60"], r["unallocated"]) for r in aged["rows"]] == [
        ("C2", 0, 0, -50),
        ("C1", 250, 100, 0),
    ]


@pytest.mark.parametrize(
    ("general", "detail", "expected"),
    [
        (GENERAL + "999;Rien;5;5\n", DETAIL, None),  # Soldée : ignorée.
        (GENERAL + "528;Absente;5;\n", DETAIL, "pas dans le plan"),
        (GENERAL.replace("300", "trois"), DETAIL, "illisible"),
        (GENERAL.replace("300", "300,001"), DETAIL, "décimales"),
        (GENERAL + "706;Ventes;;10\n", DETAIL, "repartent de zéro"),
        (GENERAL, DETAIL.replace("01/12/2025", "02/01/2026"), "avant le premier jour"),
        (GENERAL, DETAIL.replace("411;C2", "521;C2"), "par tiers"),
        (GENERAL, DETAIL.replace("411;C2", "411;"), "code du tiers"),
        (GENERAL, DETAIL.replace("31/12/2025", "bientôt"), "date illisible"),
    ],
)
def test_each_bad_line_is_named(alpha, ready, general, detail, expected):
    report = run(ready, alpha, general, detail)
    if expected is None:
        assert report["ready"]
        return
    assert not report["ready"]
    assert any(expected in issue["message"] for issue in report["issues"])
    refused("BALANCE_INCOHERENTE", run, ready, alpha, general, detail, confirm=True)


def test_details_must_match_the_control_accounts(alpha, ready):
    report = run(ready, alpha, detail=DETAIL.replace("250", "240"))
    gaps = {row["number"]: row["gap"] for row in report["controls"]}
    assert gaps == {"401": 0, "411": 10} and not report["ready"]
    assert not run(ready, alpha, detail=None)["ready"]
    assert not run(ready, alpha, GENERAL.replace("1100", "1101"))["ready"]


def test_unreadable_files_are_refused(alpha, ready):
    refused("IMPORT_INVALIDE", run, ready, alpha, "PK\x03\x04")
    refused("IMPORT_INVALIDE", run, ready, alpha, "compte;débit\n521;5\n")


def test_foreign_balances_keep_their_origin(euro, alpha, ready):
    general = GENERAL + "571;Caisse;200;\n101;Capital;;200\n"
    general = general.replace("débit;crédit", "débit;crédit;devise;montant d'origine")
    general = general.replace("571;Caisse;200;", "571;Caisse;200;;EUR;80")
    made = run(ready, alpha, general, confirm=True)
    line = EntryLine.objects.get(entry_id=made["entry_id"], account__number="571")
    assert (line.currency, line.original_amount, line.rate) == ("EUR", 80, D("2.5"))
    report = run(ready, alpha, general.replace("EUR;80", "EUR;"))
    assert "montant d'origine" in report["issues"][0]["message"]


def test_taking_over_in_the_middle_of_a_year_keeps_the_result(alpha, ledger):
    load(ledger, PLAN + "101;Capital;;\n")
    periods.set_first_year(
        ledger.pk, starts_on=datetime.date(2026, 1, 1), kept_from=datetime.date(2026, 3, 1)
    )
    active = ledgers.activate(ledger.pk, expected_version=1)
    general = GENERAL.replace("101;Capital;;1100", "101;Capital;;900\n706;Ventes;;200")
    report = run(active, alpha, general)
    assert "sans service" in report["issues"][0]["message"]
    service = active.departments.get(code="HEB").pk
    made = run(active, alpha, general, department_id=service, confirm=True)
    entry = Entry.objects.get(pk=made["entry_id"])
    assert entry.entry_date == datetime.date(2026, 3, 1)
    assert entry.lines.get(account__number="706").department_id == service


def test_api_controls_then_imports(client, alpha, ready):
    client.force_login(with_mfa(alpha, colleague(alpha, "chef_comptable")))
    url, options = reverse("accounting-opening"), headers(alpha)
    before = client.get(url, headers=options).json()
    assert (before["day"], before["entry_id"], before["total"]) == ("2026-01-01", None, None)

    def send(**more):
        return client.post(
            url,
            {
                "balance": SimpleUploadedFile("b.csv", GENERAL.encode()),
                "parties": SimpleUploadedFile("t.csv", DETAIL.encode()),
                "establishment_id": str(alpha.establishment.pk),
                **more,
            },
            headers=options,
        )

    checked = send()
    assert checked.status_code == 200, checked.content
    assert checked.json()["ready"] and checked.json()["debit"] == "1300.50"
    made = send(confirm="true").json()
    after = client.get(url, headers=options).json()
    assert after["entry_id"] == made["entry_id"] and after["status"] == "brouillard"


def test_the_ledger_book_counts_the_opening_once(alpha, ready):
    """L'à-nouveau du premier jour est le solde d'ouverture : ses lignes ne s'y ajoutent pas."""
    parameters.set_platform("accounting.self_validation_limit", 100_000)
    made = run(ready, alpha, confirm=True)
    entry = Entry.objects.get(pk=made["entry_id"])
    entries.validate(ready.pk, entry.pk, expected_version=entry.version)
    start, end = ready.years.first().starts_on, datetime.date(2026, 3, 1)
    places = {alpha.establishment.pk}
    printed = reports.ledger_rows(ready, start, end, places, D("0.01"))
    closing = {row[0]: row[-1] for row in printed}
    rows = reports.balance(ready, start=start, end=end, sites=places)["rows"]
    assert closing and closing == {
        r["number"]: r["closing_debit"] - r["closing_credit"] for r in rows
    }

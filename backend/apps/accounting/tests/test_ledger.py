"""Dossier, plan de comptes, journaux, exercices et périodes (Comptabilité, lot C-L1)."""

import datetime
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounting import tasks
from apps.accounting.models import Account, FiscalYear, Journal, Ledger, Period
from apps.accounting.services import accounts, chart_import, journals, ledgers, periods
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import (
    AuditLog,
    DomainEvent,
    Establishment,
    LegalEntity,
    Membership,
    Notification,
    Role,
    User,
)
from apps.core.services import accounts as identities
from apps.core.services import books, modules, rights, roles
from apps.core.services.legal_entities import VersionConflict, update_legal_entity
from apps.socle.services import invoices

pytestmark = pytest.mark.django_db
D = datetime.date
PLAN = """numéro;intitulé;nature;devise
4;Comptes de tiers;;
40;Fournisseurs et comptes rattachés;;
401;Fournisseurs, dettes en compte;;
411;Clients;;
521;Banques locales;;
571;Caisse;;
706;Services vendus;;
605;Autres achats;;
81;Valeurs comptables des cessions;;
82;Produits des cessions;;
91;Engagements;;
"""


@pytest.fixture
def today(monkeypatch):
    clock = SimpleNamespace(day=D(2026, 3, 10))
    monkeypatch.setattr(periods, "today", lambda: clock.day)
    return clock


@pytest.fixture
def alpha(tenants, today):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        modules.subscribe("accounting", starts_on=D(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "accounting")
        yield tenant


@pytest.fixture
def ledger(alpha):
    """Un dossier en préparation, avec son plan et son exercice 2026."""
    row = ledgers.open_ledger(alpha.establishment.pk)
    load(row, PLAN)
    periods.set_first_year(row.pk, starts_on=D(2026, 1, 1))
    return row


@pytest.fixture
def active(ledger):
    return ledgers.activate(ledger.pk, expected_version=1)


def load(ledger, text, confirm=True):
    report = chart_import.run(ledger.pk, text.encode(), confirm=confirm)
    return {row["number"]: row["status"] for row in report}


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected, error.value.detail
    return str(error.value.detail)


def account(ledger, number):
    return Account.objects.get(ledger=ledger, number=number)


def month(ledger, number, kind="mois"):
    return Period.objects.get(year__ledger=ledger, starts_on__year=2026, number=number, kind=kind)


def close(ledger, number, **options):
    row = month(ledger, number)
    return periods.close(ledger.pk, row.pk, expected_version=row.version, **options)


def colleague(tenant, role, name="paul", valid_to=None, place=None):
    member, _ = identities.create_local_account(username=name, first_name=name, last_name="T")
    Membership.objects.filter(pk=member.pk).update(status="active")
    with tenant_context(user_id=member.user_id):
        User.objects.filter(pk=member.user_id).update(must_change_password=False)
    roles.assign(
        actor=None,
        membership_id=member.pk,
        role_id=Role.objects.get(code=role).pk,
        scope="etablissements",
        establishment_ids=[(place or tenant.establishment).pk],
        valid_to=valid_to,
    )
    member.refresh_from_db()
    return member


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


def second_place(tenant, entity=None):
    return Establishment.objects.create(
        code="H2",
        name="Second",
        legal_entity=entity or tenant.entity,
        main_currency="USD",
        status="actif",
    )


def as_colleague(tenant, member):
    return tenant_context(organisation_id=tenant.organisation.id, user_id=member.user_id)


# Dossier.


def test_opening_creates_the_single_journals(alpha):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    codes = set(Journal.objects.filter(ledger=ledger).values_list("code", flat=True))
    assert codes == {"VE", "AC", "ST", "PA", "IM", "OD", "AN"}
    assert ledger.status == "preparation" and ledger.currency == ""
    assert not Journal.objects.filter(auto_validate=True).exists()
    refused("DOSSIER_EXISTANT", ledgers.open_ledger, alpha.establishment.pk)


def test_one_ledger_serves_every_place_of_the_company(alpha):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    other = second_place(alpha)
    assert ledgers.of(other.pk) == ledger
    company = LegalEntity.objects.create(
        legal_name="Autre", legal_form="SARL", head_office_address="x", accounting_currency="CDF"
    )
    other.legal_entity = company
    other.save()
    assert ledgers.of(other.pk) is None


def test_the_year_starts_in_january(alpha):
    update_legal_entity(alpha.entity.pk, expected_version=1, fiscal_year_start_month=4)
    refused("DEBUT_EXERCICE", ledgers.open_ledger, alpha.establishment.pk)
    update_legal_entity(alpha.entity.pk, expected_version=2, fiscal_year_start_month=1)
    ledgers.open_ledger(alpha.establishment.pk)
    refused(
        "DEBUT_EXERCICE",
        update_legal_entity,
        alpha.entity.pk,
        expected_version=3,
        fiscal_year_start_month=4,
    )


def test_an_empty_ledger_cannot_be_activated(alpha):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    found = {row["code"]: row["blocking"] for row in ledgers.checks(ledger)}
    assert found == {"PLAN_VIDE": True, "EXERCICE_ABSENT": True, "SANS_TRESORERIE": False}
    refused("DOSSIER_INCOMPLET", ledgers.activate, ledger.pk, expected_version=1)


def test_activation_freezes_the_currency_and_opens_past_months(alpha, ledger):
    update_legal_entity(alpha.entity.pk, expected_version=1, accounting_currency="CDF")
    row = ledgers.activate(ledger.pk, expected_version=1)
    assert (row.status, row.currency) == ("actif", "CDF")
    refused(
        "MONNAIE_FIGEE",
        update_legal_entity,
        alpha.entity.pk,
        expected_version=2,
        accounting_currency="USD",
    )
    update_legal_entity(alpha.entity.pk, expected_version=2, legal_form="SA")
    opened = Period.objects.filter(status="ouverte").values_list("number", flat=True)
    assert sorted(opened) == [1, 2, 3]
    refused("DOSSIER_ACTIF", ledgers.activate, ledger.pk, expected_version=2)
    with pytest.raises(VersionConflict):
        ledgers.activate(ledger.pk, expected_version=1)


@pytest.mark.parametrize("change", [{"currency": "EUR"}, {"status": "preparation"}])
def test_the_database_freezes_an_active_ledger(active, change):
    with pytest.raises(DatabaseError), transaction.atomic():
        Ledger.objects.filter(pk=active.pk).update(**change)


def test_a_place_without_the_module_is_reported(alpha, ledger):
    second_place(alpha)
    rights.invalidate()
    found = {row["code"]: row["detail"] for row in ledgers.checks(ledger)}
    assert found["ETABLISSEMENT_SANS_MODULE"] == "Second"


# Plan de comptes.


def test_import_is_simulated_first(alpha):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    report = load(ledger, PLAN, confirm=False)
    assert report["401"] == "a_creer" and report["4"] == report["91"] == "ignore"
    assert not Account.objects.exists()
    load(ledger, PLAN)
    assert Account.objects.count() == 9
    assert set(load(ledger, PLAN).values()) == {"inchange", "ignore"}


def test_import_derives_nature_parent_and_settings(ledger):
    assert account(ledger, "401").parent == account(ledger, "40")
    natures = dict(Account.objects.values_list("number", "nature"))
    assert natures["401"] == natures["571"] == "bilan"
    assert (natures["605"], natures["706"]) == ("charge", "produit")
    assert (natures["81"], natures["82"]) == ("charge", "produit")
    supplier, bank = account(ledger, "401"), account(ledger, "521")
    assert supplier.is_standard and supplier.is_control and supplier.is_matchable
    assert bank.is_reconcilable and not bank.is_control


def test_import_columns_win_over_suggestions(alpha):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    load(ledger, "Compte,Libellé,Collectif,Lettrable,Devise\n401,Fournisseurs,non,oui,usd\n")
    row = account(ledger, "401")
    assert (row.is_control, row.is_matchable, row.currency) == (False, True, "USD")


@pytest.mark.parametrize(
    "line",
    [
        "4A1;Clients;;",
        "0123;Clients;;",
        "411;;;",
        "411;Clients;passif;",
        "411;Clients;;XXX",
    ],
)
def test_import_reports_a_bad_line_and_keeps_the_others(alpha, line):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    text = f"numéro;intitulé;nature;devise\n{line}\n706;Services;;\n706;Encore;;\n"
    report = chart_import.run(ledger.pk, text.encode(), confirm=True)
    assert [row["status"] for row in report] == ["erreur", "a_creer", "erreur"]
    assert report[0]["message"] and Account.objects.count() == 1


@pytest.mark.parametrize("content", [b"", b"a;b\n1;2\n", b"PK\x03\x04", b"numero;nom\n"])
def test_unreadable_files_are_refused(alpha, content):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    refused("IMPORT_INVALIDE", chart_import.run, ledger.pk, content)


def test_a_new_edition_corrects_a_draft_but_not_an_active_plan(ledger):
    edition = "numéro;intitulé\n706;Prestations\n707;Produits accessoires\n"
    assert load(ledger, edition) == {"706": "a_modifier", "707": "a_creer"}
    assert account(ledger, "706").label == "Prestations"
    ledgers.activate(ledger.pk, expected_version=1)
    edition = "numéro;intitulé\n706;Services\n708;Divers\n"
    assert load(ledger, edition) == {"706": "different", "708": "a_creer"}
    assert account(ledger, "706").label == "Prestations"


def test_an_added_account_extends_a_standard_one(ledger):
    row = accounts.create(ledger.pk, number="7061", label="Hébergement")
    assert (row.nature, row.is_standard, row.parent.number) == ("produit", False, "706")
    parent = accounts.with_children(Account.objects.all()).get(number="706")
    assert parent.subdivided
    refused("COMPTE_SUBDIVISE", accounts.check_postable, parent)
    refused("CODE_EXISTANT", accounts.create, ledger.pk, number="7061", label="Encore")
    refused("COMPTE_HORS_PLAN", accounts.create, ledger.pk, number="7551", label="Ailleurs")
    refused("NUMERO_INVALIDE", accounts.create, ledger.pk, number="911", label="Classe 9")


def test_an_intermediate_account_takes_its_children(ledger):
    child = accounts.create(ledger.pk, number="70611", label="Suites")
    middle = accounts.create(ledger.pk, number="7061", label="Hébergement")
    child.refresh_from_db()
    assert child.parent == middle


def test_a_standard_label_is_locked(ledger):
    row = account(ledger, "706")
    refused(
        "COMPTE_NORMALISE", accounts.update, ledger.pk, row.pk, expected_version=1, label="Autre"
    )
    row = accounts.update(ledger.pk, row.pk, expected_version=1, required_axes=["evenement"])
    assert row.required_axes == ["evenement"]
    own = accounts.create(ledger.pk, number="7061", label="Hebergement")
    own = accounts.update(ledger.pk, own.pk, expected_version=1, label="Hébergement")
    assert own.label == "Hébergement"
    with pytest.raises(VersionConflict):
        accounts.update(ledger.pk, own.pk, expected_version=1, label="Périmé")
    with pytest.raises(DatabaseError), transaction.atomic():
        Account.objects.filter(pk=own.pk).update(number="7062")


def test_closing_and_archiving_respect_the_tree(ledger):
    parent = account(ledger, "706")
    child = accounts.create(ledger.pk, number="7061", label="Hébergement")

    def status(row, value):
        row.refresh_from_db()
        return accounts.set_status(ledger.pk, row.pk, expected_version=row.version, status=value)

    refused("COMPTE_UTILISE", status, parent, "archive")
    status(child, "archive")
    parent = status(parent, "ferme")
    refused("COMPTE_FERME", accounts.check_postable, parent)
    refused("COMPTE_FERME", status, child, "actif")


# Journaux.


def test_a_treasury_journal_needs_its_own_account(ledger):
    bank = account(ledger, "521")
    make = {"code": "bq1", "label": "Rawbank", "type": "banque"}
    refused("COMPTE_OBLIGATOIRE", journals.create, ledger.pk, **make)
    refused(
        "COMPTE_INVALIDE",
        journals.create,
        ledger.pk,
        account_id=account(ledger, "706").pk,
        **make,
    )
    row = journals.create(ledger.pk, account_id=bank.pk, **make)
    assert (row.code, row.account) == ("BQ1", bank)
    refused(
        "CODE_EXISTANT",
        journals.create,
        ledger.pk,
        code="BQ2",
        label="x",
        type="banque",
        account_id=bank.pk,
    )
    # Le compte d'un journal ne se subdivise pas et ne s'archive pas.
    refused("COMPTE_UTILISE", accounts.create, ledger.pk, number="5211", label="x")
    refused(
        "COMPTE_UTILISE",
        accounts.set_status,
        ledger.pk,
        bank.pk,
        expected_version=1,
        status="archive",
    )
    refused("COMPTE_SUBDIVISE", load, ledger, "numéro;intitulé\n5211;Banque X\n")
    assert not Account.objects.filter(number="5211").exists()


def test_a_journal_keeps_its_code(ledger):
    row = Journal.objects.get(ledger=ledger, code="OD")
    row = journals.update(ledger.pk, row.pk, expected_version=1, label="Divers", status="archive")
    assert row.status == "archive"
    with pytest.raises(DatabaseError), transaction.atomic():
        Journal.objects.filter(pk=row.pk).update(code="DV")
    opening = Journal.objects.get(ledger=ledger, code="AN")
    with pytest.raises(Refused):
        journals.update(ledger.pk, opening.pk, expected_version=1, status="archive")


# Exercices.


def test_a_year_has_twelve_months_and_an_inventory(ledger):
    year = FiscalYear.objects.get(ledger=ledger)
    rows = list(year.periods.all())
    assert (year.starts_on, year.ends_on) == (D(2026, 1, 1), D(2026, 12, 31))
    assert [row.kind for row in rows] == ["mois"] * 12 + ["inventaire"]
    assert rows[1].ends_on == D(2026, 2, 28) and rows[-1].starts_on == D(2026, 12, 31)


def test_first_year_of_a_new_company(ledger):
    year = periods.set_first_year(ledger.pk, starts_on=D(2025, 9, 15), extended=True)
    assert year.ends_on == D(2026, 12, 31)
    assert year.periods.filter(kind="mois").count() == 16
    assert year.periods.first().starts_on == D(2025, 9, 15)
    assert FiscalYear.objects.count() == 1  # Remplace le précédent, tant qu'on prépare.
    refused(
        "DATE_INVALIDE",
        periods.set_first_year,
        ledger.pk,
        starts_on=D(2026, 3, 1),
        extended=True,
    )
    refused("DATE_INVALIDE", periods.set_first_year, ledger.pk, starts_on=D(2206, 1, 1))


def test_taking_over_in_the_middle_of_a_year(ledger):
    first = {"starts_on": D(2026, 1, 1)}
    year = periods.set_first_year(ledger.pk, kept_from=D(2026, 7, 1), **first)
    assert [row.number for row in year.periods.all()] == [7, 8, 9, 10, 11, 12, 13]
    for wrong in (D(2026, 7, 2), D(2025, 12, 1), D(2027, 1, 1)):
        refused("DATE_INVALIDE", periods.set_first_year, ledger.pk, kept_from=wrong, **first)


def test_two_open_years_at_most(active, today):
    year = periods.add_next_year(active.pk)
    assert year.starts_on == D(2027, 1, 1)
    refused("EXERCICES_OUVERTS", periods.add_next_year, active.pk)
    refused("DOSSIER_ACTIF", periods.set_first_year, active.pk, starts_on=D(2026, 1, 1))
    with pytest.raises(DatabaseError), transaction.atomic():
        FiscalYear(
            ledger=active, starts_on=D(2026, 6, 1), ends_on=D(2027, 5, 31), kept_from=D(2026, 6, 1)
        ).save()


# Périodes.


def test_months_open_by_themselves_or_ahead_in_order(alpha, active, today):
    may = month(active, 5)
    refused("PERIODE_PRECEDENTE", periods.open_period, active.pk, may.pk, expected_version=1)
    april = month(active, 4)
    assert periods.open_period(active.pk, april.pk, expected_version=1).status == "ouverte"
    today.day = D(2026, 5, 1)
    assert tasks.open_months() == 1 and tasks.open_months() == 0
    may.refresh_from_db()
    assert may.status == "ouverte"


def test_months_close_in_order_once_over(alpha, active):
    refused("PERIODE_PRECEDENTE_OUVERTE", close, active, 2)
    assert close(active, 1).status == "fermee"
    assert books.closed_through(alpha.entity.pk) == D(2026, 1, 31)
    close(active, 2)
    refused("CONTROLES_NON_LEVES", close, active, 3)  # Mars n'est pas terminé.
    refused("PERIODE_NON_OUVERTE", close, active, 1)
    refused("PERIODE_NON_OUVERTE", close, active, 6)
    kinds = DomainEvent.objects.filter(kind="accounting.period_closed")
    assert sorted(e.payload["starts_on"] for e in kinds) == ["2026-01-01", "2026-02-01"]


def test_a_warning_is_justified(alpha, active):
    second_place(alpha)
    rights.invalidate()
    refused("CONTROLES_NON_LEVES", close, active, 1)
    refused(
        "CONTROLES_NON_LEVES",
        close,
        active,
        1,
        justifications={"ETABLISSEMENT_SANS_MODULE": "  "},
    )
    row = close(
        active, 1, justifications={"ETABLISSEMENT_SANS_MODULE": "Fermé en janvier", "X": "y"}
    )
    assert row.justifications == {"ETABLISSEMENT_SANS_MODULE": "Fermé en janvier"}


def test_the_inventory_does_not_hold_the_next_year(active, today):
    periods.add_next_year(active.pk)
    today.day = D(2027, 2, 10)
    tasks.open_months()
    for number in range(1, 13):
        close(active, number)
    january = Period.objects.get(year__ledger=active, starts_on=D(2027, 1, 1))
    row = periods.close(active.pk, january.pk, expected_version=january.version)
    assert row.status == "fermee" and month(active, 13, "inventaire").status == "ouverte"


def test_reopening_takes_two_people(alpha, active):
    close(active, 1)
    close(active, 2)
    chief = colleague(alpha, "chef_comptable")
    row = month(active, 1)
    args = (active.pk, row.pk)
    refused("MOTIF_OBLIGATOIRE", periods.request_reopening, *args, expected_version=3, reason=" ")
    refused("DEMANDE_ABSENTE", periods.confirm_reopening, *args, expected_version=3)
    periods.request_reopening(*args, expected_version=3, reason="Facture oubliée")
    assert Notification.objects.get(kind="accounting_period.reopening").membership_id == chief.pk
    refused("DEMANDE_EN_COURS", periods.request_reopening, *args, expected_version=4, reason="x")
    refused("AUTO_APPROBATION", periods.confirm_reopening, *args, expected_version=4)
    assert books.closed_through(alpha.entity.pk) == D(2026, 2, 28)
    with as_colleague(alpha, chief):
        row = periods.confirm_reopening(*args, expected_version=4)
    assert (row.status, row.closed_at, row.reopen_reason) == ("ouverte", None, "")
    assert books.closed_through(alpha.entity.pk) is None
    assert AuditLog.objects.get(action="period.reopen").after["reason"] == "Facture oubliée"
    assert DomainEvent.objects.filter(kind="accounting.period_reopened").count() == 1
    # Février reste fermé, mais attend un nouveau contrôle, après janvier.
    assert month(active, 2).needs_review and not month(active, 3).needs_review
    refused("PERIODE_PRECEDENTE_OUVERTE", close, active, 2)
    close(active, 1)
    assert not close(active, 2).needs_review
    assert books.closed_through(alpha.entity.pk) == D(2026, 2, 28)


def test_a_reopening_can_be_dropped(active):
    row = close(active, 1)
    row = periods.request_reopening(active.pk, row.pk, expected_version=3, reason="Erreur")
    row = periods.cancel_reopening(active.pk, row.pk, expected_version=4)
    assert row.status == "fermee" and row.reopen_requested_at is None


def test_a_sealed_period_never_changes(active):
    row = close(active, 1)
    Period.objects.filter(pk=row.pk).update(status="cloturee")
    refused(
        "PERIODE_SCELLEE",
        periods.request_reopening,
        active.pk,
        row.pk,
        expected_version=3,
        reason="x",
    )
    with pytest.raises(DatabaseError), transaction.atomic():
        Period.objects.filter(pk=row.pk).update(status="ouverte")
    with pytest.raises(DatabaseError), transaction.atomic():
        Period.objects.filter(pk=row.pk).delete()


def test_a_draft_ledger_has_no_open_month(ledger):
    row = month(ledger, 1)
    refused(
        "DOSSIER_EN_PREPARATION", periods.close, ledger.pk, row.pk, expected_version=row.version
    )
    assert tasks.open_months() == 0


def test_an_invoice_is_not_backdated_into_closed_books(alpha):
    day = timezone.now().date()
    books.set_closed_through(alpha.entity.pk, day - datetime.timedelta(days=1))
    draft = invoices.create_draft(
        establishment_id=alpha.establishment.pk,
        customer_id=alpha.customer.pk,
        lines=[{"label": "Nuitée", "quantity": 1, "unit_price": 100, "family": "hebergement"}],
    )
    held = rights.for_membership(alpha.membership.pk)
    options = {"held": held, "backdate_reason": "Oubli", "may_backdate": True}
    refused(
        "PERIODE_FERMEE",
        invoices.issue,
        draft.pk,
        issue_date=day - datetime.timedelta(days=1),
        **options,
    )
    assert invoices.issue(draft.pk, **options).issue_date == day


# Rôles et routes.


def test_role_templates(alpha):
    def held(code):
        return rights.role_permissions(Role.objects.get(code=code))

    assert {"account.view", "account.create", "period.view"} <= set(held("comptable"))
    assert not {"ledger.manage", "period.close", "period.reopen"} & set(held("comptable"))
    chief = held("chef_comptable")
    assert {"ledger.manage", "journal.manage", "period.reopen", "invoice.issue"} <= set(chief)
    assert set(held("expert_comptable")) == {"account.view", "period.view"}


def test_the_external_accountant_has_an_end_date(alpha):
    refused("DATE_FIN_OBLIGATOIRE", colleague, alpha, "expert_comptable")
    later = timezone.now() + datetime.timedelta(days=30)
    member = colleague(alpha, "expert_comptable", name="marie", valid_to=later)
    assert rights.for_membership(member.pk).has("account.view", alpha.establishment.pk)


def test_api_from_opening_to_closing(client, alpha):
    client.force_login(alpha.user)

    def call(method, name, pk=None, data=None, status=200, **extra):
        url = reverse(name, args=[pk] if pk else [])
        if data is not None and "content_type" not in extra and "file" not in data:
            extra["content_type"] = "application/json"
        response = getattr(client, method)(url, headers=headers(alpha), data=data, **extra)
        assert response.status_code == status, response.content
        return response.json()

    empty = call("get", "accounting-ledger")
    assert empty["ledger"] is None and empty["currency"] == "USD"
    assert call("get", "accounting-account-list") == call("get", "accounting-year-list") == []
    missing = call(
        "post", "accounting-account-list", data={"number": "7061", "label": "x"}, status=409
    )
    assert missing["code"] == "DOSSIER_ABSENT"
    call("post", "accounting-ledger", data={}, status=201)
    file = SimpleUploadedFile("plan.csv", PLAN.encode(), content_type="text/csv")
    call("post", "accounting-account-import", data={"file": file, "confirm": "true"})
    call("post", "accounting-year-list", data={"starts_on": "2026-01-01"}, status=201)
    done = call("post", "accounting-ledger-activate", data={"version": 1})
    assert done["ledger"]["status"] == "actif" and done["accounts"] == 9

    plan = {row["number"]: row for row in call("get", "accounting-account-list")}
    row = call(
        "patch",
        "accounting-account",
        plan["706"]["id"],
        {"version": 1, "required_axes": ["evenement"]},
    )
    assert row["required_axes"] == ["evenement"] and row["subdivided"] is False
    call("post", "accounting-account-status", row["id"], {"version": 2, "status": "ferme"})
    bank = {"code": "BQ", "label": "Banque", "type": "banque", "account_id": plan["521"]["id"]}
    journal = call("post", "accounting-journal-list", data=bank, status=201)
    assert journal["account_number"] == "521"
    call("patch", "accounting-journal", journal["id"], {"version": 1, "auto_validate": True})

    january = call("get", "accounting-year-list")[0]["periods"][0]
    assert call("get", "accounting-period-checks", january["id"]) == []
    years = call("post", "accounting-period-close", january["id"], {"version": 2})
    closed = years[0]["periods"][0]
    assert closed["status"] == "fermee" and closed["closed_by"] == "Test ALPHA"
    body = {"version": 3, "reason": "Erreur"}
    years = call("post", "accounting-period-reopen", january["id"], body)
    assert years[0]["periods"][0]["requested_by_me"] is True
    refusal = call(
        "post", "accounting-period-reopen-confirm", january["id"], {"version": 4}, status=409
    )
    assert refusal["code"] == "AUTO_APPROBATION"
    call("post", "accounting-period-reopen-cancel", january["id"], {"version": 4})
    april = years[0]["periods"][3]
    call("post", "accounting-period-open", april["id"], {"version": 1})
    assert len(call("post", "accounting-year-list", data={}, status=201)) == 2


def test_changing_the_ledger_needs_the_right_everywhere(client, alpha, ledger):
    chief = colleague(alpha, "chef_comptable")
    client.force_login(User.objects.get(pk=chief.user_id))
    url, body = reverse("accounting-account-list"), {"number": "7061", "label": "x"}
    options = {"headers": headers(alpha), "content_type": "application/json"}
    assert client.post(url, body, **options).status_code == 201
    second_place(alpha)
    rights.invalidate()
    response = client.post(url, {**body, "number": "7062"}, **options)
    assert response.json()["code"] == "DROIT_INSUFFISANT" and "Second" in response.json()["message"]
    assert client.get(url, headers=headers(alpha)).status_code == 200


def test_the_accountant_does_not_close(client, alpha, active):
    clerk = colleague(alpha, "comptable")
    client.force_login(User.objects.get(pk=clerk.user_id))
    row = month(active, 1)
    response = client.post(
        reverse("accounting-period-close", args=[row.pk]),
        {"version": row.version},
        headers=headers(alpha),
        content_type="application/json",
    )
    assert response.status_code == 403

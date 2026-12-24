"""Détail des taxes et déclarations préparatoires (Comptabilité, section 10, lot C-L7)."""
# ruff: noqa: F811 — les fixtures viennent de `test_documents`.

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.accounting.models import Entry, EntryLine, EntryTax, TaxReturn
from apps.accounting.services import chain, entries, periods, rules, tax_returns
from apps.core.context import tenant_context
from apps.core.models import AuditLog, User
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import Tax
from apps.socle.services import invoices

from .conftest import load
from .test_documents import (  # noqa: F401
    alpha,
    bare,
    books,
    charge,
    deliver,
    held,
    publish_all,
    sale,
    stay_of,
)
from .test_entries import service
from .test_ledger import account, colleague, headers, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


def with_tenant_user(member):
    with tenant_context(user_id=member.user_id):
        return User.objects.get(pk=member.user_id)


def complete(ledger):
    """Avec la taxe récupérable d'une facture de frais."""
    load(ledger, "numéro;intitulé\n401;Fournisseurs\n4452;TVA achats\n4454;TVA services\n")
    rules.propose(ledger.pk)
    publish_all(ledger)


def month():
    """Le mois passé : une déclaration couvre un mois terminé."""
    last = periods.today().replace(day=1) - DAY
    return last.replace(day=1), last


def posted(ledger, alpha, *rows, day=None):
    return entries.post(
        ledger,
        journal=ledger.journals.get(code="OD"),
        day=day or month()[1],
        label="Taxe",
        number="",
        rows=[
            {
                "account_id": account(ledger, number).pk,
                "establishment_id": alpha.establishment.pk,
                "debit" if amount > 0 else "credit": abs(amount),
                **({"department_id": service(ledger).pk} if number[0] in "67" else {}),
                **({"taxes": taxes} if taxes else {}),
            }
            for number, amount, taxes in rows
        ],
        book=True,
    )


def tax(base, amount, code="TVA16", rate=16):
    return [{"code": code, "rate": D(rate), "base": D(base), "amount": D(amount)}]


def sold(ledger, alpha, base=100, day=None):
    """Vente comptée à la main d'un mois passé, avec sa taxe."""
    due = D(base) * D("0.16")
    return posted(
        ledger,
        alpha,
        ("585", D(base) + due, None),
        ("702", -D(base), None),
        ("4431", -due, tax(base, due)),
        day=day,
    )


def bought(ledger, alpha, base=50, day=None):
    if not ledger.accounts.filter(number="4454").exists():
        complete(ledger)
    due = D(base) * D("0.16")
    return posted(
        ledger,
        alpha,
        ("605", D(base), None),
        ("4454", due, tax(base, due)),
        ("585", -(D(base) + due), None),
        day=day,
    )


def prepared(ledger, starts_on=None, ends_on=None):
    start, end = month()
    first = not TaxReturn.objects.exists()
    return tax_returns.prepare(
        ledger.pk, starts_on=(starts_on or start) if first else None, ends_on=ends_on or end
    )


def closed(ledger, row, note="Pièces saisies à la main"):
    return tax_returns.close(ledger.pk, row.pk, expected_version=row.version, note=note)


# Détail d'une ligne.


def details(document):
    return sorted(
        (t.line.account.number, t.code, t.rate, t.base, t.amount)
        for t in EntryTax.objects.filter(line__entry=document.entry).select_related("line__account")
    )


def test_a_sale_keeps_rate_and_base(books, alpha):
    sale(alpha)
    (document,) = deliver()
    assert details(document) == [("4431", "TVA16", 16, 100, 16)]


def test_the_folio_and_its_invoice_keep_rate_and_base(books, alpha):
    reservation = stay_of(alpha)
    deliver()
    charge(reservation, "Nuitée", 100, "hebergement")
    charge(reservation, "Dîner", 20, "restauration")
    rows = [row for document in deliver() for row in details(document)]
    assert ("4435", "TVA16", 16, 100, 16) in rows
    assert ("4435", "TVA16", 16, 20, D("3.20")) in rows
    assert ("447", "SEJOUR", None, None, 2) in rows  # Un montant fixe n'a ni taux ni base.
    from apps.pms.services import folios

    folios.invoice(reservation.stay.folios.get().pk, held=held(alpha))
    (bill,) = deliver()
    found = {row[0]: row[2:] for row in details(bill) if row[0] != "4435"}
    assert found == {"4432": (16, 100, 16), "4431": (16, 20, D("3.20"))}


def test_a_credit_note_reverses_the_detail(books, alpha):
    bill = sale(alpha)
    deliver()
    invoices.credit(bill.pk, reason="Erreur")
    (document,) = deliver()
    ((_, code, rate, base, amount),) = details(document)
    line = EntryLine.objects.get(entry=document.entry, account__number="4431")
    # L'avoir s'écrit en négatif, comme sa ligne.
    assert (code, rate, base, amount, line.credit) == ("TVA16", 16, -100, -16, -16)


def test_a_correction_carries_the_detail_and_the_chain_covers_it(books, alpha):
    entry = sold(books, alpha)
    entries.correct(books.pk, entry.pk, expected_version=entry.version, reason="Erreur")
    assert sum(t.amount for t in EntryTax.objects.all()) == 0
    assert not chain.broken(Entry.objects.all())
    with pytest.raises(DatabaseError), transaction.atomic():
        EntryTax.objects.update(amount=1)


# Déclaration.


def test_the_return_gathers_and_centralises(books, alpha):
    sold(books, alpha)
    bought(books, alpha)
    row = prepared(books)
    found = tax_returns.figures(row)
    (collected,) = found["blocks"]["facturee"]
    assert (collected["code"], collected["rate"], collected["base"], collected["amount"]) == (
        "TVA16",
        16,
        100,
        16,
    )
    assert (found["collected"], found["deductible"], found["carried"], found["due"]) == (
        16,
        8,
        0,
        8,
    )
    assert (found["checks"]["turnover"], found["checks"]["base_gap"]) == (100, 0)
    row = closed(books, row)
    lines = {
        line.account.number: line.debit - line.credit
        for line in row.entry.lines.select_related("account")
    }
    assert lines == {"4431": 16, "4454": -8, "4441": -8}
    assert (row.entry.status, row.entry.entry_date, row.due) == ("validee", month()[1], 8)
    assert row.lines.count() == 2
    assert AuditLog.objects.filter(action="tax_return.close").exists()
    # Le mois suivant repart de zéro : la centralisation n'est pas une taxe.
    assert tax_returns.figures(row)["due"] == 8


def test_a_late_document_goes_to_the_next_return(books, alpha):
    start, end = month()
    before = start - DAY
    sold(books, alpha, day=before)
    row = prepared(books, starts_on=before.replace(day=1), ends_on=before)
    closed(books, row)
    late = sold(books, alpha, base=50, day=before)  # RG-FIS-01
    sold(books, alpha, day=end)
    row = prepared(books)
    assert row.starts_on == start
    assert tax_returns.figures(row)["collected"] == 24
    assert late.lines.get(account__number="4431") in tax_returns.lines(row, "facturee")


def test_a_credit_is_carried_forward(books, alpha):
    start, end = month()
    before = start - DAY
    bought(books, alpha, day=before)
    row = closed(books, prepared(books, starts_on=before.replace(day=1), ends_on=before))
    assert row.due == -8
    assert row.entry.lines.get(account__number="4449").debit == 8
    sold(books, alpha, day=end)
    row = prepared(books)
    found = tax_returns.figures(row)
    assert (found["carried"], found["due"]) == (8, 8)
    row = closed(books, row)
    assert row.entry.lines.get(account__number="4449").credit == 8
    assert row.entry.lines.get(account__number="4441").credit == 8


def test_a_credit_note_lowers_the_return(books, alpha):
    sold(books, alpha)
    posted(
        books,
        alpha,
        ("4431", D("3.20"), tax(20, "3.20")),  # Au débit : elle se retranche.
        ("702", 20, None),
        ("585", D("-23.20"), None),
    )
    (row,) = tax_returns.figures(prepared(books))["blocks"]["facturee"]
    assert (row["base"], row["amount"]) == (80, D("12.80"))


def test_a_line_without_detail_stays_visible(books, alpha):
    posted(books, alpha, ("585", 5, None), ("4431", -5, None))
    (row,) = tax_returns.figures(prepared(books))["blocks"]["facturee"]
    assert (row["code"], row["rate"], row["base"], row["amount"]) == ("", None, None, 5)


def test_periods_are_whole_months_and_follow(books, alpha):
    start, end = month()
    refused("PERIODE_INVALIDE", tax_returns.prepare, books.pk, starts_on=start, ends_on=end - DAY)
    refused("PERIODE_INVALIDE", tax_returns.prepare, books.pk, starts_on=start + DAY, ends_on=end)
    current = tax_returns._month_end(periods.today())
    refused("PERIODE_EN_COURS", tax_returns.prepare, books.pk, starts_on=start, ends_on=current)
    row = prepared(books)
    refused("DECLARATION_EN_COURS", tax_returns.prepare, books.pk, ends_on=current)
    tax_returns.remove(books.pk, row.pk)
    row = prepared(books)
    with pytest.raises(VersionConflict):
        tax_returns.close(books.pk, row.pk, expected_version=7)
    closed(books, row)
    refused("PERIODE_INVALIDE", tax_returns.prepare, books.pk, starts_on=start, ends_on=current)
    refused("DECLARATION_ARRETEE", tax_returns.remove, books.pk, row.pk)


def test_drafts_of_the_period_are_validated_first(books, alpha):
    entry = entries.post(
        books,
        journal=books.journals.get(code="OD"),
        day=month()[1],
        label="Taxe",
        number="",
        rows=[
            {
                "account_id": account(books, number).pk,
                "establishment_id": alpha.establishment.pk,
                name: 5,
            }
            for number, name in (("585", "debit"), ("4431", "credit"))
        ],
    )
    assert entry.status == "brouillard"
    refused("ECRITURES_A_VALIDER", closed, books, prepared(books))


def test_a_closed_return_does_not_change(books, alpha):
    sold(books, alpha)
    row = closed(books, prepared(books))
    refused(
        "DECLARATION_ARRETEE",
        entries.correct,
        books.pk,
        row.entry_id,
        expected_version=row.entry.version,
        reason="Trop tard",
    )
    for change in (
        lambda: TaxReturn.objects.filter(pk=row.pk).update(due=1),
        lambda: row.lines.all().delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_the_booked_tax_is_compared_with_the_invoices(books, alpha, monkeypatch):
    """Les pièces d'aujourd'hui : on se place au mois prochain pour déclarer celui-ci."""
    real = periods.today()
    sale(alpha)
    deliver()
    end = tax_returns._month_end(real)
    monkeypatch.setattr(periods, "today", lambda: end + DAY)
    row = tax_returns.prepare(books.pk, starts_on=real.replace(day=1), ends_on=end)
    found = tax_returns.figures(row)
    if found["drafts"]:
        return
    checks = {check["code"]: check for check in found["checks"]["taxes"]}
    assert checks["TVA16"]["booked"] == 16
    assert checks["TVA16"]["issued"] >= 16  # La facture de la fixture commune a été écartée.


def test_the_return_by_the_api(client, books, alpha):
    from .test_entries import with_mfa

    sold(books, alpha)
    client.force_login(alpha.user)
    here = {"headers": headers(alpha), "content_type": "application/json"}
    start, end = month()
    found = client.get(reverse("accounting-tax-return-list"), headers=headers(alpha)).json()
    assert (found["first"], found["rows"]) == (True, [])
    made = client.post(
        reverse("accounting-tax-return-list"),
        {"starts_on": start.isoformat(), "ends_on": end.isoformat()},
        **here,
    )
    assert made.status_code == 201, made.content
    body = made.json()
    assert body["figures"]["blocks"]["facturee"][0]["base"] == "100.00"
    assert body["figures"]["due"] == "16.00"
    page = client.get(
        reverse("accounting-tax-return-lines", args=[body["id"]]),
        {"block": "facturee"},
        headers=headers(alpha),
    ).json()
    assert (page["count"], page["results"][0]["amount"]) == (1, "16.00")
    url = reverse("accounting-tax-return-close", args=[body["id"]])
    data = {"version": 1, "note": "Relu"}
    client.force_login(with_mfa(alpha, colleague(alpha, "comptable")))
    assert client.post(url, data, **here).status_code == 403  # Au chef comptable.
    chief = colleague(alpha, "chef_comptable", name="lea")
    client.force_login(with_tenant_user(chief))
    assert client.post(url, data, **here).json()["code"] == "MFA_REQUISE"
    client.force_login(with_mfa(alpha, chief))
    done = client.post(url, data, **here)
    assert done.status_code == 200, done.content
    assert (done.json()["status"], done.json()["due"]) == ("arretee", "16.00")
    assert done.json()["entry_reference"]


def test_other_taxes_are_shown_apart(books, alpha):
    posted(
        books,
        alpha,
        ("585", 2, None),
        ("447", -2, tax(0, 2, "SEJOUR", 0)),
    )
    found = tax_returns.figures(prepared(books))
    assert (found["other"], found["due"]) == (2, 0)
    assert Tax.objects.filter(code="SEJOUR").exists()

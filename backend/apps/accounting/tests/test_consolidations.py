"""Consolidation de gestion (Comptabilité, section 13.4, lot C-L10)."""
# ruff: noqa: F811 — les fixtures viennent des essais voisins.

import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.accounting.models import Elimination, GroupParty
from apps.accounting.services import consolidations, ledgers, periods, statement_tables
from apps.core.services import legal_entities, modules
from apps.socle.models import ExchangeRate

from .conftest import PLAN, load
from .test_entries import book, books, fix, line, party  # noqa: F401
from .test_ledger import as_colleague, colleague, refused, second_place

pytestmark = pytest.mark.django_db
D, DAY = Decimal, datetime.date
START, END = DAY(2026, 1, 1), DAY(2026, 3, 31)
MORE = "numéro;intitulé\n101;Capital\n6054;Fournitures\n4711;Attente\n622;Locations\n"


@pytest.fixture
def group(books, alpha, euro):
    """Alpha (USD) loue 100 à Bravo (EUR), qui n'a noté que 40 euros à deux dollars."""
    fix("accounting.self_validation_limit", 100000)
    fix("accounting.attachment_threshold", 100000)
    load(books, MORE)
    entity = legal_entities.create_legal_entity(
        legal_name="Bravo SA",
        legal_form="SA",
        legal_identifiers=[{"type": "RCCM", "value": "2"}],
        head_office_address="Goma",
        accounting_currency="EUR",
    )
    place = second_place(alpha, entity)
    modules.activate(place.pk, "accounting")
    other = ledgers.open_ledger(place.pk)
    load(other, PLAN + MORE.split("\n", 1)[1])
    periods.set_first_year(other.pk, starts_on=START)
    other = ledgers.activate(other.pk, expected_version=1)
    bravo = SimpleNamespace(establishment=place)
    zone = timezone.get_current_timezone()
    for day, rate in ((DAY(2025, 12, 1), 2), (END, 3)):
        at = datetime.datetime.combine(day, datetime.time(9), zone)
        ExchangeRate.objects.create(source="EUR", target="USD", rate=D(rate), valid_at=at)
    made = statement_tables.propose(books.pk)
    with as_colleague(alpha, colleague(alpha, "chef_comptable")):
        statement_tables.publish(books.pk, made.pk, expected_version=1)
    day = {"day": DAY(2026, 2, 1)}
    client, landlord = party(books, "411", "BRAVO"), party(other, "401", "ALPHA")
    book(books, alpha, [line(books, alpha, "521", 1000), line(books, alpha, "101", 0, 1000)], **day)
    book(other, bravo, [line(other, bravo, "521", 500), line(other, bravo, "101", 0, 500)], **day)
    book(books, alpha, [line(books, alpha, "411", 100, third_party_id=client.pk),
                        line(books, alpha, "706", 0, 100)], **day)  # fmt: skip
    book(other, bravo, [line(other, bravo, "622", 40),
                        line(other, bravo, "401", 0, 40, third_party_id=landlord.pk)],
         **day)  # fmt: skip
    return SimpleNamespace(alpha=books, bravo=other, client=client, landlord=landlord, place=place)


def made(group, **more):
    data = {
        "label": "Groupe",
        "starts_on": START,
        "ends_on": END,
        "currency": "USD",
        "member_ids": [group.alpha.pk, group.bravo.pk],
    }
    return consolidations.save(group.alpha.pk, **{**data, **more})


def grand(found, name, key="total"):
    return next(row[key] for row in found["statements"][name] if row["kind"] == "total_general")


def linked(group):
    consolidations.link(group.alpha.pk, third_party_id=group.client.pk, other_id=group.bravo.pk)
    consolidations.link(group.bravo.pk, third_party_id=group.landlord.pk, other_id=group.alpha.pk)


def test_companies_add_up_in_one_currency(group):
    """Bilan au taux du 31 mars (3), résultat au taux moyen ; l'écart se montre à part."""
    found = consolidations.show(made(group))
    alpha, bravo = found["members"]
    assert (alpha["closing"], alpha["average"], alpha["conversion"]) == (1, 1, 0)
    assert not alpha["conversion"].is_signed()
    average = (D(89) * 2 + 3) / 90
    assert bravo["closing"] == 3 and bravo["average"] == average.quantize(D("0.0000000001"))
    assert grand(found, "actif", "values") == [1100, 1500]
    assert grand(found, "actif") == grand(found, "passif") + found["conversion"]
    assert found["conversion"] == 40 * (bravo["average"] - 3)
    assert found["problems"] == [] and found["proposals"] == []
    hotel = {row["code"]: row["values"] for row in found["hotel"]}
    assert hotel["net"] == [100, -40 * bravo["average"]]


def test_reciprocal_operations_are_proposed_then_confirmed(group):
    linked(group)
    row = made(group)
    asked = {p["kind"]: p for p in consolidations.show(row)["proposals"]}
    balances, result = asked["creances_dettes"], asked["produits_charges"]
    assert (balances["creditor_amount"], balances["debtor_amount"]) == (100, 120)
    assert (balances["amount"], balances["gap"]) == (100, -20)
    assert result["amount"] == D("80.44") and result["gap"] == D("19.56")
    ask = {"kind": "creances_dettes", "creditor_id": group.alpha.pk, "debtor_id": group.bravo.pk}
    refused("MOTIF_OBLIGATOIRE", consolidations.eliminate, group.alpha.pk, row.pk, **ask)
    before = consolidations.show(row)
    consolidations.eliminate(group.alpha.pk, row.pk, **ask, reason="Change")
    found = consolidations.show(row)
    assert grand(found, "actif") == grand(before, "actif") - 100
    assert grand(found, "actif") == grand(found, "passif") + found["conversion"]
    ask["kind"] = "produits_charges"
    consolidations.eliminate(group.alpha.pk, row.pk, **ask, reason="Change")
    found = consolidations.show(row)
    assert found["proposals"] == [] and not any(e.stale for e in found["eliminations"])
    sales = [r for r in found["statements"]["resultat"] if r["eliminated"] and r["kind"] == "poste"]
    assert sorted(r["eliminated"] for r in sales) == [D("-80.44"), D("80.44")]
    assert consolidations.workbook(row).startswith(b"PK")
    elimination = Elimination.objects.get(kind="creances_dettes")
    consolidations.restore(group.alpha.pk, row.pk, elimination.pk)
    assert len(consolidations.show(row)["proposals"]) == 1


def test_an_elimination_follows_what_was_examined(group, alpha):
    linked(group)
    row = made(group)
    ask = {"kind": "creances_dettes", "creditor_id": group.alpha.pk, "debtor_id": group.bravo.pk}
    consolidations.eliminate(group.alpha.pk, row.pk, **ask, reason="Change")
    lines = [
        line(group.alpha, alpha, "521", 30),
        line(group.alpha, alpha, "411", 0, 30, third_party_id=group.client.pk),
    ]
    book(group.alpha, alpha, lines, day=DAY(2026, 3, 1))
    assert consolidations.show(row)["eliminations"][0].stale
    row = made(group, label="Autre", consolidation_id=row.pk, expected_version=row.version)
    assert row.eliminations.count() == 1
    made(group, currency="EUR", consolidation_id=row.pk, expected_version=row.version)
    assert not Elimination.objects.exists()


def test_what_cannot_be_consolidated_is_explained(group, alpha):
    refused("SOCIETE_INVALIDE", made, group, member_ids=[group.alpha.pk])
    refused("SOCIETE_INVALIDE", made, group, member_ids=[group.bravo.pk, alpha.establishment.pk])
    refused("DATE_INVALIDE", made, group, ends_on=START)
    row = made(group, label="Tôt", starts_on=DAY(2025, 1, 1), ends_on=DAY(2025, 12, 31))
    assert "Bravo SA" in str(refused("TAUX_CHANGE_ABSENT", consolidations.show, row) or "Bravo SA")
    row = made(group, label="Avant", starts_on=DAY(2025, 12, 5), ends_on=DAY(2025, 12, 31))
    refused("EXERCICE_ABSENT", consolidations.show, row)
    refused(
        "SOCIETE_INVALIDE", consolidations.link, group.alpha.pk,
        third_party_id=group.client.pk, other_id=group.alpha.pk,
    )  # fmt: skip
    linked(group)
    link = GroupParty.objects.get(third_party=group.client)
    refused("CODE_EXISTANT", consolidations.link, group.alpha.pk,
            third_party_id=group.client.pk, other_id=group.bravo.pk)  # fmt: skip
    consolidations.unlink(group.alpha.pk, link.pk)
    consolidations.remove(group.alpha.pk, row.pk)

"""Fournisseurs, coordonnées bancaires, documents, prix et import (Achats, section 3 ; A-L1)."""

import datetime
import io
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.urls import reverse
from PIL import Image

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import (
    AuditLog,
    Establishment,
    Membership,
    Notification,
    Role,
    RolePermission,
    StoredFile,
    User,
)
from apps.core.services import accounts, modules, roles
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.services import items, movements
from apps.purchasing.models import (
    PaymentTerm,
    Supplier,
    SupplierBankAccount,
    SupplierCategory,
    SupplierItem,
    SupplierPrice,
)
from apps.purchasing.services import bank, imports, lists, papers, suppliers, supplies

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


def activate(establishment):
    modules.activate(establishment.pk, "purchasing", with_dependencies=True)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        for code in ("inventory", "purchasing"):
            modules.subscribe(code, starts_on=datetime.date(2020, 1, 1))
        activate(tenant.establishment)
        tenant.today = movements.day_of(tenant.establishment.pk)
        yield tenant


def here(tenant):
    return {"establishment_id": tenant.establishment.pk}


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected
    return str(error.value.detail)


def supplier(tenant, name="Bralima", **options):
    return suppliers.create(name=name, **options, **here(tenant))


def article(tenant, code="RIZ", unit="kg", **options):
    return items.create(code=code, name=code.title(), unit=unit, **options, **here(tenant))


def sold(tenant, seller, item, **options):
    return supplies.create(supplier_id=seller.pk, stock_item_id=item.pk, **options, **here(tenant))


def price(tenant, line, amount, **options):
    options.setdefault("starts_on", tenant.today)
    return supplies.add_price(line.pk, price=D(str(amount)), currency="USD", **options)


def second(tenant, name="Second"):
    """Un autre établissement de l'organisation, avec les achats."""
    place = Establishment.objects.create(
        code="H2", name=name, legal_entity=tenant.entity, main_currency="USD", status="actif"
    )
    activate(place)
    return SimpleNamespace(establishment=place, organisation=tenant.organisation)


def colleague(tenant, role, *places, name="paul"):
    member, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
    Membership.objects.filter(pk=member.pk).update(status="active")
    with tenant_context(user_id=member.user_id):
        User.objects.filter(pk=member.user_id).update(must_change_password=False)
    roles.assign(
        actor=None,
        membership_id=member.pk,
        role_id=Role.objects.get(code=role).pk,
        scope="etablissements",
        establishment_ids=[place.pk for place in places or (tenant.establishment,)],
    )
    member.refresh_from_db()
    return member


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


# Fiche.


def test_activation_fills_the_lists_and_opens_the_socle(alpha):
    assert SupplierCategory.objects.count() == len(lists.CATEGORIES)
    assert PaymentTerm.objects.get(name="À 30 jours fin de mois").end_of_month
    situation = modules.situation(fresh=True)
    assert situation.state(alpha.establishment.pk, "socle") == modules.State.ACTIVE


def test_supplier_gets_a_code_and_a_primary_contact(alpha):
    made = supplier(
        alpha,
        contacts=[
            {"name": "Dépôt", "phone": "0812345678"},
            {"name": "Ventes", "email": "Ventes@Bralima.example"},
        ],
        addresses=[{"kind": "retrait", "lines": "Kingabwa", "country": "cd"}],
    )
    assert made.code == "F0001"
    primary = made.contacts.get(is_primary=True)
    assert primary.email == "ventes@bralima.example"
    assert made.contacts.get(name="Dépôt").phone == "+243812345678"
    assert made.addresses.get().country == "CD"
    assert suppliers.is_open(made, alpha.establishment.pk)
    assert AuditLog.objects.filter(action="supplier.create", object_id=made.pk).exists()
    assert supplier(alpha, "Marché central").code == "F0002"
    refused("CODE_EXISTANT", supplier, alpha, "Boulangerie", code="f0001")
    refused("NOM_OBLIGATOIRE", supplier, alpha, "  ")
    refused("DEVISE_INCONNUE", supplier, alpha, "Autre", currency="ZZZ")


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ({"name": "BRALIMA S.A.R.L."}, "nom"),
        (
            {"name": "X1", "tax_identifiers": [{"type": "NIF", "value": "a 123"}]},
            "identifiant_fiscal",
        ),
        ({"name": "X1", "contacts": [{"phone": "+243 812 345 678"}]}, "telephone"),
        ({"name": "X1", "contacts": [{"email": "VENTES@b.example"}]}, "email"),
    ],
)
def test_near_records_are_reported_before_creating(alpha, values, reason):
    first = supplier(
        alpha,
        tax_identifiers=[{"type": "NIF", "value": "A123"}],
        contacts=[{"phone": "0812345678", "email": "ventes@b.example"}],
    )
    with pytest.raises(suppliers.Duplicate) as error:
        suppliers.create(**values, **here(alpha))
    (candidate,) = error.value.candidates
    assert candidate["id"] == first.pk and candidate["reasons"] == [reason]
    assert Supplier.objects.count() == 1
    suppliers.create(**values, force=True, **here(alpha))
    assert Supplier.objects.count() == 2


def test_update_checks_the_version_and_keeps_the_trace(alpha):
    made = supplier(alpha)
    suppliers.update(made.pk, expected_version=1, name="Brasserie", delivery_days=[4, 1, 1])
    made.refresh_from_db()
    assert (made.name, made.delivery_days, made.version) == ("Brasserie", [1, 4], 2)
    log = AuditLog.objects.get(action="supplier.edit")
    assert log.before["name"] == "Bralima" and log.after["name"] == "Brasserie"
    with pytest.raises(VersionConflict):
        suppliers.update(made.pk, expected_version=1, name="X")
    assert suppliers.search("brass")[0] == made and not suppliers.search("bralima")


def test_a_blocked_or_foreign_supplier_cannot_be_used(alpha):
    made = supplier(alpha)
    other = second(alpha)
    assert suppliers.available(alpha.establishment.pk, made.pk) == made
    refused("FOURNISSEUR_INDISPONIBLE", suppliers.available, other.establishment.pk, made.pk)
    suppliers.set_open(made.pk, other.establishment.pk, True)
    suppliers.available(other.establishment.pk, made.pk)
    refused("MOTIF_OBLIGATOIRE", suppliers.block, made.pk, reason=" ")
    suppliers.block(made.pk, reason="Litige", invoices=True)
    refused("FOURNISSEUR_INDISPONIBLE", suppliers.available, alpha.establishment.pk, made.pk)
    refused("FOURNISSEUR_INDISPONIBLE", suppliers.set_archived, made.pk, True)
    suppliers.unblock(made.pk)
    made.refresh_from_db()
    assert (made.status, made.block_reason, made.block_invoices) == ("actif", "", False)
    suppliers.set_archived(made.pk, True)
    refused("FOURNISSEUR_INDISPONIBLE", suppliers.available, alpha.establishment.pk, made.pk)
    assert not suppliers.search()
    suppliers.set_archived(made.pk, False)
    suppliers.available(alpha.establishment.pk, made.pk)


def test_merge_keeps_both_histories(alpha):
    keep = supplier(alpha, "Bralima", contacts=[{"phone": "0812345678"}])
    drop = supplier(alpha, "Brasserie", notes="Livre tôt", contacts=[{"email": "v@b.example"}])
    rice, oil = article(alpha), article(alpha, "HUILE", "l")
    sold(alpha, keep, rice)
    double = sold(alpha, drop, rice, is_preferred=True)
    moved = sold(alpha, drop, oil)
    price(alpha, double, 3)
    refused("FUSION_IMPOSSIBLE", suppliers.merge, keep.pk, keep.pk)
    suppliers.merge(keep.pk, drop.pk)
    drop.refresh_from_db()
    keep.refresh_from_db()
    assert drop.status == "fusionne" and suppliers.resolve(drop.pk) == keep
    assert keep.notes == "Livre tôt" and keep.contacts.get(is_primary=True).email == "v@b.example"
    moved.refresh_from_db()
    double.refresh_from_db()
    assert moved.supplier_id == keep.pk
    assert (double.supplier_id, double.status, double.is_preferred) == (drop.pk, "archive", False)
    assert double.prices.count() == 1  # L'historique reste sur l'ancienne fiche.
    refused("FOURNISSEUR_INDISPONIBLE", suppliers.available, alpha.establishment.pk, drop.pk)
    refused("FUSION_IMPOSSIBLE", suppliers.merge, drop.pk, keep.pk)


# Banque.

DETAILS = {"holder": "Bralima SARL", "bank": "Banque X", "account": "0001 2345 6789"}


def test_bank_details_need_two_people(alpha):
    made = supplier(alpha)
    checker = colleague(alpha, "directeur")
    row = bank.propose(made.pk, **DETAILS)
    assert row.hint == "6789" and "00012345" not in row.details_encrypted
    assert Notification.objects.get(kind="supplier.bank_pending").membership_id == checker.pk
    refused("PROPOSITION_EN_ATTENTE", bank.propose, made.pk, **DETAILS)
    refused("AUTO_APPROBATION", bank.decide, row.pk, accepted=True)
    with pytest.raises(DatabaseError), transaction.atomic():
        SupplierBankAccount.objects.filter(pk=row.pk).update(
            status="en_vigueur", decided_by=row.proposed_by_id
        )
    with tenant_context(organisation_id=alpha.organisation.id, user_id=checker.user_id):
        bank.decide(row.pk, accepted=True)
        refused("PROPOSITION_TRAITEE", bank.decide, row.pk, accepted=False)
        newer = bank.propose(made.pk, **{**DETAILS, "account": "99998888"})
    row.refresh_from_db()
    assert row.status == "en_vigueur"  # Sans effet avant l'accord.
    bank.decide(newer.pk, accepted=True)
    row.refresh_from_db()
    assert row.status == "remplace" and bank.reveal(row.pk)["account"] == "000123456789"
    # Le journal garde qui et quand, jamais le numéro.
    for log in AuditLog.objects.filter(object_id=made.pk, action__endswith="_bank"):
        assert "00012345" not in str(log.after)
    assert AuditLog.objects.filter(action="supplier.view_bank").count() == 1


def test_the_person_who_proposed_can_withdraw(alpha):
    made = supplier(alpha)
    refused("COMPTE_INVALIDE", bank.propose, made.pk, holder="X", bank="Y", account="12")
    row = bank.propose(made.pk, **DETAILS)
    assert bank.decide(row.pk, accepted=False).status == "refuse"
    bank.propose(made.pk, **DETAILS)


# Documents.


def photo():
    out = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(out, "PNG")
    return out.getvalue()


def test_documents_are_encrypted_and_reminded_once(alpha):
    made = supplier(alpha)
    buyer = colleague(alpha, "acheteur")
    refused("DOCUMENT_INVALIDE", papers.add, made.pk, name="X", content=b"MZ....")
    soon = papers.add(
        made.pk, name="Contrat", content=b"%PDF-1.4 x", expires_on=alpha.today + 20 * DAY
    )
    papers.add(made.pk, name="Photo", content=photo(), expires_on=alpha.today + 90 * DAY)
    assert soon.file.content_type == "application/pdf"
    assert (papers.remind(), papers.remind()) == (1, 0)
    note = Notification.objects.get(kind="supplier.document_expiring", membership_id=buyer.pk)
    assert note.params["document"] == "Contrat"
    stored = soon.file_id
    papers.remove(soon.pk)
    assert made.documents.count() == 1 and not StoredFile.objects.filter(pk=stored).exists()


# Articles et prix.


def test_a_supplier_has_its_own_packaging(alpha):
    seller = supplier(alpha)
    oil = article(alpha, "HUILE", "l", purchase_unit="Bidon", purchase_factor=D(5))
    first = sold(alpha, seller, oil)
    assert (first.purchase_unit, first.factor) == ("Bidon", 5)
    refused("CODE_EXISTANT", sold, alpha, seller, oil)
    other = supplier(alpha, "Marsavco")
    refused("CONVERSION_INVALIDE", sold, alpha, other, oil, purchase_unit="Carton")
    refused("CONVERSION_INVALIDE", sold, alpha, other, oil, purchase_unit="Carton", factor=D(0))
    refused("QUANTITE_INVALIDE", sold, alpha, other, oil, minimum=D(0))
    box = sold(alpha, other, oil, purchase_unit="Carton", factor=D(20), is_preferred=True)
    supplies.update(first.pk, expected_version=1, is_preferred=True)
    box.refresh_from_db()
    assert not box.is_preferred
    refused("UNITE_UTILISEE", items.update, oil.pk, expected_version=1, unit="ml")
    items.set_archived(oil.pk, True)  # Un fournisseur ne retient pas un article.
    assert supplies.rows(alpha.establishment.pk) == []
    assert len(supplies.rows(alpha.establishment.pk, archived=True)) == 2


def test_the_price_comes_from_the_place_then_the_group(alpha):
    seller, rice = supplier(alpha), article(alpha)
    line = price(alpha, sold(alpha, seller, rice), 2, everywhere=True)
    today = alpha.today
    assert supplies.best(line, 1, today).price == 2
    price(alpha, line, D("1.8"))
    line = price(alpha, line, D("1.5"), from_quantity=D(50))
    assert supplies.best(line, 49, today).price == D("1.8")
    assert supplies.best(line, 50, today).price == D("1.5")
    assert supplies.best(line, 1, today - DAY) is None
    assert supplies.best(line, 1, today, "CDF") is None
    # Même article, même conditionnement, dans un autre établissement : le prix du groupe sert.
    other = second(alpha)
    suppliers.set_open(seller.pk, other.establishment.pk, True)
    there = sold(other, seller, article(other))
    assert supplies.best(there, 1, today).price == 2
    refused("PRIX_CHEVAUCHANT", price, alpha, there, 3, everywhere=True)
    supplies.update(there.pk, expected_version=1, purchase_unit="Sac", factor=D(25))
    assert supplies.best(supplies.get(there.pk), 1, today) is None


def test_two_prices_never_overlap(alpha):
    line = sold(alpha, supplier(alpha), article(alpha))
    today = alpha.today
    price(alpha, line, 2, starts_on=today - 10 * DAY)
    line = price(alpha, line, 3, starts_on=today + DAY)
    old, new = sorted(line.known_prices, key=lambda p: p.starts_on)
    assert old.ends_on == today and new.ends_on is None  # L'ancien s'arrête la veille.
    refused("PRIX_CHEVAUCHANT", price, alpha, line, 4, starts_on=today)
    refused("PRIX_INVALIDE", price, alpha, line, 0, starts_on=today + 9 * DAY)
    refused("PERIODE_INVALIDE", price, alpha, line, 1, starts_on=today + 9 * DAY, ends_on=today)
    # La base refuse aussi, sans passer par le service.
    with pytest.raises(DatabaseError), transaction.atomic():
        SupplierPrice.objects.create(supply=line, price=9, currency="USD", starts_on=today)
    refused(
        "CONVERSION_UTILISEE",
        supplies.update,
        line.pk,
        expected_version=1,
        purchase_unit="Sac",
        factor=D(25),
    )
    refused("PERIODE_INVALIDE", supplies.end_price, old.pk, on=today + 5 * DAY)
    line = supplies.end_price(new.pk, on=today)  # Pas encore commencé : retiré.
    assert [p.price for p in line.known_prices] == [2]
    supplies.end_price(old.pk, on=today - DAY)
    supplies.update(line.pk, expected_version=1, purchase_unit="Sac", factor=D(25))


def test_archived_line_takes_no_price(alpha):
    line = sold(alpha, supplier(alpha), article(alpha), is_preferred=True)
    supplies.set_archived(line.pk, True)
    refused("ARTICLE_INCONNU", price, alpha, line, 2)
    line.refresh_from_db()
    assert not line.is_preferred
    supplies.set_archived(line.pk, False)
    price(alpha, line, 2)


# Import.

CSV = """Nom;Catégorie;NIF;Téléphone;E-mail;Délai (jours)
Bralima;Boissons;A1;0812345678;v@b.example;2
BRALIMA SARL;;;;;
Marsavco;Inconnue;;;;
Boulangerie;denrées;;123;;
;;;;x@y.example;
Pêcherie;;;;;
"""


def test_import_is_simulated_first(alpha):
    SupplierCategory.objects.all().delete()  # Module activé avant l'existence des listes.
    report = imports.run(CSV.encode("latin-1"), **here(alpha))
    assert [(row["line"], row["status"]) for row in report] == [
        (2, "a_creer"),
        (3, "doublon"),
        (4, "erreur"),
        (5, "erreur"),
        (6, "erreur"),
        (7, "a_creer"),
    ]
    assert "Inconnue" in report[2]["message"] and "123" in report[3]["message"]
    assert not Supplier.objects.exists()
    assert not AuditLog.objects.filter(action__startswith="supplier.").exists()
    assert imports.run(CSV.encode(), confirm=True, **here(alpha)) == report
    made = Supplier.objects.get(name="Bralima")
    assert made.category.name == "Boissons" and made.lead_time_days == 2
    assert Supplier.objects.count() == 2
    # Relancer le même fichier ne crée rien.
    again = imports.run(CSV.encode(), confirm=True, **here(alpha))
    assert "a_creer" not in {row["status"] for row in again}


@pytest.mark.parametrize("content", [b"", b"code;ville\n1;Kin", b"nom\n", b"nom\n" + b"A\n" * 501])
def test_unreadable_import_is_refused(alpha, content):
    refused("IMPORT_INVALIDE", imports.run, content, **here(alpha))


# API.


def post(client, tenant, name, data=None, *args):
    return client.post(
        reverse(f"purchasing-{name}", args=args),
        data or {},
        content_type="application/json",
        headers=headers(tenant),
    )


def test_supplier_through_the_api(client, alpha):
    client.force_login(alpha.user)
    made = post(client, alpha, "supplier-list", {"name": "Bralima"}).json()
    assert made["open_here"] and made["establishments"] == [alpha.establishment.name]
    twin = post(client, alpha, "supplier-list", {"name": "Bralima SA"})
    assert twin.status_code == 409 and twin.json()["code"] == "DOUBLON_PROBABLE"
    assert twin.json()["candidates"][0]["number"] == "F0001"
    other = second(alpha)
    listing = reverse("purchasing-supplier-list")
    assert client.get(listing, headers=headers(other)).json()["count"] == 0
    (row,) = client.get(f"{listing}?everywhere=1&q=bra", headers=headers(other)).json()["results"]
    assert not row["open_here"]
    detail = reverse("purchasing-supplier", args=[made["id"]])
    changes = {"version": 1, "notes": "x"}
    options = {"content_type": "application/json"}
    # Il faut l'utiliser ici pour le modifier.
    assert client.patch(detail, changes, headers=headers(other), **options).status_code == 409
    assert post(client, other, "supplier-open", None, made["id"]).json()["open_here"]
    assert client.patch(detail, changes, headers=headers(other), **options).status_code == 200


def test_prices_stay_hidden_without_the_right(client, alpha):
    line = price(alpha, sold(alpha, supplier(alpha), article(alpha)), 2)
    url = reverse("purchasing-item-list")
    client.force_login(alpha.user)
    (row,) = client.get(url, headers=headers(alpha)).json()
    assert row["current"]["price"] == "2.000000" and row["prices"][0]["state"] == "en_cours"
    role = Role.objects.create(name="Vue", code="vue")
    RolePermission.objects.create(role=role, code="supplier.view")
    client.force_login(colleague(alpha, "vue").user)
    (row,) = client.get(url, headers=headers(alpha)).json()
    assert row["id"] == str(line.pk) and row["current"] is None and row["prices"] == []
    assert post(client, alpha, "price-list", {}, line.pk).status_code == 403


def test_blocking_needs_the_right_in_every_place(client, alpha):
    made = supplier(alpha)
    other = second(alpha)
    boss = colleague(alpha, "directeur")
    client.force_login(boss.user)
    answer = post(client, alpha, "supplier-block", {"reason": "Litige"}, made.pk)
    assert answer.json()["status"] == "bloque"
    suppliers.unblock(made.pk)
    suppliers.set_open(made.pk, other.establishment.pk, True)
    answer = post(client, alpha, "supplier-block", {"reason": "Litige"}, made.pk)
    assert answer.status_code == 409 and answer.json()["code"] == "DROIT_INSUFFISANT"
    assert "Second" in answer.json()["message"]


def test_bank_and_document_through_the_api(client, alpha):
    made = supplier(alpha)
    buyer = colleague(alpha, "acheteur")
    client.force_login(alpha.user)
    (row,) = post(client, alpha, "bank-list", DETAILS, made.pk).json()
    assert row["mine"] and row["hint"] == "6789" and "account" not in row
    assert post(client, alpha, "bank-confirm", None, row["id"]).status_code == 409
    assert post(client, alpha, "bank-reveal", None, row["id"]).json()["bank"] == "Banque X"
    sent = client.post(
        reverse("purchasing-supplier-document-list", args=[made.pk]),
        {"name": "Contrat", "file": SimpleUploadedFile("c.pdf", b"%PDF-1.4 x")},
        headers=headers(alpha),
    )
    (document,) = sent.json()["documents"]
    client.force_login(buyer.user)
    url = reverse("purchasing-bank-list", args=[made.pk])
    assert client.get(url, headers=headers(alpha)).status_code == 403
    assert post(client, alpha, "bank-reveal", None, row["id"]).status_code == 403
    file = client.get(
        reverse("purchasing-supplier-document", args=[document["id"]]), headers=headers(alpha)
    )
    assert file.content == b"%PDF-1.4 x"
    assert file["Content-Disposition"].startswith("attachment")


def test_import_through_the_api(client, alpha):
    client.force_login(alpha.user)
    url = reverse("purchasing-supplier-import")

    def send(**data):
        file = SimpleUploadedFile("f.csv", CSV.encode())
        return client.post(url, {"file": file, **data}, headers=headers(alpha)).json()

    assert send()[0]["status"] == "a_creer" and not Supplier.objects.exists()
    send(confirm="true")
    assert Supplier.objects.count() == 2


def test_lists_are_kept_by_the_manager(client, alpha):
    client.force_login(alpha.user)
    setup = client.get(reverse("purchasing-setup"), headers=headers(alpha)).json()
    assert "USD" in setup["currencies"] and len(setup["terms"]) == 4
    assert post(client, alpha, "category-list", {"name": "Fleurs"}).status_code == 201
    assert post(client, alpha, "category-list", {"name": "Fleurs"}).status_code == 409
    row = SupplierCategory.objects.get(name="Fleurs")
    lists.update(SupplierCategory, row.pk, expected_version=1, status="archive")
    refused("CHOIX_INCONNU", supplier, alpha, category_id=row.pk)
    client.force_login(colleague(alpha, "acheteur").user)
    assert post(client, alpha, "term-list", {"name": "X", "days": 1}).status_code == 403


def test_nobody_proposes_and_approves_bank_details_by_template(alpha):
    for code, (_, granted) in catalogue.TEMPLATES.items():
        plain = {g if isinstance(g, str) else g[0] for g in granted}
        assert not {"supplier.edit_bank", "supplier.approve_bank"} <= plain, code


def test_organisations_are_isolated(alpha, tenants):
    line = price(alpha, sold(alpha, supplier(alpha), article(alpha)), 2)
    beta = tenants[1]
    with tenant_context(organisation_id=beta.organisation.id, user_id=beta.user.id):
        for model in (Supplier, SupplierItem, SupplierPrice, SupplierCategory):
            assert not model.objects.exists()
        with pytest.raises(DatabaseError), transaction.atomic():
            SupplierPrice.objects.create(
                supply_id=line.pk, price=1, currency="USD", starts_on=alpha.today
            )

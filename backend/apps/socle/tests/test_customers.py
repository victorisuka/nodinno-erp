"""Clients du Socle partagé (spécifications du Socle, section 3, lot L1)."""

import ast
import pathlib
from datetime import date

import pytest

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Membership, Role, User
from apps.core.services import accounts, modules, roles
from apps.socle.models import Customer, CustomerContact, CustomerIdentityDocument
from apps.socle.services import customers

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def person(**fields):
    defaults = {"kind": "personne", "first_name": "Jean", "last_name": "Mukendi"}
    return customers.create(**{**defaults, **fields})


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


# Fiche (3.1, RG-CLI-01 à 03).


def test_numbers_are_sequential_and_never_reused(alpha):
    first, second = person(), person(first_name="Marie", force=True)
    assert int(second.number[1:]) == int(first.number[1:]) + 1
    customers.set_archived(second.pk, True)
    assert int(person(first_name="Paul").number[1:]) == int(second.number[1:]) + 1


def test_a_name_is_required(alpha):
    refused("NOM_OBLIGATOIRE", customers.create, kind="personne")
    refused("NOM_OBLIGATOIRE", customers.create, kind="societe", first_name="X")
    assert customers.create(kind="societe", company_name="Kivu Tours").display_name == "Kivu Tours"


def test_contacts_are_normalised(alpha):
    customer = person(
        contacts=[
            {"channel": "telephone", "value": "081 234 5678"},
            {"channel": "email", "value": "Jean.Mukendi@Example.TEST"},
        ]
    )
    values = {c.channel: c.value for c in CustomerContact.objects.filter(customer=customer)}
    assert values == {"telephone": "+243812345678", "email": "jean.mukendi@example.test"}
    assert all(c.is_primary for c in CustomerContact.objects.filter(customer=customer))
    refused("TELEPHONE_INVALIDE", person, contacts=[{"channel": "telephone", "value": "12"}])
    refused("EMAIL_INVALIDE", person, contacts=[{"channel": "email", "value": "pas-un-mail"}])


def test_billing_address_needs_a_country(alpha):
    address = {"kind": "facturation", "lines": "Avenue du Commerce 12", "city": "Goma"}
    refused("PAYS_OBLIGATOIRE", person, addresses=[address])
    assert person(addresses=[{**address, "country": "cd"}]).addresses.get().country == "CD"


def test_employee_is_attached_to_a_company(alpha):
    company = customers.create(kind="societe", company_name="Kivu Tours")
    employee = person(company_id=company.pk)
    assert employee.company_id == company.pk
    with pytest.raises(Refused):
        person(first_name="Ana", company_id=employee.pk)


# Recherche et doublons (3.2, RG-CLI-10).


def test_search_ignores_accents_case_and_spaces(alpha):
    customer = person(first_name="Hélène", last_name="N'Kosi Ébodé")
    for query in ("helene", "NKOSI", "ebode", "Hélène N'Kosi", customer.number):
        assert customer in customers.search(query), query


def test_search_by_phone_email_and_document(alpha):
    customer = person(contacts=[{"channel": "telephone", "value": "+243 81 234 5678"}])
    customers.update_sensitive(
        customer.pk, documents=[{"doc_type": "passeport", "number": "OP 1234567"}]
    )
    assert customer in customers.search("0812345678")
    assert customer in customers.search("op1234567")
    assert not CustomerIdentityDocument.objects.filter(number_hash__contains="1234567").exists()


def test_archived_customers_leave_the_search(alpha):
    customer = person()
    customers.set_archived(customer.pk, True)
    assert customer not in customers.search("mukendi")
    assert customer in customers.search("mukendi", include_archived=True)
    customers.set_archived(customer.pk, False)
    assert customer in customers.search("mukendi")


def test_probable_duplicates_are_proposed(alpha):
    first = person(contacts=[{"channel": "email", "value": "jean@example.test"}])
    with pytest.raises(customers.Duplicate) as error:
        person(first_name="J.", contacts=[{"channel": "email", "value": "JEAN@example.test"}])
    assert error.value.candidates[0]["id"] == first.pk
    assert error.value.candidates[0]["reasons"] == ["email"]
    forced = person(
        first_name="J.", contacts=[{"channel": "email", "value": "jean@example.test"}], force=True
    )
    assert forced.pk != first.pk


def test_same_identity_document_is_a_warning(alpha):
    first = person()
    customers.update_sensitive(first.pk, documents=[{"doc_type": "cni", "number": "A-001"}])
    second = person(first_name="Autre", last_name="Nom")
    with pytest.raises(customers.Duplicate):
        customers.update_sensitive(second.pk, documents=[{"doc_type": "cni", "number": "a001"}])
    customers.update_sensitive(
        second.pk, documents=[{"doc_type": "cni", "number": "a001"}], force=True
    )


def test_same_name_and_birth_date_is_a_duplicate(alpha):
    first = person()
    customers.update_sensitive(first.pk, birth_date=date(1990, 5, 1))
    second = person(force=True)
    with pytest.raises(customers.Duplicate):
        customers.update_sensitive(second.pk, birth_date=date(1990, 5, 1))


def test_modules_find_or_create_by_phone(alpha):
    created, is_new = customers.find_or_create(name="Kahindo", phone="0991234567")
    found, again = customers.find_or_create(name="Autre nom", phone="+243 99 123 4567")
    assert (is_new, again, found.pk) == (True, False, created.pk)


# Données sensibles et anonymisation (EF-SOC-03, RG-CLI-09).


def test_sensitive_data_is_encrypted_and_its_reading_audited(alpha):
    customer = person()
    customers.update_sensitive(
        customer.pk,
        birth_date=date(1985, 2, 3),
        nationality="cd",
        documents=[{"doc_type": "passeport", "number": "OP7654321"}],
    )
    stored = CustomerIdentityDocument.objects.get(customer=customer)
    assert "OP7654321" not in stored.number_encrypted
    data = customers.read_sensitive(customer.pk)
    assert (data["nationality"], data["documents"][0]["number"]) == ("CD", "OP7654321")
    log = AuditLog.objects.get(action="customer.sensitive_view")
    assert "OP7654321" not in str(log.after)


def test_anonymisation_is_irreversible(alpha):
    customer = person(contacts=[{"channel": "email", "value": "a@b.test"}])
    customers.update_sensitive(customer.pk, documents=[{"doc_type": "cni", "number": "Z9"}])
    customers.anonymise(customer.pk)
    customer.refresh_from_db()
    assert (customer.display_name, customer.status) == ("Client anonymisé", "anonymise")
    assert not customer.contacts.exists() and not customer.documents.exists()
    assert customer not in customers.search("mukendi")
    refused("CLIENT_INACTIF", customers.update, customer.pk, expected_version=customer.version)


def test_anonymisation_waits_for_blockers(alpha, monkeypatch):
    customer = person()
    monkeypatch.setattr(customers, "ANONYMISATION_BLOCKERS", [lambda c: ["solde dû"]])
    refused("ANONYMISATION_BLOQUEE", customers.anonymise, customer.pk)


# Client de passage (RG-CLI-07).


def test_walk_in_customer_is_one_per_establishment(alpha):
    first = customers.walk_in(alpha.establishment.pk)
    assert customers.walk_in(alpha.establishment.pk).pk == first.pk
    with pytest.raises(Refused):
        customers.update_sensitive(first.pk, birth_date=date(2000, 1, 1))
    with pytest.raises(Refused):
        customers.update(first.pk, expected_version=first.version, credit_limit=100)
    with pytest.raises(Refused):
        customers.anonymise(first.pk)
    assert customers.find_duplicates(phones=[], emails=[]) == []


def test_version_conflicts_are_refused(alpha):
    from apps.core.services.legal_entities import VersionConflict

    customer = person()
    customers.update(customer.pk, expected_version=1, notes="Préfère le 3e étage")
    with pytest.raises(VersionConflict):
        customers.update(customer.pk, expected_version=1, notes="x")


# Rôles et accès (13.1).


def test_role_templates_grant_customer_permissions(alpha):
    granted = roles.rights.role_permissions(Role.objects.get(code="receptionniste"))
    assert {"customer.view", "customer.create", "customer.sensitive"} <= set(granted)
    assert "customer.merge" not in granted
    assert "customer.view" in roles.rights.role_permissions(Role.objects.get(code="comptable"))


def test_unmodified_template_roles_are_refreshed(alpha):
    role = Role.objects.get(code="technicien")
    Role.objects.filter(code__in=["receptionniste", "technicien"]).update(template_version=1)
    Role.objects.filter(code="technicien").update(is_modified=True)
    reception = Role.objects.get(code="receptionniste")
    reception.permissions.filter(code__startswith="customer.").delete()
    assert roles.refresh_templates() == ["receptionniste"]
    assert "customer.create" in roles.rights.role_permissions(reception)
    role.refresh_from_db()
    assert role.template_version == 1  # Modifié par le client : jamais touché.
    assert catalogue.TEMPLATE_VERSION == 42


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


def test_api_create_shows_duplicates_then_creates(client, alpha):
    client.force_login(alpha.user)
    body = {
        "kind": "personne",
        "first_name": "Ana",
        "contacts": [{"channel": "email", "value": "client@alpha.test"}],
    }
    response = client.post(
        "/api/v1/socle/customers", body, content_type="application/json", headers=headers(alpha)
    )
    assert response.status_code == 409
    assert response.json()["code"] == "DOUBLON_PROBABLE"
    assert response.json()["candidates"][0]["id"] == str(alpha.customer.pk)
    response = client.post(
        "/api/v1/socle/customers",
        {**body, "force": True},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert response.status_code == 201
    assert response.json()["number"].startswith("C")


def test_api_masks_sensitive_data_without_the_permission(client, alpha):
    membership, _ = accounts.create_local_account(username="srv", first_name="S", last_name="V")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="serveur").pk,
        scope="etablissements",
        establishment_ids=[alpha.establishment.pk],
    )
    User.objects.filter(pk=membership.user_id).update(must_change_password=False)
    client.force_login(User.objects.get(pk=membership.user_id))
    path = f"/api/v1/socle/customers/{alpha.customer.pk}"
    detail = client.get(path, headers=headers(alpha)).json()
    assert "birth_date" not in detail and detail["has_sensitive"] is False
    assert client.get(f"{path}/sensitive", headers=headers(alpha)).status_code == 403


def test_socle_follows_its_billing_modules(client, alpha):
    client.force_login(alpha.user)
    modules.read_only(alpha.establishment.pk, "pms")
    assert client.get("/api/v1/socle/customers", headers=headers(alpha)).status_code == 200
    created = client.post(
        "/api/v1/socle/customers",
        {"kind": "personne", "last_name": "X"},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert created.json()["code"] == "MODULE_LECTURE_SEULE"
    modules.deactivate(alpha.establishment.pk, "pms")
    response = client.get("/api/v1/socle/customers", headers=headers(alpha))
    assert response.json()["code"] == "MODULE_INACTIF"


def test_core_never_imports_the_socle():
    """Le CORE ne dépend d'aucun module (spécifications CORE, 2.4)."""
    core = pathlib.Path(__file__).resolve().parents[2] / "core"
    for path in core.rglob("*.py"):
        if "tests" in path.parts:
            continue  # Les tests du CORE vérifient l'intégration avec les modules.
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            assert not any(n.startswith(("apps.socle", "apps.pms")) for n in names), path
    assert Customer.Status.ACTIVE == "actif"


def test_new_templates_join_existing_organisations(alpha):
    """Un rôle modèle ajouté au catalogue est créé ; un code déjà pris n'est pas touché."""
    Role.objects.filter(code="gouvernante").update(code="gouvernante_client", template_code="")
    maid = Role.objects.get(code="femme_de_chambre")
    maid.permissions.all().delete()
    maid.delete()
    added = roles.refresh_templates()
    assert set(added) == {"gouvernante", "femme_de_chambre"}
    granted = roles.rights.role_permissions(Role.objects.get(code="femme_de_chambre"))
    assert "housekeeping.execute" in granted and "folio.view" not in granted
    assert roles.refresh_templates() == []


def test_anonymisation_reaches_the_merged_records(alpha):
    names = ("Awa", "Awa Marie", "A. Marie")
    first, second, last = (
        customers.create(kind="personne", first_name=name, last_name="Diallo", notes="VIP")
        for name in names
    )
    customers.merge(second.pk, first.pk)
    customers.merge(last.pk, second.pk)
    customers.anonymise(last.pk)
    for row in Customer.objects.filter(pk__in=[first.pk, second.pk, last.pk]):
        assert (row.display_name, row.notes, row.search_text) == ("Client anonymisé", "", "")
    first.refresh_from_db()
    assert first.status == "fusionne"
    assert customers.resolve(first.pk) == last

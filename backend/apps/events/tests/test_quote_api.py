"""Routes du devis : droits, coûts cachés, fichiers (sections 14.1 et 16)."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.services import modules, rights, roles
from apps.events.services import quotes
from apps.socle.models import SalesFamily
from apps.socle.services import taxes

from .test_api import api  # noqa: F401 (fixture)
from .test_quotes import TERMS, line, picture, sale, write  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


def row(**values):
    return {
        "family": "materiel",
        "label": "Sono",
        "quantity": "1",
        "unit_price": "300",
        "sales_family": "services",
        **values,
    }


@pytest.fixture
def people(house):
    if not SalesFamily.objects.filter(code="services").exists():
        taxes.add_family(code="services", name="Services")
    house.boss = house.person("max", "directeur")
    # Un rôle de réglage : l'administrateur, lui, a besoin d'une double authentification.
    setup = roles.create_role(
        actor=None, name="Réglages", permissions={"event_config.manage": None, "event.view": None}
    )
    house.admin = house.person("ada")
    roles.assign(
        actor=None,
        membership_id=house.admin.pk,
        role_id=setup.pk,
        scope="organisation",
        establishment_ids=[],
    )
    house.waiter = house.person("sam", "serveur")
    return house


def terms():
    return {
        **TERMS,
        "schedule": [{"percent": "40", "moment": "signature"}],
        "cancellation": [
            {"from_days": 30, "kind": "acompte"},
            {"from_days": 0, "kind": "pourcentage", "percent": "100"},
        ],
    }


def test_de_la_prestation_au_contrat(people, api):  # noqa: F811
    house, booking = people, people.ask(people.slot(people.a))
    seller = api(house.seller)
    assert seller("post", "service-list", body=row(cost="120")).status_code == 403
    admin = api(house.admin)
    offers = admin("post", "service-list", body=row(cost="120")).json()
    (service,) = offers["services"]
    assert service["cost"] == "120.00"
    package = {"name": "Pack", "lines": [{"service_id": service["id"], "quantity": "2"}]}
    assert admin("post", "package-list", body=package).status_code == 201
    assert admin("post", "terms-list", body=terms()).status_code == 201

    seller = api(house.seller)
    shown = seller("get", "offers").json()
    assert (
        shown["services"][0]["cost"] is None and shown["packages"][0]["lines"][0]["quantity"] == "2"
    )
    quote = seller("post", "booking-quotes", booking.pk).json()
    assert quote["terms_name"] == "Mariages" and quote["guests"] == 80
    body = {
        "version": quote["version"],
        "guests": 80,
        "terms_id": quote["terms_id"],
        "lines": [
            row(service_id=service["id"]),
            row(label="Orchestre", family="prestataire", unit_price="800", cost="500"),
        ],
    }
    quote = seller("patch", "quote", quote["id"], body=body).json()
    assert [x["cost"] for x in quote["lines"]] == [None, "500.00"] and quote["margin"] is None
    assert quote["total"] == "1276.00" and not quote["needs_approval"]
    boss = api(house.boss)
    found = boss("get", "quote", quote["id"]).json()
    assert found["margin"] == {
        "cost": "620.00",
        "margin": "480.00",
        "percent": "43.6",
        "unknown": 0,
    }
    seller = api(house.seller)
    assert seller("get", "quote-document", quote["id"]).content.startswith(b"%PDF")
    assert seller("get", "quote-contract", quote["id"]).status_code == 204
    sent = seller(
        "post",
        "quote-send",
        quote["id"],
        body={"version": quote["version"], "channel": "main_propre"},
    ).json()
    assert sent["status"] == "envoye" and sent["sendings"][0]["sent_by"] == "lise T"
    form = {
        "version": sent["version"],
        "kind": "signature",
        "name": "Aline",
        "file": SimpleUploadedFile("s.png", picture()),
    }
    done = seller("post", "quote-accept", quote["id"], body=form, raw=True).json()
    assert done["status"] == "accepte" and done["has_contract"] and done["has_agreement"]
    assert seller("get", "quote-contract", quote["id"]).content.startswith(b"%PDF")
    assert seller("get", "quote-agreement", quote["id"])["Content-Type"] == "image/jpeg"
    detail = seller("get", "booking", booking.pk).json()
    assert [(q["number"], q["status"]) for q in detail["quotes"]] == [(1, "accepte")]
    again = seller("post", "quote-revise", quote["id"]).json()
    assert again["number"] == 2 and again["changes"] == []
    answer = seller("delete", "quote", again["id"], version=again["version"])
    assert answer.status_code == 204


def test_droits_du_devis(people, api):  # noqa: F811
    booking = people.ask(people.slot(people.a))
    quote = quotes.create(booking.pk)
    waiter = api(people.waiter)
    for method, name, pk in (
        ("get", "quote", quote.pk),
        ("post", "booking-quotes", booking.pk),
        ("post", "quote-send", quote.pk),
        ("get", "quote-document", quote.pk),
        ("get", "quote-agreement", quote.pk),
        ("get", "booking-room-prices", booking.pk),
    ):
        assert waiter(method, name, pk).status_code == 403, name


def test_menus_du_module(people):
    situation = modules.situation()

    def routes(member):
        groups = modules.menus(rights.for_membership(member.pk), situation, people.pk)
        return {item["route"] for group in groups for item in group["items"]}

    assert "/banquets/offres" in routes(people.admin)
    # Sans les Achats, la boîte des accords et leurs circuits s'ouvrent depuis les événements.
    assert "/circuits-approbation" in routes(people.admin)
    assert "/a-approuver" in routes(people.boss)
    assert not {"/banquets/offres", "/a-approuver"} & routes(people.seller)

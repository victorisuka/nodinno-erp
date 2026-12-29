"""Centre de préférences, et questions posées par le PMS."""

import re

import pytest
from django.db import connection

from apps.core.context import lookup, tenant_context
from apps.core.models import AuditLog
from apps.core.services import modules
from apps.crm.models import ConsentEvent, PreferenceLink, Suppression
from apps.crm.services import consents, links
from apps.pms.services import pre_registration, registration
from apps.pms.tests.test_guests import FORM
from apps.pms.tests.test_reservations import book, prepare
from apps.socle.services import customers

from .conftest import EMAIL, PHONE

pytestmark = pytest.mark.django_db


@pytest.fixture
def token(ready, mailoutbox, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        assert links.send(ready.grace.pk, establishment_id=ready.pk) == EMAIL
    return re.search(r"/mes-preferences/([\w-]+)", mailoutbox[-1].body)[1]


def page(client, token, data=None):
    url = f"/api/v1/crm/public/preferences/{token}"
    if data is None:
        return client.get(url)
    return client.post(url, data, content_type="application/json")


def accept(shown, purpose="offres", contact=0, channel=None):
    row = shown["contacts"][contact]
    text = next(t["text_id"] for t in shown["texts"] if t["purpose"] == purpose)
    return {
        "contact_id": row["contact_id"],
        "text_id": text,
        "channel": channel or row["lines"][0]["channel"],
    }


def of(shown, sign):
    return next(i for i, row in enumerate(shown["contacts"]) if ("@" in row["label"]) == sign)


def test_the_page_shows_masked_contacts_and_opening_it_changes_nothing(client, ready, token):
    assert token not in str(PreferenceLink.objects.values().get())
    seen = page(client, token)
    assert seen.status_code == 200, seen.content
    text = seen.content.decode()
    for secret in (EMAIL, PHONE, "Mbuyi", "Grâce"):
        assert secret not in text
    assert "g•••@example.test" in text and not ConsentEvent.objects.exists()


def test_the_client_accepts_then_leaves(client, ready, token):
    shown = page(client, token).json()
    answer = accept(shown, contact=of(shown, True))
    assert page(client, token, {"answers": [answer]}).status_code == 204
    assert ready.may(ready.grace) == "accord"
    assert page(client, token, {"everything": True}).status_code == 204
    assert ready.may(ready.grace) == "ACCORD_RETIRE"
    # Par le lien reçu à cette adresse, il peut revenir…
    assert page(client, token, {"answers": [answer]}).status_code == 204
    assert ready.may(ready.grace) == "accord"
    # … mais pas lever l'opposition d'un numéro que ce lien ne prouve pas.
    phone = accept(shown, contact=of(shown, False), channel="sms")
    refusal = page(client, token, {"answers": [phone]})
    assert refusal.status_code == 409 and refusal.json()["code"] == "CONTACT_OPPOSE"


def test_a_withdrawal_stays_possible_when_the_module_is_off(client, ready, token):
    ready.yes(ready.grace)
    ready.yes(ready.grace, PHONE, "sms")
    shown = page(client, token).json()
    answer = accept(shown)
    modules.read_only(ready.pk, "crm")
    seen = page(client, token).json()
    assert seen["texts"] == [] and sum(len(c["lines"]) for c in seen["contacts"]) == 2
    assert page(client, token, {"answers": [answer]}).status_code == 404
    row = next(c for c in seen["contacts"] if "@" in c["label"])
    target = {"contact_id": row["contact_id"], "channel": "email", "purpose": "offres"}
    assert page(client, token, {"withdrawals": [target]}).status_code == 204
    assert ready.may(ready.grace) == "ACCORD_RETIRE"
    assert ready.may(ready.grace, PHONE, "sms") == "accord"


def test_dead_links(client, ready, token):
    assert page(client, "jeton-invente").status_code == 404
    customers.anonymise(ready.grace.pk)
    assert page(client, token).status_code == 404


def test_the_database_shows_only_the_row_of_the_token(ready, token):
    row = PreferenceLink.objects.get()
    with tenant_context():
        assert not PreferenceLink.unscoped.exists()
        with lookup("token", row.token_hash):
            assert PreferenceLink.unscoped.count() == 1
    assert connection.in_atomic_block


# Pré-enregistrement et fiche d'enregistrement du PMS.


@pytest.fixture
def stay(ready):
    h = prepare(ready.tenant, room_count=2)
    reservation = book(h)
    type(reservation).objects.filter(pk=reservation.pk).update(customer=ready.grace)
    reservation.refresh_from_db()
    return reservation


def test_the_question_is_asked_online_and_recorded_at_once(client, ready, stay):
    _row, url = pre_registration.send(stay.pk)
    path = f"/api/v1/pms/public/pre-registration/{url.rsplit('/', 1)[1]}"
    asked = client.get(path).json()["consents"]
    assert [row["purpose"] for row in asked] == ["offres", "anniversaire", "satisfaction"]
    assert EMAIL not in str(asked) and PHONE not in str(asked)
    choice = next(c for c in asked[0]["choices"] if c["channel"] == "email")
    answers = [
        {
            "contact_id": choice["contact_id"],
            "text_id": asked[0]["text_id"],
            "channel": "email",
            "decision": "accord",
        },
        # Un texte qui n'est plus présenté : la fiche part quand même.
        {
            "contact_id": choice["contact_id"],
            "text_id": choice["contact_id"],
            "channel": "email",
            "decision": "accord",
        },
    ]
    sent = client.post(path, {**FORM, "consents": answers}, content_type="application/json")
    assert sent.status_code == 204, sent.content
    assert ready.may(ready.grace) == "accord"
    assert ConsentEvent.objects.get().method == "pre_enregistrement"
    # Déjà acceptée, la question ne revient pas.
    left = client.get(path).json()["consents"]
    assert "email" not in {
        c["channel"] for r in left if r["purpose"] == "offres" for c in r["choices"]
    }


def test_the_card_to_sign_has_empty_boxes(ready, stay):
    content = registration.content_of(stay, sensitive=False)
    assert [row["title"] for row in content["consents"]][0] == "Offres et nouveautés"
    assert f"E-mail {EMAIL}" in content["consents"][0]["choices"]
    name, pdf = registration.produce(stay.pk, sensitive=False)
    assert pdf.startswith(b"%PDF")
    modules.read_only(ready.pk, "crm")
    assert registration.content_of(stay, sensitive=False)["consents"] == []


# Écrans de la réception et du responsable.


def test_reception_asks_and_the_paper_is_kept(client, ready):
    client.force_login(ready.desk.user)
    base = f"/api/v1/crm/profiles/{ready.grace.pk}/consents"
    shown = client.get(base, headers=ready.headers)
    assert shown.status_code == 200 and shown.json()["to_ask"] is True
    asked = client.get(f"{base}/questions", headers=ready.headers).json()
    from django.core.files.uploadedfile import SimpleUploadedFile

    paper = client.post(
        f"{base}/papers",
        {"file": SimpleUploadedFile("fiche.pdf", b"%PDF-1.4 x")},
        headers=ready.headers,
    )
    assert paper.status_code == 201, paper.content
    choice = next(c for c in asked[0]["choices"] if c["channel"] == "email")
    body = {
        "method": "papier",
        "paper_id": paper.json()["id"],
        "answers": [
            {
                "contact_id": choice["contact_id"],
                "text_id": asked[0]["text_id"],
                "channel": "email",
                "decision": "accord",
            }
        ],
    }
    done = client.post(base, body, headers=ready.headers, content_type="application/json")
    assert done.status_code == 200, done.content
    assert done.json()["to_ask"] is False
    journal = client.get("/api/v1/crm/consents", headers=ready.headers).json()["results"]
    assert journal[0]["contact"] == EMAIL and journal[0]["has_paper"]
    assert journal[0]["collected_by"] == "rosa T"
    file = client.get(f"/api/v1/crm/consents/{journal[0]['id']}/paper", headers=ready.headers)
    assert file.status_code == 200 and file.content.startswith(b"%PDF")
    assert AuditLog.objects.filter(action="contact_consent.paper_view").exists()
    # Une employée de la réception ne règle pas les textes et ne force pas un canal public.
    texts = client.get("/api/v1/crm/consent-texts", headers=ready.headers)
    assert texts.status_code == 403
    for method in ("lien", "import", "pre_enregistrement"):
        forged = client.post(
            base, {**body, "method": method}, headers=ready.headers, content_type="application/json"
        )
        assert forged.status_code == 400


def test_the_opposition_list_finds_a_contact(client, ready):
    consents.withdraw(ready.grace.pk, establishment_id=ready.pk, method="reception")
    client.force_login(ready.head.user)
    url = "/api/v1/crm/suppressions"
    found = client.get(url, {"contact": "0810000001"}, headers=ready.headers).json()
    assert found["count"] == 9 and found["results"][0]["contact"] == PHONE
    none = client.get(url, {"contact": "rien@example.test"}, headers=ready.headers).json()
    assert none["count"] == 0
    assert client.get(url, headers=ready.headers).json()["count"] == Suppression.objects.count()


def test_a_manager_writes_publishes_and_withdraws_a_text(client, house):
    client.force_login(house.head.user)
    url, call = "/api/v1/crm/consent-texts", {"content_type": "application/json"}
    listed = client.get(url, headers=house.headers).json()
    assert listed["texts"] == [] and [e["id"] for e in listed["entities"]] == [str(house.entity)]
    body = {
        "purpose": "offres",
        "language": "fr",
        "body": "Texte",
        "legal_entity_ids": [str(house.entity)],
    }
    text = client.post(url, body, headers=house.headers, **call).json()
    assert text["state"] == "brouillon"
    one = f"{url}/{text['id']}"
    edit = {"revision": 1, "body": "Mieux", "legal_entity_ids": [str(house.entity)]}
    text = client.put(one, edit, headers=house.headers, **call).json()
    text = client.post(
        f"{one}/publish", {"revision": text["revision"]}, headers=house.headers, **call
    ).json()
    assert (text["state"], text["version"], text["body"]) == ("presente", 1, "Mieux")
    late = client.put(one, {**edit, "revision": 3}, headers=house.headers, **call)
    assert late.json()["code"] == "TEXTE_PUBLIE"
    text = client.post(
        f"{one}/withdraw", {"revision": text["revision"]}, headers=house.headers, **call
    ).json()
    assert text["state"] == "retire"

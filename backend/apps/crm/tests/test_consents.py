"""Accords de contact (spécifications du CRM, section 5 et 16.1)."""

import datetime
import random

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.models import AuditLog, DomainEvent, LegalEntity, Notification
from apps.crm.models import (
    Channel,
    ConsentEvent,
    ConsentPass,
    ConsentText,
    Purpose,
    Suppression,
)
from apps.crm.services import consents, contacts, imports, texts
from apps.socle.services import customers

from .conftest import EMAIL, PHONE, refused

pytestmark = pytest.mark.django_db
PDF = b"%PDF-1.4 fiche"


def test_silence_is_a_refusal_and_a_yes_covers_only_what_was_asked(ready):
    grace = ready.grace
    assert ready.may(grace) == "ACCORD_ABSENT"  # RG-ACC-02.
    ready.yes(grace)
    assert ready.may(grace) == "accord"
    assert ready.may(grace, purpose="satisfaction") == "ACCORD_ABSENT"
    assert ready.may(grace, PHONE, "sms") == "ACCORD_ABSENT"
    assert ready.may(grace, "autre@example.test") == "ACCORD_ABSENT"


def test_the_consent_does_not_follow_a_new_number(ready):
    grace = ready.grace
    ready.yes(grace, PHONE, "sms")
    customers.update(
        grace.pk,
        expected_version=grace.version,
        contacts=[{"channel": "telephone", "value": "+243810000002"}],
    )
    assert ready.may(grace, "+243810000002", "sms") == "ACCORD_ABSENT"


def test_a_withdrawal_stops_everything_and_only_the_client_comes_back(ready):
    grace = ready.grace
    ready.yes(grace)
    consents.withdraw(grace.pk, establishment_id=ready.pk, method="reception")
    assert ready.may(grace) == "ACCORD_RETIRE"
    # Deux contacts : un canal d'un côté, trois de l'autre, pour trois usages.
    assert Suppression.objects.count() == 12
    paper = consents.add_paper(grace.pk, PDF, user_id=ready.desk.user_id)
    with refused("CONTACT_OPPOSE"), transaction.atomic():
        ready.yes(grace, method="papier", paper_id=paper.pk)
    with refused("CONTACT_OPPOSE"), transaction.atomic():
        ready.yes(grace, method="pre_enregistrement")
    ready.yes(grace, method="tablette", user_id=ready.desk.user_id)
    assert ready.may(grace) == "accord"
    assert Suppression.objects.filter(lifted_at=None).count() == 11


def test_no_after_yes_is_a_withdrawal(ready):
    ready.yes(ready.grace)
    made = ready.answer(ready.grace, (EMAIL, "email", "offres", "refus"))
    assert made[0].decision == "retrait" and ready.may(ready.grace) == "ACCORD_RETIRE"
    # Dire non sans avoir dit oui n'inscrit pas dans la liste d'opposition.
    ready.answer(ready.grace, (EMAIL, "email", "satisfaction", "refus"))
    assert Suppression.objects.filter(lifted_at=None).count() == 1


def test_two_people_sharing_a_number(ready):
    paul = ready.customer("Kabongo", values=[PHONE])
    ready.yes(ready.grace, PHONE, "sms")
    assert ready.may(paul, PHONE, "sms") == "ACCORD_ABSENT"  # L'accord de l'une ne vaut pas.
    ready.yes(paul, PHONE, "sms")
    consents.withdraw(paul.pk, establishment_id=ready.pk, method="reception")
    assert ready.may(ready.grace, PHONE, "sms") == "ACCORD_RETIRE"  # Le retrait, si.


def test_the_journal_never_changes(ready):
    row = ready.yes(ready.grace)[0]
    for write in (
        lambda: ConsentEvent.objects.filter(pk=row.pk).update(decision="refus"),
        lambda: ConsentEvent.objects.filter(pk=row.pk).delete(),
        lambda: ConsentText.objects.filter(pk=row.text_id).update(body="Autre"),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            write()


def test_a_group_consent_names_each_company(ready):
    other = LegalEntity.objects.create(
        legal_name="Kivu SARL",
        legal_form="SARL",
        head_office_address="Goma",
        accounting_currency="USD",
    )
    assert ready.may(ready.grace, entity=other.pk) == "ACCORD_ABSENT"
    # Personne ne règle le CRM d'un hôtel de cette société.
    with refused("SOCIETE_INTERDITE"), transaction.atomic():
        ready.text(entities=[ready.entity, other.pk])
    type(ready.place).objects.create(
        code="H-KIVU",
        name="Hôtel Kivu",
        legal_entity=other,
        address="Goma",
        timezone="UTC",
        main_currency="USD",
    )
    ready.text(entities=[ready.entity, other.pk])
    assert len(ready.yes(ready.grace)) == 2
    assert ready.may(ready.grace, entity=other.pk) == "accord"
    consents.withdraw(ready.grace.pk, establishment_id=ready.pk, method="reception")
    assert ready.may(ready.grace, entity=other.pk) == "ACCORD_RETIRE"


def test_a_new_text_applies_to_new_consents_only(ready):
    first = ready.yes(ready.grace)[0]
    old = consents.questions(ready.grace, ready.place, "fr")[0]["text_id"]
    second = ready.text(body="Nouveau texte")
    assert second.version == 2 and ready.may(ready.grace) == "accord"
    assert first.text.version == 1
    contact = contacts.of(ready.grace)[0]
    with refused("TEXTE_ACCORD_MANQUANT"), transaction.atomic():
        consents.record(
            ready.grace.pk,
            establishment_id=ready.pk,
            method="tablette",
            answers=[
                {
                    "contact_id": contact.pk,
                    "text_id": old,
                    "channel": contact.channel if contact.channel == "email" else "sms",
                    "decision": "accord",
                }
            ],
        )
    # Retiré, le texte ne laisse pas revenir le précédent.
    texts.withdraw(ready.rights, second.pk, expected_revision=second.revision)
    asked = consents.questions(ready.grace, ready.place, "fr")
    assert [row["purpose"] for row in asked] == ["anniversaire", "satisfaction"]


def test_without_a_text_nothing_is_asked(house):
    grace = house.customer()
    assert consents.questions(grace, house.place, "fr") == []
    assert not consents.to_ask(grace, house.place)


def test_the_client_reads_the_question_in_their_language(ready):
    ready.text(body="Would you like our offers?", language="en")
    bodies = [row["body"] for row in consents.questions(ready.grace, ready.place, "en")]
    assert bodies == ["Would you like our offers?", "Texte anniversaire", "Texte satisfaction"]


def test_paper_and_phone_need_their_proof(ready, mailoutbox, django_capture_on_commit_callbacks):
    with refused("FICHE_SIGNEE_OBLIGATOIRE"), transaction.atomic():
        ready.yes(ready.grace, method="papier")
    voice = ready.customer("Sansmail", values=["+243810000009"])
    with refused("CONFIRMATION_IMPOSSIBLE"), transaction.atomic():
        ready.yes(voice, "+243810000009", "sms", method="telephone")
    with django_capture_on_commit_callbacks(execute=True):
        ready.yes(ready.grace, method="telephone")
    assert mailoutbox[0].to == [EMAIL] and "/mes-preferences/" in mailoutbox[0].body


def test_a_minor_an_archived_or_a_walk_in_customer_is_not_asked(ready):
    child = ready.customer("Junior", values=["junior@example.test"])
    customers.update_sensitive(
        child.pk, birth_date=timezone.localdate() - datetime.timedelta(days=365 * 10)
    )
    gone = ready.customer("Ancien", values=["ancien@example.test"])
    customers.set_archived(gone.pk, True)
    for customer, value, code in (
        (child, "junior@example.test", "CLIENT_MINEUR"),
        (gone, "ancien@example.test", "CLIENT_INACTIF"),
    ):
        with refused(code), transaction.atomic():
            ready.yes(customer, value)
    with refused("CLIENT_DE_PASSAGE"):
        contacts.reachable(customers.walk_in(ready.pk).pk)


def test_an_old_consent_must_be_renewed(ready, monkeypatch):
    ready.yes(ready.grace)
    later = timezone.now() + datetime.timedelta(days=36 * 31 + 10)
    monkeypatch.setattr(timezone, "now", lambda: later)
    assert ready.may(ready.grace) == "ACCORD_ABSENT"
    lines = consents.overview(ready.grace, ready.place)
    assert "a_renouveler" in {line["state"] for row in lines for line in row["lines"]}


def test_a_merge_keeps_the_refusal(ready):
    twin = ready.customer("Mbuyi", values=[EMAIL])
    ready.answer(twin, (EMAIL, "email", "offres", "refus"))
    ready.yes(ready.grace)  # Plus récent, et pourtant écarté (RG-PRF-04).
    ready.yes(ready.grace, purpose="satisfaction")
    customers.merge(twin.pk, ready.grace.pk)
    assert ready.may(twin) == "ACCORD_ABSENT"
    assert ready.may(ready.grace, purpose="satisfaction") == "accord"  # Lue par l'ancienne fiche.


def test_after_anonymisation_the_number_stays_refused(ready):
    ready.yes(ready.grace)
    customers.anonymise(ready.grace.pk)
    assert ready.may(ready.grace) == "ACCORD_ABSENT"
    again = ready.customer("Mbuyi")
    lines = f"contact;canal;usage;date;origine\n{PHONE};sms;offres;01/02/2025;Ancien fichier\n"
    report = imports.run(
        lines.encode(), establishment_id=ready.pk, user_id=ready.head.user_id, confirm=True
    )
    assert report[0]["status"] == "refuse" and "opposition" in report[0]["message"]
    assert ready.may(again, PHONE, "sms") == "ACCORD_RETIRE"


def test_an_import_needs_a_date_and_an_origin(ready):
    lines = [
        "contact;canal;usage;date;origine",
        f"{EMAIL};email;offres;12/03/2026;Salon de Goma",
        f"{EMAIL};email;satisfaction;;Salon de Goma",
        f"{EMAIL};email;anniversaire;12/03/2026;",
        f"{PHONE};email;offres;12/03/2026;Salon",
        "inconnu@example.test;email;offres;12/03/2026;Salon",
    ]
    run = {"establishment_id": ready.pk, "user_id": ready.head.user_id}
    content = "\n".join(lines).encode()
    report = imports.run(content, **run)
    assert [row["status"] for row in report] == ["a_reprendre", *["refuse"] * 4]
    assert not ConsentEvent.objects.exists()  # Simulé seulement.
    imports.run(content, confirm=True, **run)
    row = ConsentEvent.objects.get()
    assert (row.note, row.text, row.occurred_at.year) == ("Salon de Goma", None, 2026)
    assert ready.may(ready.grace) == "accord"
    assert "récente" in imports.run(content, **run)[0]["message"]


def test_the_question_passed_comes_back_at_the_next_visit(ready):
    visit = {"source_module": "pms", "source_ref": "r1"}
    assert consents.to_ask(ready.grace, ready.place, **visit)
    consents.skip(ready.grace.pk, user_id=ready.desk.user_id, **visit)
    consents.skip(ready.grace.pk, user_id=ready.desk.user_id, **visit)
    assert ConsentPass.objects.count() == 1
    assert not consents.to_ask(ready.grace, ready.place, **visit)
    assert consents.to_ask(ready.grace, ready.place, source_module="pms", source_ref="r2")
    ready.answer(ready.grace, (EMAIL, "email", "offres", "refus"))
    assert not consents.to_ask(ready.grace, ready.place, source_module="pms", source_ref="r2")


def test_too_many_consents_in_an_hour_are_reported_once(ready):
    user = ready.desk.user_id
    for number in range(23):
        value = f"client{number}@example.test"
        ready.yes(ready.customer(f"C{number}", values=[value]), value, user_id=user)
        told = Notification.objects.filter(kind="consent.many")
        assert told.filter(membership=ready.head).count() == (1 if number >= 20 else 0)


def test_messages_and_audit_carry_no_contact(ready):
    ready.yes(ready.grace, user_id=ready.desk.user_id)
    consents.withdraw(ready.grace.pk, establishment_id=ready.pk, method="reception")
    events = str(list(DomainEvent.objects.filter(kind="crm.consent_changed").values("payload")))
    trail = str(
        list(
            AuditLog.objects.filter(action__startswith="contact_consent").values("before", "after")
        )
    )
    assert "retrait" in events and "retrait" in trail
    for secret in (EMAIL, PHONE, "Mbuyi"):
        assert secret not in events + trail


def test_random_histories_never_let_a_message_through(ready):
    """Pour chaque état tiré au hasard, l'envoi suit la dernière volonté du client."""
    draw, people = random.Random(7), []  # noqa: S311
    for number in range(40):
        value = f"hasard{number}@example.test"
        customer, will = ready.customer(f"H{number}", values=[value]), None
        for _ in range(draw.randrange(4)):
            will = draw.choice(["accord", "refus", "retrait"])
            if will == "retrait":
                consents.withdraw(customer.pk, establishment_id=ready.pk, method="reception")
            else:
                ready.answer(customer, (value, "email", "offres", will))
        people.append((customer, value, will))
    for customer, value, will in people:
        assert (ready.may(customer, value) == "accord") == (will == "accord")


def test_every_channel_and_purpose_is_shown_once(ready):
    shown = consents.overview(ready.grace, ready.place)
    pairs = [(line["channel"], line["purpose"]) for row in shown for line in row["lines"]]
    assert len(pairs) == len(set(pairs)) == len(Channel.values) * len(Purpose.values)

"""Campagnes par e-mail (spécifications du CRM, section 7 ; lot CRM-L6)."""

import datetime
import hashlib
import hmac
import io
import json
import smtplib
import time
from email import policy
from email.header import decode_header, make_header

import pytest
from django.core import mail
from django.core.mail.backends.locmem import EmailBackend
from django.db import DatabaseError, transaction
from django.utils import timezone
from PIL import Image

from apps.core.models import Approval, Notification, Role
from apps.core.services import approvals, dns, parameters, rights
from apps.crm import tasks
from apps.crm.models import (
    Campaign,
    ConsentEvent,
    CustomerMetric,
    CustomerProfile,
    DeadContact,
    MailImage,
    MailSender,
    MailTemplateVersion,
    Message,
    MessageEvent,
    PreferenceLink,
)
from apps.crm.services import (
    audiences,
    campaigns,
    complaints,
    consents,
    contacts,
    criteria,
    dossier,
    letters,
    returns,
    segments,
    senders,
    sendings,
    templates,
)
from apps.pms.models import WatchEntry
from apps.pms.services import reservations
from apps.pms.tests.test_reservations import prepare
from apps.socle.services import customers

from .conftest import acting, refused

pytestmark = pytest.mark.django_db
API = "/api/v1/crm"
DAY = datetime.timedelta(days=1)
RULE = {
    "match": "all",
    "groups": [
        {
            "match": "all",
            "exclude": False,
            "criteria": [{"criterion": "kind", "choices": ["personne"]}],
        }
    ],
}
FR = {
    "subject": "Bonjour {prenom}",
    "blocks": [
        {"kind": "titre", "text": "Un week-end au lac"},
        {"kind": "texte", "text": "Cher {prenom}, revenez <b>nous</b> voir."},
        {"kind": "bouton", "text": "Réserver", "url": "https://hotel.example.com/lac?a=1&b=2"},
    ],
    "fallbacks": {"prenom": "client"},
}


@pytest.fixture
def desk(ready, settings):
    """Un segment de toutes les personnes, un expéditeur vérifié, des envois à toute heure."""
    settings.CAMPAIGN_EMAIL = {**settings.CAMPAIGN_EMAIL, "host": "smtp.example.com"}
    settings.CAMPAIGN_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    parameters.update("organisation", values={segments.ASSESSED: True})
    here = {sendings.FROM_HOUR: 0, sendings.TO_HOUR: 24}
    parameters.update("etablissement", establishment=ready.place, values=here)
    ready.held = rights.for_membership(ready.tenant.membership.pk)
    row = segments.create(ready.held, name="Tous", rule=RULE, establishment_id=ready.pk)
    ready.segment = segments.activate(ready.held, row.pk)
    ready.sender = MailSender.objects.create(
        establishment_id=ready.pk,
        address="offres@hotel.example.com",
        dkim_selector="s1",
        checks=dict.fromkeys(senders.CHECKS, True),
        checked_at=timezone.now(),
        verified_at=timezone.now(),
    )
    ready.yes(ready.grace)

    def came(customer):
        """Un segment ne connaît que les clients venus ou attendus."""
        profile, _ = CustomerProfile.objects.get_or_create(customer=customer)
        CustomerMetric.objects.get_or_create(profile=profile, establishment_id=ready.pk)

    came(ready.grace)
    ready.came = came

    def guest(name, address, agree=True):
        customer = ready.customer(name, values=(address,))
        came(customer)
        if agree:
            ready.yes(customer, address)
        return customer

    def draft(**more):
        data = {
            "name": "Week-end",
            "purpose": "offres",
            "contents": {"fr": FR},
            "segment_id": ready.segment.pk,
            **more,
        }
        return campaigns.create(ready.held, ready.pk, data)

    def launched(**more):
        row = draft(**more)
        campaigns.submit(row.pk, version=1)
        campaigns.launch(row.pk)
        row.refresh_from_db()
        assert row.status == "en_cours", row.note
        return row

    ready.guest, ready.draft, ready.launched = guest, draft, launched
    return ready


def run(house):
    return sendings.run([house.tenant.organisation.pk])


def state(row, customer):
    found = Message.objects.get(campaign=row, customer=customer)
    return found.status, found.reason


def told(kind):
    return Notification.objects.filter(kind=kind).count()


# Audience.


def test_le_decompte_montre_chaque_etape(desk):
    desk.guest("Muet", "muet@example.test", agree=False)
    desk.came(desk.customer("Sans", values=("+243810000009",)))
    dead = desk.guest("Mort", "mort@example.test")
    DeadContact.objects.create(contact_hash=contacts.digest("mort@example.test"), channel="email")
    full = desk.guest("Plein", "plein@example.test")
    row = desk.draft()
    for name in ("A", "B"):
        old = desk.launched(name=name, segment_id=desk.segment.pk)
        Message.objects.filter(campaign=old).exclude(customer=full).delete()
        proof = ConsentEvent.objects.filter(customer=full).last()
        Message.objects.filter(campaign=old).update(
            status="envoye", sent_at=timezone.now() - 5 * DAY, consent=proof, customer=None,
            contact_hash=contacts.digest("plein@example.test"),
        )  # fmt: skip
    twin = desk.guest("Double", "grace@example.test")
    upset = desk.guest("Fâché", "fache@example.test")
    complaints.create(desk.pk, description="Bruit", place="Chambre 101", customer_id=upset.pk)
    watched = desk.guest("Vu", "vu@example.test")
    WatchEntry.objects.create(customer=watched, kind="autre", reason="x")
    assert dead and twin
    assert campaigns.audience(row.pk) == {
        "vises": 9 - 1,
        "joignables": 6,
        "avec_accord": 5,
        "sous_plafond": 4,
        "retenus": 1,
    }


def test_un_nominal_complet(desk, settings):
    offer = {
        "offer": "Une nuit offerte",
        "offer_conditions": "Pour deux nuits payées",
        "offer_until": timezone.localdate() + 30 * DAY,
    }
    row = desk.launched(**offer)
    assert run(desk) == 1
    sent = mail.outbox[-1]
    assert sent.to == ["grace@example.test"] and sent.subject == "Bonjour Grâce"
    assert sent.from_email.endswith("<offres@hotel.example.com>")
    assert str(make_header(decode_header(sent.from_email))).startswith(desk.place.name)
    html = sent.alternatives[0].content
    for body in (sent.body, html):
        for said in ("Une nuit offerte", "Pour deux nuits payées", row.code, desk.place.name):
            assert said in body
        assert "/mes-preferences/" in body and "hotel.example.com/lac" not in body
    assert "&lt;b&gt;nous" in html and "<b>nous" not in html
    assert sent.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    raw = sent.message(policy=policy.SMTP).as_bytes().decode()
    link = f"List-Unsubscribe: <{settings.FRONTEND_URL}/api/v1/crm/public/unsubscribe/"
    assert link in raw and max(map(len, raw.splitlines())) < 200
    message = Message.objects.get(campaign=row)
    assert message.status == "envoye" and message.consent.decision == "accord"
    assert sent.extra_headers[returns.HEADER] == returns.reference(message)
    # Passage suivant : plus rien à écrire, le bilan est prêt.
    assert run(desk) == 0
    row.refresh_from_db()
    assert row.status == "terminee" and told("campaign.finished") == 1
    found = campaigns.report(row)
    assert (found["sent"], found["delivered"], found["queued"]) == (1, 1, 0)
    assert len(mail.outbox) == 1


def test_une_campagne_en_deux_langues(desk):
    english = desk.guest("Smith", "smith@example.test")
    customers.update(english.pk, expected_version=english.version, language="en")
    other = {**FR, "subject": "Hello {prenom}"}
    desk.launched(contents={"fr": FR, "en": other})
    run(desk)
    said = {m.to[0]: m for m in mail.outbox}
    assert said["smith@example.test"].subject == "Hello Grâce"
    assert "Stop receiving" in said["smith@example.test"].body
    assert "?lang=en" in said["smith@example.test"].body
    assert said["grace@example.test"].subject == "Bonjour Grâce"


# Juste avant d'écrire.


def test_un_retrait_entre_le_lancement_et_l_envoi_arrete_le_message(desk):
    other = desk.guest("Autre", "autre@example.test")
    row = desk.launched()
    consents.withdraw(desk.grace.pk, establishment_id=desk.pk, method="lien")
    assert run(desk) == 1
    assert state(row, desk.grace) == ("ecarte", audiences.NO_CONSENT)
    assert state(row, other) == ("envoye", "")
    assert [m.to[0] for m in mail.outbox] == ["autre@example.test"]


def test_plafond_plainte_et_vigilance_se_revoient_a_l_envoi(desk):
    upset = desk.guest("Fâché", "fache@example.test")
    watched = desk.guest("Vu", "vu@example.test")
    first, second, third = (desk.launched(name=n) for n in "ABC")
    complaints.create(desk.pk, description="Bruit", place="Chambre 101", customer_id=upset.pk)
    WatchEntry.objects.create(customer=watched, kind="autre", reason="x")
    run(desk)
    assert state(first, upset) == state(first, watched) == ("ecarte", audiences.INTERNAL)
    # Trois campagnes le même jour, deux messages au plus.
    assert Message.objects.filter(customer=desk.grace, status="envoye").count() == 2
    assert state(third, desk.grace) == ("ecarte", audiences.CAPPED)
    found = campaigns.report(first)["skipped"]
    assert found == [{"reason": "regle_interne", "count": 2}]
    assert second


def test_une_meme_adresse_ne_recoit_qu_un_message(desk):
    twin = desk.guest("Double", "double@example.test")
    row = desk.launched()
    contact = contacts.of(twin)[0]
    contact.value = "grace@example.test"
    contact.save()
    desk.yes(twin, "grace@example.test")
    run(desk)
    assert len(mail.outbox) == 1
    states = {state(row, twin)[0], state(row, desk.grace)[0]}
    assert states == {"envoye", "ecarte"}


def test_les_heures_d_envoi_sont_tenues(desk):
    desk.launched()
    from zoneinfo import ZoneInfo

    hour = timezone.now().astimezone(ZoneInfo(desk.place.timezone)).hour
    closed = {sendings.FROM_HOUR: (hour + 2) % 24, sendings.TO_HOUR: (hour + 2) % 24 + 1}
    parameters.update("etablissement", establishment=desk.place, values=closed)
    assert run(desk) == 0 and not mail.outbox


# Pannes et refus.


def failing(monkeypatch, *errors):
    """Les envois suivants échouent l'un après l'autre, puis réussissent."""
    left = list(errors)
    real = EmailBackend.send_messages

    def send(self, messages):
        if left:
            raise left.pop(0)
        return real(self, messages)

    monkeypatch.setattr(EmailBackend, "send_messages", send)


def refusal(code):
    return smtplib.SMTPRecipientsRefused({"grace@example.test": (code, b"non")})


def again(row):
    Message.objects.filter(campaign=row, status="en_file").update(next_attempt_at=timezone.now())
    Campaign.objects.filter(pk=row.pk).update(retry_at=None)


def test_un_refus_passager_se_reessaie_trois_fois(desk, monkeypatch):
    row = desk.launched()
    failing(monkeypatch, *[refusal(450)] * 3)
    for _ in range(2):
        run(desk)
        assert state(row, desk.grace)[0] == "en_file"
        assert run(desk) == 0  # Pas avant l'heure.
        again(row)
    run(desk)
    assert state(row, desk.grace) == ("rejete", "passager")
    assert not DeadContact.objects.exists()


def test_un_refus_definitif_met_l_adresse_en_quarantaine(desk, monkeypatch):
    row = desk.launched()
    failing(monkeypatch, refusal(550))
    run(desk)
    assert state(row, desk.grace) == ("rejete", "adresse")
    assert DeadContact.objects.get().contact_hash == contacts.digest("grace@example.test")
    with refused("AUDIENCE_VIDE"):
        campaigns.submit(desk.draft().pk, version=1)


def test_une_panne_garde_les_messages_puis_abandonne_apres_un_jour(desk, monkeypatch):
    row = desk.launched()
    failing(monkeypatch, *[ConnectionRefusedError()] * 2)
    assert run(desk) == 0
    row.refresh_from_db()
    message = Message.objects.get(campaign=row)
    assert row.outage_since and message.status == "en_file" and message.attempts == 0
    again(row)
    Campaign.objects.filter(pk=row.pk).update(outage_since=timezone.now() - DAY)
    run(desk)
    row.refresh_from_db()
    assert (row.status, row.note) == ("terminee", "panne")
    assert state(row, desk.grace) == ("abandonne", "panne")
    assert told("campaign.dropped") == 1 and not mail.outbox


def test_un_message_interrompu_ne_repart_jamais(desk):
    row = desk.launched()
    organisation = desk.tenant.organisation.pk
    assert not isinstance(sendings._reserve(row.pk), str)  # L'arrêt survient ici.
    assert sendings.step(organisation, row.pk) == sendings.LATER
    Message.objects.filter(campaign=row).update(sent_at=timezone.now() - sendings.LOST)
    assert run(desk) == 0 and not mail.outbox
    assert state(row, desk.grace) == ("abandonne", "interrompu")
    row.refresh_from_db()
    assert row.status == "terminee"


def test_un_message_illisible_ne_bloque_pas_les_suivants(desk, monkeypatch):
    desk.guest("Autre", "autre@example.test")
    row = desk.launched()
    real, calls = sendings._written, []

    def written(*args):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError
        return real(*args)

    monkeypatch.setattr(sendings, "_written", written)
    assert run(desk) == 1
    assert Message.objects.filter(campaign=row, reason="erreur").count() == 1


def test_la_base_refuse_un_message_parti_sans_accord(desk):
    row = desk.launched()
    with pytest.raises(DatabaseError), transaction.atomic():
        Message.objects.filter(campaign=row).update(status="envoye", sent_at=timezone.now())


# Accord d'une autre personne.


def circuit(desk):
    boss = desk.person("denis", "directeur")
    role = Role.objects.get(code="directeur")
    approvals.set_policy(
        "campaign",
        desk.pk,
        [{"up_to": None, "steps": [role.pk]}],
        version=0,
        actor=desk.held,
    )
    parameters.update("etablissement", establishment=desk.place, values={campaigns.OVER: 0})
    return boss


def test_au_dela_du_seuil_un_autre_approuve(desk):
    boss = circuit(desk)
    row = campaigns.submit(desk.draft().pk, version=1)
    assert row.status == "a_approuver"
    campaigns.launch(row.pk)
    assert not Message.objects.exists()
    asked = Approval.objects.get(kind="campaign")
    assert (asked.amount, asked.currency) == (1, "")
    with acting(boss):
        approvals.decide(asked.pk, approvals.Outcome.APPROVED, membership_id=boss.pk)
    row.refresh_from_db()
    assert row.status == "programmee" and row.approved_rule == desk.segment.rule_version
    campaigns.launch(row.pk)
    row.refresh_from_db()
    assert row.status == "en_cours"


def test_un_segment_change_apres_l_accord_ramene_au_brouillon(desk):
    parameters.update("etablissement", establishment=desk.place, values={campaigns.OVER: 50})
    row = campaigns.submit(desk.draft().pk, version=1)
    Campaign.objects.filter(pk=row.pk).update(approved_rule=desk.segment.rule_version + 1)
    campaigns.launch(row.pk)
    row.refresh_from_db()
    assert (row.status, row.note) == ("brouillon", "segment_change")
    assert told("campaign.held") == 1 and not Message.objects.exists()


def test_une_audience_qui_grossit_demande_un_accord(desk):
    parameters.update("etablissement", establishment=desk.place, values={campaigns.OVER: 1})
    row = campaigns.submit(desk.draft().pk, version=1)
    assert row.status == "programmee"
    desk.guest("Autre", "autre@example.test")
    campaigns.launch(row.pk)
    row.refresh_from_db()
    assert (row.status, row.note) == ("brouillon", "accord_requis")


# Ce qui se modifie, et quand.


def test_lancee_elle_ne_change_plus_et_se_copie(desk):
    row = desk.launched()
    data = {"name": "Autre", "purpose": "offres", "contents": {"fr": FR}}
    with refused("CAMPAGNE_FIGEE"):
        campaigns.update(desk.held, row.pk, row.version, data)
    with refused("CAMPAGNE_FIGEE"):
        campaigns.discard(row.pk, row.version)
    with pytest.raises(DatabaseError), transaction.atomic():
        Campaign.objects.filter(pk=row.pk).update(contents={})
    row = campaigns.pause(row.pk, version=row.version)
    assert run(desk) == 0
    row = campaigns.resume(row.pk, version=row.version)
    row = campaigns.stop(row.pk, version=row.version)
    assert state(row, desk.grace) == ("abandonne", "arret")
    twin = campaigns.copy(desk.held, row.pk)
    assert twin.status == "brouillon" and twin.code != row.code
    assert twin.segment_id == row.segment_id


def test_ce_qui_manque_a_une_campagne(desk):
    today = timezone.localdate()
    with refused("OFFRE_INCOMPLETE"):
        desk.draft(offer="Une nuit")
    full = {"offer": "Une nuit", "offer_conditions": "Sans", "offer_until": today - DAY}
    for code, more in (
        ("OFFRE_FINIE", full),
        ("SEGMENT_OBLIGATOIRE", {"segment_id": None}),
        ("CONTENU_VIDE", {"contents": {}}),
        ("LANGUE_PAR_DEFAUT_ABSENTE", {"contents": {"en": FR}}),
        ("REMPLACEMENT_ABSENT", {"contents": {"fr": {**FR, "fallbacks": {}}}}),
        ("CHAMP_INCONNU", {"contents": {"fr": {**FR, "subject": "{telephone}"}}}),
    ):
        with refused(code):
            campaigns.submit(desk.draft(**more).pk, version=1)
    with refused("DATE_PASSEE"):
        campaigns.submit(desk.draft().pk, version=1, scheduled_at=timezone.now() - DAY)
    MailSender.objects.update(verified_at=None)
    with refused("EXPEDITEUR_NON_VERIFIE"):
        campaigns.submit(desk.draft().pk, version=1)


def test_sans_serveur_rien_ne_se_programme(desk, settings):
    settings.CAMPAIGN_EMAIL = {**settings.CAMPAIGN_EMAIL, "host": ""}
    with refused("ENVOI_NON_CONFIGURE"):
        campaigns.submit(desk.draft().pk, version=1)


def test_programmee_elle_attend_son_heure_et_revient_en_brouillon(desk):
    row = campaigns.submit(desk.draft().pk, version=1, scheduled_at=timezone.now() + DAY)
    run(desk)
    assert not Message.objects.exists()
    assert campaigns.pending(desk.pk)
    with refused("SEGMENT_UTILISE"):
        segments.archive(desk.held, desk.segment.pk)
    row = campaigns.reopen(row.pk, version=row.version)
    assert row.status == "brouillon"
    campaigns.discard(row.pk, row.version)


def test_les_liens_se_controlent():
    assert letters.link_ok("https://hotel.example.com/offre?x=1")
    for wrong in (
        "http://hotel.example.com",
        "javascript:alert(1)",
        "https://localhost/x",
        "https://10.0.0.1/x",
        "https://hotel.example.com@mechant.example/x",
        "https://hotel.example.com:8443/",
        "https://hotel.example.com/a b",
        "",
    ):
        assert not letters.link_ok(wrong), wrong


# Le destinataire.


def token_of(message):
    body = mail.outbox[-1].body
    token = body.split("/mes-preferences/")[1].split()[0].split("?")[0]
    assert PreferenceLink.objects.filter(message=message).count() == 1
    return token


def test_se_desinscrire_en_un_clic(client, desk):
    row = desk.launched()
    run(desk)
    message = Message.objects.get(campaign=row)
    token = token_of(message)
    url = f"{API}/public/unsubscribe/{token}"
    # Une messagerie qui ouvre le lien toute seule ne retire rien.
    assert client.get(url).status_code == 405
    assert desk.may(desk.grace) == "accord"
    from django.test import Client

    outside = Client(enforce_csrf_checks=True)
    body = {"List-Unsubscribe": "One-Click"}
    assert outside.post(url, body).status_code == 204
    assert outside.post(url, body).status_code == 204
    assert desk.may(desk.grace) != "accord"
    assert campaigns.report(row)["withdrawals"] == 1
    assert client.post(f"{API}/public/unsubscribe/inconnu").status_code in (400, 404, 409)


def test_se_desinscrire_apres_un_changement_d_adresse(client, desk):
    desk.launched()
    run(desk)
    token = token_of(Message.objects.get())
    contact = next(c for c in contacts.of(desk.grace) if "@" in c.value)
    contact.value = "neuve@example.test"
    contact.save()
    assert client.post(f"{API}/public/unsubscribe/{token}").status_code == 204
    blocked = consents.opposed([contacts.digest("grace@example.test")])
    assert {key.purpose for key in blocked} == {"offres"}


def test_un_clic_mene_au_lien_de_la_campagne_et_compte_une_fois(client, desk):
    row = desk.launched()
    run(desk)
    token = token_of(Message.objects.get())
    for _ in range(2):
        found = client.get(f"{API}/public/clicks/{token}/fr/2")
        assert found.status_code == 302
        assert found["Location"] == "https://hotel.example.com/lac?a=1&b=2"
        assert found["Referrer-Policy"] == "no-referrer"
    assert campaigns.report(row)["clicks"] == 1
    for path in (f"{token}/fr/0", f"{token}/fr/9", f"{token}/en/2", "x/fr/2"):
        assert client.get(f"{API}/public/clicks/{path}").status_code in (400, 404, 409)


# Retours du prestataire.


@pytest.fixture
def provider(client, settings):
    settings.MESSAGING_WEBHOOK_SECRET = "secret-d-essai"

    def post(*events, stamp=None, secret=None, adapter="generique"):
        body = json.dumps({"events": events}).encode()
        stamp = str(int(time.time()) if stamp is None else stamp)
        signed = hmac.new(
            (secret or "secret-d-essai").encode(), stamp.encode() + b"." + body, hashlib.sha256
        )
        return client.post(
            f"{API}/webhooks/messaging/{adapter}",
            body,
            content_type="application/json",
            headers={"X-Nodinno-Timestamp": stamp, "X-Nodinno-Signature": signed.hexdigest()},
        )

    return post


def event(message, kind, ago=0, name=None):
    at = timezone.now() - datetime.timedelta(minutes=ago)
    ref = returns.reference(message)
    return {"id": name or f"{kind}-{ago}", "ref": ref, "kind": kind, "at": at.isoformat()}


def test_les_retours_sont_signes(desk, provider, settings):
    desk.launched()
    run(desk)
    good = event(Message.objects.get(), "remis")
    assert provider(good, secret="autre").status_code == 404
    assert provider(good, stamp=int(time.time()) - 400).status_code == 404
    assert provider(good, adapter="autre").status_code == 404
    assert provider({**good, "kind": "clic"}).status_code == 400
    assert not MessageEvent.objects.exists()
    assert provider(good, {**good, "id": "x", "ref": "n.importe"}).status_code == 204
    assert MessageEvent.objects.count() == 1
    settings.MESSAGING_WEBHOOK_SECRET = ""
    assert provider(good).status_code == 404


def test_la_date_du_prestataire_decide_pas_l_arrivee(desk, provider):
    row = desk.launched()
    run(desk)
    message = Message.objects.get()
    provider(event(message, "rejet_definitif", ago=0))
    provider(event(message, "remis", ago=5))
    provider(event(message, "rejet_definitif", ago=0))
    assert state(row, desk.grace) == ("rejete", "adresse")
    assert MessageEvent.objects.count() == 2 and DeadContact.objects.count() == 1
    with pytest.raises(DatabaseError), transaction.atomic():
        MessageEvent.objects.update(kind="remis")


def test_une_plainte_retire_l_accord_et_suspend(desk, provider):
    for name in ("un", "deux"):
        desk.guest(name, f"{name}@example.test")
    desk.yes(desk.grace, purpose="anniversaire")
    row = desk.launched()
    organisation = desk.tenant.organisation.pk
    for _ in range(2):
        sendings.step(organisation, row.pk)
    message = Message.objects.filter(status="envoye").first()
    provider(event(message, "plainte"))
    row.refresh_from_db()
    assert (row.status, row.note) == ("suspendue", "plaintes")
    known = consents.latest([message.customer_id])
    assert "accord" not in {found.decision for found in known.values()}
    assert told("campaign.paused") >= 1
    assert run(desk) == 0
    # La personne reprend en connaissance de cause ; la même plainte ne suspend pas deux fois.
    row = campaigns.resume(row.pk, version=row.version)
    provider(event(message, "plainte"))
    row.refresh_from_db()
    assert row.status == "en_cours" and campaigns.report(row)["complaints"] == 1


# Expéditeur.


def test_un_domaine_se_verifie_et_se_perd(desk, monkeypatch, settings):
    settings.CAMPAIGN_SPF = "include:spf.envoi.example"
    MailSender.objects.all().delete()
    row = senders.save(desk.pk, address="Offres@Hotel.example.com", dkim_selector="s1")
    zone = {
        "hotel.example.com": [
            "v=spf1 include:spf.envoi.example ~all",
            senders.proof(row),
        ],
        "s1._domainkey.hotel.example.com": ["v=DKIM1; k=rsa; p=MIIB"],
    }
    monkeypatch.setattr(dns, "txt", lambda name: zone.get(name, []))
    row = senders.verify(desk.pk)
    assert row.verified_at is None
    assert [r["check"] for r in senders.records(row) if not r["ok"]] == ["dmarc"]
    zone["_dmarc.hotel.example.com"] = ["v=DMARC1; p=quarantine"]
    assert senders.verify(desk.pk).verified_at
    # Une panne de lecture n'est pas une absence.
    MailSender.objects.update(checked_at=timezone.now() - 2 * DAY)

    def broken(name):
        raise dns.Unavailable

    monkeypatch.setattr(dns, "txt", broken)
    assert tasks.follow_senders() == 0 and senders.of(desk.pk).verified_at
    campaign = desk.launched()
    monkeypatch.setattr(dns, "txt", lambda name: [])
    assert tasks.follow_senders() == 1
    campaign.refresh_from_db()
    assert (campaign.status, campaign.note) == ("suspendue", "expediteur")
    assert told("campaign.sender_lost") >= 1
    with refused("EXPEDITEUR_NON_VERIFIE"):
        campaigns.resume(campaign.pk, version=campaign.version)


def test_une_autre_adresse_se_verifie_de_nouveau(desk):
    row = senders.save(desk.pk, address="info@hotel.example.com", dkim_selector="s1", version=1)
    assert row.verified_at
    row = senders.save(desk.pk, address="info@autre.example.com", dkim_selector="s1", version=2)
    assert row.verified_at is None and row.checks == {}


# Modèles.


def picture(size=(40, 30)):
    body = io.BytesIO()
    Image.new("RGB", size, "red").save(body, "PNG")
    return body.getvalue()


def test_un_modele_publie_ne_change_plus(desk):
    image = templates.add_image(picture(), name="lac.png")
    contents = {
        "fr": {**FR, "blocks": [*FR["blocks"], {"kind": "image", "text": "", "image_id": image.pk}]}
    }
    row = templates.create(name="Lettre", purpose="offres", contents=contents)
    with refused("TEXTE_ALTERNATIF_ABSENT"):
        templates.publish(row.pk, version=1, user_id=desk.tenant.user.pk)
    contents["fr"]["blocks"][-1]["text"] = "Le lac"
    templates.update(row.pk, version=1, name="Lettre", contents=contents)
    templates.publish(row.pk, version=2, user_id=desk.tenant.user.pk)
    with pytest.raises(DatabaseError), transaction.atomic():
        MailTemplateVersion.objects.update(number=9)
    with refused("NOM_EXISTANT"):
        templates.create(name="lettre", purpose="offres", contents={"fr": FR})
    version = templates.latest(row)
    desk.launched(contents=version.contents, template_version_id=version.pk)
    run(desk)
    sent = mail.outbox[-1]
    assert f"cid:{image.pk}" in sent.alternatives[0].content
    assert b"image/jpeg" in sent.message().as_bytes()
    assert MailImage.objects.count() == 1


# Fiche fusionnée, anonymisée, dossier.


def test_fusion_et_anonymisation(desk):
    twin = desk.guest("Autre", "autre@example.test")
    row = desk.launched()
    customers.merge(desk.grace.pk, twin.pk)
    desk.came(desk.grace)
    left = Message.objects.filter(campaign=row, status="en_file")
    assert left.count() == 1 and left.get().customer_id == desk.grace.pk
    run(desk)
    assert dossier.content(desk.grace, desk.place)["messages"][0][1] == "Week-end"
    second = desk.launched(name="Seconde")
    customers.anonymise(desk.grace.pk)
    assert not Message.objects.filter(customer=desk.grace).exists()
    assert Message.objects.get(campaign=second).status == "ecarte"
    assert campaigns.report(row)["sent"] == 1


def test_qui_a_recu_la_campagne(desk):
    other = desk.guest("Autre", "autre@example.test", agree=False)
    row = desk.launched()
    run(desk)
    CustomerProfile.objects.get_or_create(customer=other)
    CustomerProfile.objects.get_or_create(customer=desk.grace)
    wanted = {
        "match": "all",
        "groups": [
            {
                "match": "all",
                "exclude": False,
                "criteria": [{"criterion": "campaign", "choices": [str(row.pk)]}],
            }
        ],
    }
    scope = criteria.Scope((desk.pk,), timezone.localdate())
    found = criteria.matching(criteria.read(wanted, (desk.pk,)), scope)
    assert [profile.customer_id for profile in found] == [desk.grace.pk]


# Accords : trente-six mois depuis la dernière venue (RG-ACC-07).


def test_une_venue_recente_garde_l_accord_vivant(desk):
    old = timezone.now() - 40 * 31 * DAY
    ready = desk.customer("Fidèle", values=("fidele@example.test",))
    given = desk.yes(ready, "fidele@example.test")[0]
    ConsentEvent.objects.create(
        customer=desk.customer("Ancien", values=("ancien@example.test",)),
        contact_hash=contacts.digest("ancien@example.test"),
        channel="email",
        purpose="offres",
        legal_entity_id=desk.entity,
        text=given.text,
        decision="accord",
        method="tablette",
        establishment_id=desk.pk,
        occurred_at=old,
    )
    ancient = ConsentEvent.objects.latest("created_at").customer
    assert desk.may(ancient, "ancien@example.test") != "accord"
    profile, _ = CustomerProfile.objects.get_or_create(customer=ancient)
    metric, _ = CustomerMetric.objects.get_or_create(profile=profile, establishment_id=desk.pk)
    CustomerMetric.objects.filter(pk=metric.pk).update(
        last_visit_on=timezone.localdate() - 30 * DAY
    )
    assert desk.may(ancient, "ancien@example.test") == "accord"
    reachable = consents.reachable_at([ancient.pk], purpose="offres", legal_entity_id=desk.entity)
    assert reachable[ancient.pk]["email"] == ["ancien@example.test"]


# Code cité à la réservation, droits et routes.


def test_le_code_cite_compte_dans_le_bilan(client, desk):
    offer = {
        "offer": "Une nuit offerte",
        "offer_conditions": "Pour deux nuits payées",
        "offer_until": timezone.localdate() + 30 * DAY,
    }
    row = desk.launched(**offer)
    h = prepare(desk.tenant)
    made, _ = reservations.create(
        establishment_id=h["eid"],
        customer_id=desk.grace.pk,
        room_type_id=h["type"].pk,
        plan_id=h["plan"].pk,
        source_id=h["source"].pk,
        arrival=h["start"] + 5 * DAY,
        departure=h["start"] + 7 * DAY,
        adults=1,
        idempotency_key="k1",
        campaign_code=f" {row.code.lower()} ",
    )
    assert made.campaign_code == row.code
    assert campaigns.report(row)["bookings"] == 1
    client.force_login(desk.desk.user)
    found = client.get(f"{API}/campaigns/offer", {"code": row.code.lower()}, headers=desk.headers)
    assert found.status_code == 200, found.content
    assert found.json()["offer_conditions"] == "Pour deux nuits payées"
    gone = client.get(f"{API}/campaigns/offer", {"code": "ZZZZZZ"}, headers=desk.headers)
    assert gone.status_code == 404


def test_chacun_son_role(client, desk):
    maker = desk.person("marie", "charge_marketing")
    client.force_login(maker.user)
    body = {
        "name": "Essai",
        "purpose": "offres",
        "contents": {"fr": FR},
        "segment_id": str(desk.segment.pk),
    }
    more = {"content_type": "application/json", "headers": desk.headers}
    made = client.post(f"{API}/campaigns", body, **more)
    assert made.status_code == 201, made.content
    url = f"{API}/campaigns/{made.json()['id']}"
    assert client.get(f"{url}/audience", headers=desk.headers).json()["retenus"] == 1
    options = client.get(f"{API}/campaigns/options", headers=desk.headers).json()
    assert options["sender"] == "offres@hotel.example.com"
    assert options["replaceable"]["prenom"] is True
    seen = client.post(
        f"{API}/mail-preview",
        {"purpose": "offres", "language": "fr", "content": FR},
        **more,
    ).json()
    assert "Un week-end au lac" in seen["html"]
    assert client.get(f"{url}/report", headers=desk.headers).status_code == 404
    assert client.get(f"{API}/mail-sender", headers=desk.headers).status_code == 403
    client.force_login(desk.head.user)
    assert client.get(url, headers=desk.headers).status_code == 200
    assert client.post(f"{url}/submit", {"version": 1}, **more).status_code == 403
    assert client.get(f"{API}/mail-sender", headers=desk.headers).status_code == 200
    client.force_login(desk.desk.user)
    assert client.get(url, headers=desk.headers).status_code == 403


def test_un_essai_a_soi_meme(desk, django_capture_on_commit_callbacks):
    row = desk.draft()
    desk.tenant.user.email = "moi@example.test"
    with django_capture_on_commit_callbacks(execute=True):
        address = campaigns.try_out(row.pk, "fr", desk.tenant.user)
    assert mail.outbox[-1].to == [address]
    assert mail.outbox[-1].subject.startswith("[Essai] ")
    assert not Message.objects.exists()

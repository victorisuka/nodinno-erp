"""SMS et messages automatiques (spécifications du CRM, 7.4 et 7.5 ; lot CRM-L7)."""

import datetime
import re
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.core.models import Notification, User
from apps.core.services import bulk_mail, parameters, sms
from apps.crm.models import (
    Campaign,
    ConsentEvent,
    CustomerFact,
    CustomerProfile,
    DeadContact,
    Message,
    SegmentMember,
    SurveyInvitation,
)
from apps.crm.services import (
    audiences,
    automations,
    campaigns,
    consents,
    contacts,
    returns,
    sendings,
    surveys,
    texting,
)
from apps.socle.services import customers

from .conftest import DAY, FR, PHONE, refused
from .test_campaigns import run, state

pytestmark = pytest.mark.django_db
API = "/api/v1/crm"
THEMES = [{"fr": f, "en": e} for f, e in (("Accueil", "Welcome"), ("Lit", "Bed"), ("Thé", "Tea"))]
SHORT = {
    "subject": "",
    "blocks": [{"kind": "texte", "text": "Bonjour {prenom}, revenez au lac."}],
    "fallbacks": {"prenom": "client"},
}


@pytest.fixture
def outbox(monkeypatch, settings):
    """Les SMS confiés au prestataire simulé."""
    sent = []
    settings.DEBUG, settings.SMS_PROVIDER = True, sms.SIMULATION
    monkeypatch.setitem(sms.PROVIDERS, sms.SIMULATION, sent.append)
    return sent


@pytest.fixture
def phone(desk, outbox):
    """Le canal SMS ouvert, et Grâce qui l'accepte."""
    parameters.update(
        "etablissement", establishment=desk.place, values={texting.SENDER: "HotelLac"}
    )
    desk.yes(desk.grace, PHONE, "sms")
    desk.sent = outbox
    return desk


def set_(house, **values):
    named = {f"crm.sms_{name}": value for name, value in values.items()}
    parameters.update("etablissement", establishment=house.place, values=named)


# Compter les parties : les exemples des spécifications (7.4).


@pytest.mark.parametrize(
    ("text", "characters", "parts", "culprits"),
    [
        ("", 0, 1, ""),
        ("a" * 160, 160, 1, ""),
        ("a" * 161, 161, 2, ""),
        ("a" * 306, 306, 2, ""),
        ("a" * 307, 307, 3, ""),
        ("é" * 160, 160, 1, ""),
        ("a" * 148, 148, 1, ""),
        ("a" * 147 + "ê", 148, 3, "ê"),
        ("a" * 69 + "ç", 70, 1, "ç"),
        ("a" * 70 + "ç", 71, 2, "ç"),
        ("a" * 159 + "€", 161, 2, ""),
        ("a" * 69 + "😀", 71, 2, "😀"),
    ],
)
def test_les_parties_d_un_sms(text, characters, parts, culprits):
    found = sms.size(text)
    assert (found.characters, found.parts, found.culprits) == (characters, parts, culprits)


def test_un_nom_se_plie_a_l_alphabet():
    assert sms.plain("Hôtel d’Été, 5 €") == "Hotel d'Été, 5 €"
    assert sms.plain("Отель") == "Отель"


def test_sans_prestataire_le_canal_reste_ferme(phone, settings):
    row = phone.draft(channel="sms", contents={"fr": SHORT})
    for provider, debug in (("", True), (sms.SIMULATION, False), ("inconnu", True)):
        settings.SMS_PROVIDER, settings.DEBUG = provider, debug
        with refused("SMS_FERME"):
            campaigns.submit(row.pk, version=1)
    with pytest.raises(RuntimeError):
        sms.send(sms.Text(PHONE, "x", "x", "x"), proof=1)
    settings.SMS_PROVIDER, settings.DEBUG = sms.SIMULATION, True
    for name in ("", "ab", "Hôtel", "12345"):
        set_(phone, sender=name)
        with refused("EXPEDITEUR_NON_VERIFIE"):
            campaigns.submit(row.pk, version=1)
    with pytest.raises(ValueError, match="accord"):
        sms.send(sms.Text(PHONE, "x", "x", "x"), proof=None)


def test_une_campagne_par_sms(phone):
    set_(phone, stop_number="1234", price="0.05")
    mail_only = phone.guest("Courriel", "courriel@example.test")
    row = phone.draft(channel="sms", contents={"fr": SHORT})
    size = campaigns.audience(row.pk)
    # L'accord par e-mail ne vaut pas pour le SMS.
    assert size["vises"] == 2 and size["joignables"] == size["retenus"] == 1
    assert size["sms"]["parts"] == size["sms"]["longest"] == 1
    assert size["sms"]["price"] == "0.05" and Decimal(size["sms"]["cost"]) == Decimal("0.05")
    assert "Bonjour Grâce" in size["sms"]["example"]
    campaigns.submit(row.pk, version=1)
    campaigns.launch(row.pk)
    assert run(phone) == 1
    (sent,) = phone.sent
    assert (sent.recipient, sent.sender) == (PHONE, "HotelLac")
    assert (
        sent.text == f"Bonjour Grâce, revenez au lac.\n{sms.plain(phone.place.name)}. STOP au 1234"
    )
    message = Message.objects.get(campaign=row)
    assert (message.channel, message.parts, message.status) == ("sms", 1, "envoye")
    assert message.consent.channel == "sms" and message.customer_id != mail_only.pk
    row.refresh_from_db()
    # Le bilan garde le prix du lancement, et l'audience figée ne garde aucun prénom.
    set_(phone, price="9")
    assert campaigns.report(row)["sms"]["parts"] == 1
    assert Decimal(campaigns.report(row)["sms"]["cost"]) == Decimal("0.05")
    assert "example" not in row.audience["sms"]


def test_le_cas_le_plus_long_et_la_lettre_en_cause(phone):
    long = {**SHORT, "blocks": [{"kind": "texte", "text": "{prenom} " + "a" * 100}]}
    row = phone.draft(channel="sms", contents={"fr": long})
    set_(phone, stop_number="1234")
    # « â » sort de l'alphabet de base : le texte coûte deux SMS. Le nom de l'hôtel, lui, s'y plie.
    found = campaigns.audience(row.pk)["sms"]
    assert found["culprits"] == "â" and found["parts"] == found["longest"] == 2
    assert found["cost"] is None and found["price"] is None
    grace = customers.resolve(phone.grace.pk)
    customers.update(grace.pk, expected_version=grace.version, first_name="Grace")
    found = campaigns.audience(row.pk)["sms"]
    assert found["culprits"] == "" and found["parts"] == 1


def test_sans_numero_stop_le_lien_personnel_sert(phone, client):
    row = phone.draft(channel="sms", contents={"fr": SHORT})
    campaigns.submit(row.pk, version=1)
    campaigns.launch(row.pk)
    foreseen = campaigns.audience(phone.draft(channel="sms", contents={"fr": SHORT}).pk)["sms"]
    run(phone)
    text = phone.sent[0].text
    token = re.search(r"STOP : \S+/mes-preferences/([\w-]+)", text)[1]
    assert sms.size(text).characters == sms.size(foreseen["example"]).characters
    assert client.get(f"{API}/public/preferences/{token}").status_code == 200
    # La désinscription en un clic d'un message SMS retire le SMS, pas l'e-mail.
    assert client.post(f"{API}/public/unsubscribe/{token}").status_code in (200, 204)
    assert phone.may(phone.grace, PHONE, "sms") != "accord"
    assert phone.may(phone.grace) == "accord"


def test_un_sms_est_un_seul_texte(phone):
    row = phone.draft(channel="sms", contents={"fr": FR})
    with refused("CONTENU_SMS"):
        campaigns.submit(row.pk, version=1)


def test_l_essai_part_au_numero_du_compte(phone):
    row = phone.draft(channel="sms", contents={"fr": SHORT})
    user = User.objects.get(pk=phone.tenant.user.pk)
    user.phone = ""
    with refused("NUMERO_ABSENT"):
        campaigns.try_out(row.pk, "fr", user)
    user.phone = "+243820000000"
    assert campaigns.try_out(row.pk, "fr", user) == user.phone
    assert phone.sent[0].recipient == user.phone and not Message.objects.exists()


def test_un_numero_mort_ne_ferme_que_le_sms(phone, monkeypatch):
    def dead(message):
        raise bulk_mail.Refusal(lasting=True)

    monkeypatch.setitem(sms.PROVIDERS, sms.SIMULATION, dead)
    row = phone.draft(channel="sms", contents={"fr": SHORT})
    campaigns.submit(row.pk, version=1)
    campaigns.launch(row.pk)
    run(phone)
    assert state(row, phone.grace) == ("rejete", "adresse")
    assert DeadContact.objects.get().channel == "sms"
    assert campaigns.audience(phone.draft().pk)["retenus"] == 1


def test_stop_retire_le_sms_pour_tous_les_usages(phone, django_capture_on_commit_callbacks):
    phone.yes(phone.grace, PHONE, "sms", "anniversaire")
    phone.yes(phone.grace, PHONE, "messagerie")
    row = phone.draft(channel="sms", contents={"fr": SHORT})
    campaigns.submit(row.pk, version=1)
    campaigns.launch(row.pk)
    run(phone)
    now = timezone.now()
    stop = {"id": "s1", "ref": "", "kind": "stop", "at": now, "from_number": PHONE}
    with django_capture_on_commit_callbacks(execute=True):
        assert returns.receive([{**stop, "from_number": "+243899999999"}]) == 0
        assert returns.receive([stop]) == 1
    assert phone.may(phone.grace, PHONE, "sms") != "accord"
    assert phone.may(phone.grace, PHONE, "sms", "anniversaire") != "accord"
    assert phone.may(phone.grace) == "accord"
    assert phone.may(phone.grace, PHONE, "messagerie") == "accord"
    assert ConsentEvent.objects.filter(method="stop", decision="retrait").exists()
    # Une confirmation, sans offre ; répétée, la demande n'écrit rien de plus au journal.
    assert len(phone.sent) == 2 and "c'est noté" in phone.sent[1].text
    count = ConsentEvent.objects.count()
    returns.receive([stop])
    assert ConsentEvent.objects.count() == count


# Messages automatiques.


@pytest.fixture
def auto(desk):
    desk.yes(desk.grace, purpose="satisfaction")
    desk.yes(desk.grace, purpose="anniversaire")
    today = campaigns.day_at(desk.place)

    def survey(variant="sejour", **more):
        data = {"name": "Avis", "variant": variant, "themes": THEMES, "review_url": "", **more}
        row = surveys.create(desk.pk, data)
        return surveys.activate(row.pk, version=1)

    def fact(customer, kind="stay", ago=1, **more):
        profile, _ = CustomerProfile.objects.get_or_create(customer=customer)
        day = today - ago * DAY
        ref = f"r{CustomerFact.objects.count()}"
        return CustomerFact.objects.create(
            profile=profile, establishment_id=desk.pk, kind=kind, source_module="pms",
            source_ref=ref, occurred_on=day, starts_on=day - DAY, ends_on=day, **more,
        )  # fmt: skip

    def draft(trigger="sejour", **more):
        if trigger in Campaign.AFTER and "survey_id" not in more:
            more["survey_id"] = survey(trigger).pk
        data = {"name": trigger, "trigger": trigger, "contents": {"fr": FR}, **more}
        return campaigns.create(desk.held, desk.pk, data)

    def active(trigger="sejour", since=10, **more):
        row = campaigns.activate(draft(trigger, **more).pk, version=1)
        # En service depuis quelques jours.
        Campaign.objects.filter(pk=row.pk).update(scheduled_at=timezone.now() - since * DAY)
        row.refresh_from_db()
        assert row.status == "en_cours"
        return row

    desk.survey, desk.fact, desk.auto, desk.active = survey, fact, draft, active
    desk.today = today
    return desk


def later(row):
    """Une heure passe : la recherche se refait."""
    Campaign.objects.filter(pk=row.pk).update(filled_at=None)


def test_apres_un_sejour_un_questionnaire_part_le_lendemain(auto, mailoutbox):
    other = auto.guest("Muet", "muet@example.test")  # Offres seulement.
    late = auto.guest("Ancien", "ancien@example.test")
    here = auto.guest("Présent", "present@example.test")
    for customer in (late, here):
        auto.yes(customer, contacts.of(customer)[0].value, purpose="satisfaction")
    auto.fact(other)
    auto.fact(late, ago=9)
    auto.fact(here, ago=0)
    auto.fact(auto.grace)
    row = auto.active()
    assert row.purpose == "satisfaction" and Message.objects.count() == 0
    assert run(auto) == 1
    assert [m.to[0] for m in mailoutbox] == ["grace@example.test"]
    assert "/questionnaire/" in mailoutbox[0].body
    assert "/questionnaire/" in mailoutbox[0].alternatives[0].content
    row.refresh_from_db()
    assert row.status == "en_cours"  # Elle ne finit pas.
    # Le même séjour n'écrit pas deux fois ; le lendemain, le suivant est pris.
    later(row)
    assert run(auto) == 0
    CustomerFact.objects.filter(profile__customer=here).update(
        occurred_on=auto.today - DAY, ends_on=auto.today - DAY
    )
    assert run(auto) == 0  # Une recherche par heure.
    later(row)
    assert run(auto) == 1
    assert SurveyInvitation.objects.count() == 2


def test_un_fait_d_avant_la_mise_en_service_n_ecrit_pas(auto):
    auto.fact(auto.grace, ago=3)
    row = auto.active(since=2)
    assert run(auto) == 0
    Campaign.objects.filter(pk=row.pk).update(scheduled_at=timezone.now() - 5 * DAY, filled_at=None)
    assert run(auto) == 1


def test_un_questionnaire_par_trimestre_dans_le_groupe(auto):
    auto.fact(auto.grace)
    stay = auto.active()
    assert run(auto) == 1
    auto.fact(auto.grace, "visit")
    meal = auto.active("repas")
    assert run(auto) == 0 and not meal.messages.exists()
    Message.objects.filter(campaign=stay).update(sent_at=timezone.now() - 91 * DAY)
    later(meal)
    # Deux messages en trente jours au plus : le premier est ancien.
    assert run(auto) == 1


def test_deux_questionnaires_en_file_un_seul_part(auto):
    auto.fact(auto.grace)
    stay, meal = auto.active(), auto.active("repas")
    now = timezone.now()
    for row in (stay, meal):
        Message.objects.create(
            campaign=row, customer=auto.grace, occasion=f"pms:{row.pk}"[:60], next_attempt_at=now
        )
    Campaign.objects.update(filled_at=now)
    assert run(auto) == 1
    assert set(Message.objects.values_list("reason", flat=True)) == {"", audiences.ASKED}


def test_un_retrait_avant_l_envoi_arrete_le_message(auto):
    auto.fact(auto.grace)
    row = auto.active()
    automations.fill(row, auto.today, auto.today - 5 * DAY, timezone.now())
    consents.withdraw(auto.grace.pk, establishment_id=auto.pk, method="lien")
    assert run(auto) == 0
    assert state(row, auto.grace) == ("ecarte", audiences.NO_CONSENT)


@pytest.mark.parametrize(("ahead", "sent"), [(0, 1), (7, 1), (8, 0), (-1, 0)])
def test_l_anniversaire_sept_jours_avant(auto, ahead, sent):
    day = auto.today + ahead * DAY
    if (day.day, day.month) == (29, 2):
        pytest.skip("29 février")
    CustomerProfile.objects.filter(customer=auto.grace).update(
        birthday_day=day.day, birthday_month=day.month
    )
    row = auto.active("anniversaire")
    assert run(auto) == sent
    later(row)
    assert run(auto) == 0


def test_ne_un_29_fevrier(auto):
    CustomerProfile.objects.filter(customer=auto.grace).update(birthday_day=29, birthday_month=2)
    row = auto.active("anniversaire")
    for day, count in ((datetime.date(2027, 2, 22), 1), (datetime.date(2027, 3, 1), 0)):
        assert len(automations.due_for(row, day, day - DAY)) == count
    found = automations.due_for(row, datetime.date(2028, 2, 23), datetime.date(2028, 1, 1))
    assert found == [(auto.grace.pk, "anniversaire:2028")]


def test_revenez_pour_les_nouveaux_membres_du_segment(auto):
    with refused("SEGMENT_OBLIGATOIRE"):
        campaigns.activate(auto.auto("retour").pk, version=1)
    with refused("LIMITE_OBLIGATOIRE"):
        campaigns.activate(auto.auto("retour", segment_id=auto.segment.pk).pk, version=1)
    old = auto.guest("Ancien", "ancien@example.test")
    SegmentMember.objects.all().delete()
    SegmentMember.objects.create(
        segment=auto.segment, customer=old, entered_at=timezone.now() - DAY
    )
    row = auto.active("retour", segment_id=auto.segment.pk, repeat_days=90)
    member = SegmentMember.objects.create(
        segment=auto.segment, customer=auto.grace, entered_at=timezone.now()
    )
    assert run(auto) == 1 and state(row, auto.grace)[0] == "envoye"
    # Il sort, il revient : pas avant la limite.
    member.left_at = timezone.now()
    member.save()
    SegmentMember.objects.create(
        segment=auto.segment, customer=auto.grace, entered_at=timezone.now()
    )
    later(row)
    assert run(auto) == 0
    Message.objects.update(created_at=timezone.now() - 91 * DAY)
    later(row)
    assert run(auto) == 1


def test_une_nouvelle_version_remplace_l_ancienne(auto):
    first = auto.active()
    auto.fact(auto.grace)
    automations.fill(first, auto.today, auto.today - 5 * DAY, timezone.now())
    copy = campaigns.copy(auto.held, first.pk)
    assert (copy.trigger, copy.survey_id, copy.status) == ("sejour", first.survey_id, "brouillon")
    assert (automations.number(first), automations.number(copy)) == (1, 2)
    with refused("DATE_PASSEE"):
        campaigns.activate(copy.pk, version=1, starts_at=timezone.now() - DAY)
    campaigns.activate(copy.pk, version=1)
    first.refresh_from_db()
    copy.refresh_from_db()
    assert (first.status, copy.status) == ("arretee", "en_cours")
    assert state(first, auto.grace) == ("abandonne", "remplacee")
    # Le séjour que l'ancienne n'a pas traité revient à la nouvelle.
    Campaign.objects.filter(pk=copy.pk).update(scheduled_at=timezone.now() - 5 * DAY)
    assert run(auto) == 1 and state(copy, auto.grace)[0] == "envoye"
    assert (automations.number(first), automations.number(copy)) == (1, 2)


def test_programmer_puis_demarrer(auto):
    row = auto.auto()
    campaigns.activate(row.pk, version=1, starts_at=timezone.now() + DAY)
    run(auto)
    row.refresh_from_db()
    assert row.status == "programmee"
    Campaign.objects.filter(pk=row.pk).update(scheduled_at=timezone.now())
    run(auto)
    row.refresh_from_db()
    assert row.status == "en_cours"
    # Rien à approuver, et une campagne ordinaire ne la montre pas.
    assert row.pk not in {r.pk for r in campaigns.listing(auto.pk)}


def test_le_questionnaire_doit_convenir(auto):
    with refused("QUESTIONNAIRE_AUTRE"):
        auto.auto(survey_id=auto.survey("repas").pk)
    with refused("QUESTIONNAIRE_OBLIGATOIRE"):
        campaigns.activate(auto.auto(survey_id=None).pk, version=1)
    row = auto.active()
    with refused("QUESTIONNAIRE_UTILISE"):
        surveys.archive(row.survey_id, version=2)


def test_une_longue_panne_ne_tue_pas_l_automatisme(auto):
    auto.fact(auto.grace)
    row = auto.active()
    automations.fill(row, auto.today, auto.today - 5 * DAY, timezone.now())
    old = timezone.now() - sendings.OUTAGE_LIMIT
    Campaign.objects.filter(pk=row.pk).update(outage_since=old, retry_at=old)
    run(auto)
    row.refresh_from_db()
    assert row.status == "en_cours" and row.outage_since is None
    assert state(row, auto.grace) == ("abandonne", "panne")
    assert Notification.objects.filter(kind="campaign.abandoned").exists()


def test_une_offre_finie_suspend(auto, monkeypatch):
    offer = {"offer": "Un thé", "offer_conditions": "Sur place", "offer_until": auto.today}
    row = auto.active("anniversaire", **offer)
    run(auto)
    row.refresh_from_db()
    assert row.status == "en_cours"
    monkeypatch.setattr(campaigns, "day_at", lambda place, at=None: auto.today + DAY)
    run(auto)
    row.refresh_from_db()
    assert (row.status, row.note) == ("suspendue", "offre_finie")


def test_fusion_de_deux_sejours(auto):
    """Deux séjours, deux messages : la fiche gardée garde les deux."""
    twin = auto.guest("Double", "double@example.test")
    row = auto.active()
    for customer in (auto.grace, twin):
        Message.objects.create(
            campaign=row, customer=customer, occasion=f"pms:{customer.pk}", next_attempt_at=None
        )
    customers.merge(auto.grace.pk, twin.pk)
    assert row.messages.filter(customer=auto.grace).count() == 2


def test_par_l_api(auto, client):
    client.force_login(User.objects.get(pk=auto.tenant.user.pk))
    call = {"content_type": "application/json", "headers": auto.headers}
    body = {
        "name": "Après séjour",
        "trigger": "sejour",
        "survey_id": str(auto.survey().pk),
        "contents": {"fr": FR},
    }
    made = client.post(f"{API}/automations", body, **call)
    assert made.status_code == 201, made.content
    row = made.json()
    assert (row["number"], row["survey"], row["purpose"]) == (1, "Avis", "satisfaction")
    url = f"{API}/automations/{row['id']}"
    changed = client.put(url, {**body, "name": "Merci", "version": 1}, **call)
    assert changed.status_code == 200, changed.content
    assert client.get(f"{API}/campaigns/{row['id']}", headers=auto.headers).status_code == 404
    done = client.post(f"{url}/activate", {"version": changed.json()["version"]}, **call)
    assert done.status_code == 200 and done.json()["status"] == "en_cours", done.content
    assert client.get(f"{url}/report", headers=auto.headers).json()["sent"] == 0
    shown = client.post(
        f"{API}/mail-preview",
        {
            "purpose": "satisfaction", "language": "fr", "content": SHORT, "channel": "sms",
            "trigger": "sejour",
        },
        **call,
    )  # fmt: skip
    assert shown.status_code == 200, shown.content
    found = shown.json()["sms"]
    assert "/questionnaire/" in found["text"] and found["parts"] >= 1

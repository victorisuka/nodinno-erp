"""Questionnaires et avis (spécifications du CRM, section 9 ; lot CRM-L7)."""

import datetime
import json

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import InvalidLink
from apps.core.models import Notification, User
from apps.core.services import modules
from apps.crm.models import (
    Campaign,
    Complaint,
    Message,
    Review,
    Survey,
    SurveyInvitation,
    SurveyResponse,
)
from apps.crm.services import contacts, criteria, dossier, reviews, surveys
from apps.socle.services import customers

from .conftest import DAY, refused

pytestmark = pytest.mark.django_db
API = "/api/v1/crm"
THEMES = [{"fr": f, "en": e} for f, e in (("Accueil", "Welcome"), ("Lit", "Bed"), ("Thé", "Tea"))]


@pytest.fixture
def asking(desk):
    def survey(active=True, **more):
        data = {"name": "Séjour", "variant": "sejour", "themes": THEMES, **more}
        row = surveys.create(desk.pk, data)
        return surveys.activate(row.pk, version=1) if active else row

    def invite(customer=None, row=None):
        """Un lien personnel, comme l'envoi le crée."""
        now = timezone.now()
        campaign = Campaign.objects.create(
            establishment_id=desk.pk, name="Merci", purpose="satisfaction", trigger="sejour",
            code=f"C{Campaign.objects.count()}", survey=row or desk.row, scheduled_at=now,
        )  # fmt: skip
        customer = customer or desk.grace
        value = contacts.of(customer)[0].value
        proof = desk.yes(customer, value, purpose="satisfaction")[0]
        message = Message.objects.create(
            campaign=campaign, customer=customer, status="envoye", sent_at=now, consent=proof
        )
        return surveys.invite(message, campaign.survey, "fr").rsplit("/", 1)[1]

    desk.row, desk.survey, desk.invite = survey(), survey, invite
    return desk


def say(token, score=9, notes=(5, 4, None), **more):
    return surveys.answer(token, score=score, notes=list(notes), language="fr", **more)


def test_un_questionnaire_se_compose_puis_se_fige(asking):
    empty = [{"fr": "Accueil", "en": ""}, {"fr": "", "en": "Bed"}, {"fr": "Thé", "en": ""}]
    row = asking.survey(active=False, themes=empty)
    with refused("THEMES_OBLIGATOIRES"):
        surveys.activate(row.pk, version=1)
    data = {"name": " Séjour  d'été ", "themes": THEMES, "review_url": "http://x"}
    with refused("LIEN_INVALIDE"):
        surveys.update(row.pk, version=1, data=data)
    data["review_url"] = "https://avis.example.com/lac"
    row = surveys.update(row.pk, version=1, data=data)
    row = surveys.activate(row.pk, version=2)
    assert row.name == "Séjour d'été"
    with refused("QUESTIONNAIRE_FIGE"):
        surveys.update(row.pk, version=3, data={**data, "themes": list(reversed(THEMES))})
    row = surveys.update(row.pk, version=3, data={**data, "review_url": ""})
    with pytest.raises(DatabaseError), transaction.atomic():
        Survey.objects.filter(pk=row.pk).update(themes=[])
    copy = surveys.copy(row.pk)
    assert copy.status == "brouillon" and copy.token != row.token
    surveys.archive(copy.pk, version=1)
    assert not Survey.objects.filter(pk=copy.pk).exists()


def test_un_lien_personnel_sert_une_fois(asking, client):
    token = asking.invite()
    seen = client.get(f"{API}/public/surveys/{token}")
    assert seen.status_code == 200 and seen["Cache-Control"] == "no-store"
    body = seen.json()
    assert body["themes"] == ["Accueil", "Lit", "Thé"] and body["personal"]
    assert "Grâce" not in seen.content.decode()
    english = client.get(f"{API}/public/surveys/{token}", headers={"Accept-Language": "en"})
    assert english.json()["themes"] == ["Welcome", "Bed", "Tea"]
    answer = {"score": 10, "notes": [5, None, 3], "comment": " Merci "}
    sent = client.post(f"{API}/public/surveys/{token}", answer, content_type="application/json")
    assert sent.status_code == 201, sent.content
    row = SurveyResponse.objects.get()
    assert (row.customer, row.comment, row.second) == (asking.grace, "Merci", None)
    assert client.get(f"{API}/public/surveys/{token}").json()["answered"]
    with refused("DEJA_REPONDU"):
        say(token)
    for bad in ({"score": 11}, {"score": -1}, {"notes": [6, 1, 1]}, {"notes": [1]}, {}):
        wrong = {**answer, **bad} if bad else {}
        sent = client.post(f"{API}/public/surveys/{token}", wrong, content_type="application/json")
        assert sent.status_code == 400


def test_un_lien_dure_trente_jours(asking):
    token = asking.invite()
    SurveyInvitation.objects.update(expires_at=timezone.now() - datetime.timedelta(minutes=1))
    for call in (lambda: surveys.public_view(token, "fr"), lambda: say(token), lambda: say("rien")):
        with pytest.raises(InvalidLink):
            call()


def test_le_qr_code_ne_demande_ni_accord_ni_nom(asking):
    token = asking.row.token
    found = surveys.public_view(token, "fr")
    assert not found["personal"] and not found["answered"]
    say(token, signature=" Paul ")
    say(token)
    rows = list(SurveyResponse.objects.order_by("created_at"))
    assert [row.signature for row in rows] == ["Paul", ""]
    assert all(row.customer_id is None for row in rows)
    personal = asking.invite()
    surveys.archive(asking.row.pk, version=2)
    with pytest.raises(InvalidLink):
        say(token)
    # Un lien déjà reçu reste bon.
    assert say(personal, signature="Paul") == {"review_url": ""}
    assert SurveyResponse.objects.get(customer=asking.grace).signature == ""


def test_sans_le_module_la_page_se_ferme(asking):
    modules.read_only(asking.pk, "crm")
    with pytest.raises(InvalidLink):
        surveys.public_view(asking.row.token, "fr")


def test_l_invitation_a_publier_est_la_meme_pour_tous(asking):
    """K12 : une note basse la reçoit aussi."""
    url = "https://avis.example.com/lac"
    row = asking.survey(review_url=url)
    assert {say(row.token, score=n)["review_url"] for n in range(11)} == {url}


def test_le_score_des_specifications(asking):
    """50 réponses : 30 de 9 ou 10, 10 de 0 à 6 → +40."""
    for score, count in ((10, 15), (9, 15), (8, 5), (7, 5), (6, 5), (0, 5)):
        for _ in range(count):
            say(asking.row.token, score=score, notes=(4, None, None))
    asking.invite()
    say(asking.invite(), score=10, notes=(None, None, None))
    found = surveys.results(asking.row, months=12)
    assert (found["count"], found["score"], found["weak"]) == (51, 41, False)
    # Le QR code n'entre pas dans le taux de réponse.
    assert (found["delivered"], found["answered"]) == (2, 1)
    assert found["themes"][0] == {"label": "Accueil", "average": 4.0, "count": 50}
    assert found["themes"][1]["average"] is None
    assert [row["count"] for row in found["months"]] == [51]
    first = SurveyResponse.objects.filter(score=0).first()
    surveys.hide(SurveyResponse, first.pk, reason="Injurieux")
    # Masquée, sa note reste comptée (RG-AVI-01).
    assert surveys.results(asking.row, months=12)["score"] == 41
    other = asking.survey()
    empty = surveys.results(other, months=12)
    assert (empty["score"], empty["weak"], empty["count"]) == (None, True, 0)
    say(other.token, score=9)
    assert surveys.nps({"count": 50, "promoters": 30, "detractors": 10}) == 40


def test_une_note_basse_propose_une_reclamation(asking):
    say(asking.row.token, score=6)
    say(asking.row.token, score=7, comment="Bien")
    assert not Notification.objects.filter(kind="review.low").exists()
    say(asking.invite(), score=6, comment="Trop de bruit")
    assert Notification.objects.filter(kind="review.low").exists()
    row = SurveyResponse.objects.get(comment="Trop de bruit")
    assert surveys.to_propose(row) and not Complaint.objects.exists()
    what = {
        "establishment_id": asking.pk, "origin": "enquete", "body": row.comment,
        "place": "Séjour", "who": "",
    }  # fmt: skip
    made = surveys.complain(SurveyResponse, row.pk, **what)
    assert (made.origin, made.customer_id) == ("enquete", asking.grace.pk)
    with refused("RECLAMATION_EXISTANTE"):
        surveys.complain(SurveyResponse, row.pk, **what)


def test_une_reponse_ne_se_modifie_pas(asking):
    say(asking.row.token, comment="Bien")
    for change in ({"score": 1}, {"comment": "Mal"}, {"first": 1}):
        with pytest.raises(DatabaseError), transaction.atomic():
            SurveyResponse.objects.update(**change)
    with pytest.raises(DatabaseError), transaction.atomic():
        SurveyResponse.objects.all().delete()
    row = SurveyResponse.objects.get()
    with refused("MOTIF_OBLIGATOIRE"):
        surveys.hide(SurveyResponse, row.pk, reason=" ")
    surveys.hide(SurveyResponse, row.pk, reason="Injurieux")
    with refused("AVIS_MASQUE"):
        surveys.hide(SurveyResponse, row.pk, reason="Injurieux")


# Avis publics.


def review(house, **more):
    data = {"platform": "Google", "published_on": timezone.localdate(), "rating": 2, "scale": 5}
    return reviews.create(house.pk, {**data, **more})


def test_un_avis_saisi(desk):
    row = review(desk, body="Bruyant", author="Paul", customer_id=desk.grace.pk)
    assert reviews.negative(row) and row.customer == desk.grace
    with refused("AVIS_EXISTANT"):
        review(desk, body=" Bruyant", author="paul")
    for code, bad in (
        ("NOTE_INVALIDE", {"rating": 6}),
        ("NOTE_INVALIDE", {"scale": 20}),
        ("DATE_IMPOSSIBLE", {"published_on": timezone.localdate() + 2 * DAY}),
        ("PLATEFORME_OBLIGATOIRE", {"platform": " "}),
        ("LIEN_INVALIDE", {"url": "javascript:alert(1)"}),
    ):
        with refused(code):
            review(desk, **bad)
    assert not reviews.negative(review(desk, rating=4, body="Bien"))
    assert not reviews.negative(review(desk, rating=2))
    assert reviews.negative(review(desk, rating=6, scale=10, body="Moyen"))
    summary = {(r["platform"], r["scale"]): r["count"] for r in reviews.summary(desk.pk)}
    assert summary == {("Google", 5): 3, ("Google", 10): 1}
    with refused("DATE_IMPOSSIBLE"):
        reviews.answer(row.pk, body="Pardon", answered_on=row.published_on - DAY)
    reviews.answer(row.pk, body="Pardon", answered_on=timezone.localdate())
    assert row.pk not in {r.pk for r in reviews.listing(desk.pk, waiting=True)}
    with pytest.raises(DatabaseError), transaction.atomic():
        Review.objects.filter(pk=row.pk).update(rating=5)


FILE = """Plateforme;Date;Note;Sur;Texte;Auteur;Réponse
Booking;12/03/2026;8,5;10;Très bien;Anna;Merci
Google;2026-03-13;2;;Bruyant;;
Google;2026-03-13;2;5;Bruyant;;
Google;hier;2;5;;;
Google;13/03/2026;7;5;;;
"""


def test_importer_des_avis(desk):
    content = FILE.encode()
    report = reviews.load(desk.pk, content)
    assert [r["status"] for r in report] == [
        "a_ajouter", "a_ajouter", "deja_connu", "refuse", "refuse",
    ]  # fmt: skip
    assert "hier" in report[3]["message"] and not Review.objects.exists()
    reviews.load(desk.pk, content, confirm=True)
    again = reviews.load(desk.pk, content, confirm=True)
    assert Review.objects.count() == 2 and again[0]["status"] == "deja_connu"
    booking = Review.objects.get(platform="Booking")
    assert (float(booking.rating), booking.scale, booking.answer) == (8.5, 10, "Merci")
    assert booking.pk not in {r.pk for r in reviews.listing(desk.pk, waiting=True)}
    with refused("IMPORT_INVALIDE"):
        reviews.load(desk.pk, b"Plateforme;Note\nGoogle;3\n")


# Vie de la fiche.


def test_fusion_anonymisation_et_dossier(asking):
    twin = asking.customer("Double", values=("double@example.test",))
    say(asking.invite(), score=3, comment="Je suis Grâce")
    review(asking, body="Bruyant", author="Grâce M.", customer_id=twin.pk)
    customers.merge(asking.grace.pk, twin.pk)
    lines = dossier.content(asking.grace, asking.place)["opinions"]
    assert {line[2] for line in lines} == {"Je suis Grâce", "Bruyant"}
    assert any("3/10, Accueil 5/5" in line[1] for line in lines)
    customers.anonymise(asking.grace.pk)
    answer, public = SurveyResponse.objects.get(), Review.objects.get()
    assert (answer.customer, answer.comment, answer.score) == (None, "", 3)
    assert (public.customer, public.body, public.author) == (None, "", "")
    assert not SurveyInvitation.objects.exclude(customer=None).exists()


def test_un_segment_par_la_note_donnee(asking):
    happy = asking.guest("Content", "content@example.test")
    say(asking.invite(), score=4)
    say(asking.invite(happy), score=9)

    def found(op, value):
        row = {"criterion": "score", "op": op, "value": value}
        rule = {"match": "all", "groups": [{"match": "all", "exclude": False, "criteria": [row]}]}
        scope = criteria.Scope((asking.pk,), timezone.localdate())
        rows = criteria.matching(criteria.read(rule, (asking.pk,)), scope)
        return {row.customer_id for row in rows}

    assert found("at_most", 6) == {asking.grace.pk}
    assert found("at_least", 9) == {happy.pk}


def test_l_affiche_est_un_pdf(asking):
    name, content = surveys.poster(asking.row.pk)
    assert name.endswith(".pdf") and content.startswith(b"%PDF")
    with refused("QUESTIONNAIRE_INACTIF"):
        surveys.poster(asking.survey(active=False).pk)


def test_par_l_api(asking, client):
    client.force_login(User.objects.get(pk=asking.head.user_id))
    call = {"content_type": "application/json", "headers": asking.headers}
    say(asking.invite(), score=2, comment="Froid")
    seen = client.get(f"{API}/survey-responses?low=true", headers=asking.headers)
    assert seen.status_code == 200, seen.content
    rows = seen.json()["results"]
    assert rows[0]["to_propose"] and rows[0]["themes"][0] == {"label": "Accueil", "note": 5}
    url = f"{API}/survey-responses/{rows[0]['id']}"
    made = client.post(f"{url}/complaint", {}, **call)
    assert made.status_code == 201, made.content
    assert made.json()["number"]
    hidden = client.post(f"{url}/hide", {"reason": "Injurieux"}, **call).json()
    assert hidden["hidden"] and hidden["comment"] == "" and hidden["score"] == 2
    body = {"platform": "Google", "published_on": "2026-03-01", "rating": "2.0", "scale": 5}
    made = client.post(f"{API}/reviews", {**body, "body": "Bof"}, **call)
    assert made.status_code == 201, made.content
    found = client.get(f"{API}/reviews/summary", headers=asking.headers).json()
    assert found == [{"platform": "Google", "scale": 5, "count": 1, "average": 2.0}]
    poster = client.get(f"{API}/surveys/{asking.row.pk}/poster", headers=asking.headers)
    assert poster["Content-Type"] == "application/pdf"
    results = client.get(f"{API}/surveys/{asking.row.pk}/results", headers=asking.headers)
    assert results.json()["score"] == -100, json.dumps(results.json())
    # La réception ne lit pas les avis.
    client.force_login(User.objects.get(pk=asking.desk.user_id))
    assert client.get(f"{API}/reviews", headers=asking.headers).status_code == 403


def test_une_autre_organisation_ne_voit_rien(asking, tenants):
    review(asking)
    say(asking.row.token)
    with tenant_context(organisation_id=tenants[1].organisation.id):
        for model in (Survey, SurveyInvitation, SurveyResponse, Review):
            assert not model.objects.exists()


def test_le_tableau_de_bord_resume_les_avis(asking):
    token = asking.row.token
    say(token, score=3, comment="Bruit")
    review(asking)
    found = surveys.lately(asking.pk, since=timezone.now() - datetime.timedelta(days=90))
    assert (found["count"], found["weak"], found["score"]) == (1, True, -100)
    assert (found["to_read"], found["to_answer"]) == (1, 1)
    later = surveys.lately(asking.pk, since=timezone.now() + DAY)
    assert (later["count"], later["score"]) == (0, None)

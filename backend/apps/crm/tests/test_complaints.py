"""Réclamations et tableau de bord (spécifications du CRM, 9.4 à 9.7 ; lot CRM-L4)."""

import datetime
import io
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone
from PIL import Image

from apps.core.models import Approval, AuditLog, DomainEvent, Notification, Role
from apps.core.services import approvals, domain_events, modules, parameters, rights
from apps.core.services.legal_entities import VersionConflict
from apps.crm.complaint_views import ComplaintSerializer
from apps.crm.models import Complaint, ComplaintPhoto, ComplaintStep
from apps.crm.services import complaints, dashboard, dossier, profiles
from apps.maintenance.models import Family, Request
from apps.maintenance.services import locations
from apps.pms.services import history as hotel
from apps.socle.services import customers

from .conftest import EMAIL, acting, refused

pytestmark = pytest.mark.django_db
D = Decimal
MINUTE, HOUR, DAY = (datetime.timedelta(**{unit: 1}) for unit in ("minutes", "hours", "days"))
API = "/api/v1/crm"


@pytest.fixture
def desk(house):
    """L'accueil ouvre, la relation client traite, la direction tranche."""
    house.grace = house.customer()
    house.boss = house.person("max", "directeur")
    return house


def tell(house, by=None, **values):
    values = {
        "description": "La douche est froide",
        "place": "Chambre 104",
        "customer_id": house.grace.pk,
        **values,
    }
    with acting(by or house.desk):
        return complaints.create(house.pk, **values)


def fresh(row):
    return Complaint.objects.get(pk=row.pk)


def do(house, name, row, by=None, **values):
    with acting(by or house.head):
        return getattr(complaints, name)(row.pk, version=fresh(row).version, **values)


def taken(house, **values):
    return do(house, "assign", tell(house, **values))


def answered(house, **values):
    row = taken(house, **values)
    do(house, "act", row, body="Ballon remplacé")
    return do(house, "reply", row, channel="telephone", body="L'eau chaude est revenue.")


def solved(house, **values):
    return do(house, "resolve", answered(house, **values), category="technique", cause="Ballon usé")


def told(member, kind=""):
    rows = Notification.objects.filter(membership=member.pk, kind__startswith="complaint.")
    return sorted(k.removeprefix("complaint.") for k in rows.values_list("kind", flat=True))


def held(member):
    return rights.for_membership(member.pk)


# Ouvrir.


def test_trois_champs_suffisent_et_le_dossier_a_son_numero_et_ses_delais(desk):
    row = tell(desk)
    assert row.number.startswith("REC-") and row.number.endswith("-00001")
    assert (row.priority, row.status, row.owner_id) == ("normale", "ouverte", None)
    assert row.accept_due_at - row.clock_at == HOUR
    assert row.reply_due_at - row.clock_at == 12 * HOUR
    assert told(desk.head) == ["opened"] and told(desk.boss) == ["opened"]
    assert told(desk.desk) == []
    # Ni le nom du client ni ce qu'il a dit ne sortent du dossier.
    outside = [
        *Notification.objects.values_list("params", flat=True),
        *AuditLog.objects.filter(action="complaint.create").values_list("after", flat=True),
        *DomainEvent.objects.filter(kind="crm.complaint_opened").values_list("payload", flat=True),
    ]
    assert len(outside) >= 4
    assert "douche" not in str(outside) and "Mbuyi" not in str(outside)


def test_il_faut_dire_quoi_qui_et_ou(desk):
    with refused("TEXTE_OBLIGATOIRE"):
        tell(desk, description="  ")
    with refused("TEXTE_OBLIGATOIRE"):
        tell(desk, place="")
    with refused("CLIENT_A_PRECISER"):
        tell(desk, customer_id=None)
    row = tell(desk, customer_id=None, contact_name="Un visiteur du bar")
    assert (row.customer_id, row.contact_name) == (None, "Un visiteur du bar")


@pytest.mark.parametrize(
    ("said", "priority", "accept", "reply"),
    [
        ({"danger": True}, "critique", 10 * MINUTE, HOUR),
        ({"reserved": True}, "critique", 10 * MINUTE, HOUR),
        ({"blocking": True}, "haute", 15 * MINUTE, 2 * HOUR),
        ({"blocking": True, "present": False}, "basse", None, None),
    ],
)
def test_la_gravite_fixe_la_priorite(desk, said, priority, accept, reply):
    row = tell(desk, **said)
    assert row.priority == priority
    if accept:
        assert (row.accept_due_at - row.clock_at, row.reply_due_at - row.clock_at) == (
            accept,
            reply,
        )
    if priority == "critique":
        assert told(desk.boss) == ["critical"]


def test_les_jours_ouvres_sautent_le_samedi_et_le_dimanche():
    friday = datetime.datetime(2026, 12, 25, 18, 0, tzinfo=datetime.UTC)
    assert complaints.working_days(friday, 1) == friday + 3 * DAY
    assert complaints.working_days(friday, 3) == friday + 5 * DAY
    assert complaints.working_days(friday + DAY, 1) == friday + 3 * DAY


def test_chaque_etablissement_choisit_ses_delais(desk):
    parameters.update(
        "etablissement",
        values={"crm.complaint_normale_accept_minutes": 20},
        establishment=desk.place,
    )
    row = tell(desk)
    assert row.accept_due_at - row.clock_at == 20 * MINUTE


# Traiter.


def test_le_parcours_complet_jusqu_a_la_cloture(desk):
    row = tell(desk)
    with refused("RECLAMATION_SANS_RESPONSABLE"):
        do(desk, "reply", row, channel="telephone", body="Bonjour")
    do(desk, "assign", row)
    with refused("DEJA_RESPONSABLE"):
        do(desk, "assign", row)
    with refused("RECLAMATION_INCOMPLETE") as error:
        do(desk, "resolve", row, category="technique", cause="")
    assert "la cause, une action, la réponse" in str(error.value.detail)
    do(desk, "act", row, body="Ballon remplacé")
    do(desk, "reply", row, channel="de_vive_voix", body="C'est réparé.")
    with refused("RECLAMATION_CLOSE"):
        do(desk, "close", row)
    do(desk, "resolve", row, category="technique", cause="Ballon usé")
    row = do(desk, "close", row)
    assert (row.status, row.in_time) == ("close", True)
    assert list(row.steps.order_by("created_at").values_list("kind", flat=True)) == [
        "ouverture",
        "prise_en_charge",
        "action",
        "reponse",
        "resolution",
        "cloture",
    ]
    with refused("RECLAMATION_CLOSE"):
        do(desk, "act", row, body="Trop tard")
    assert DomainEvent.objects.filter(kind="crm.complaint_closed").count() == 1


def test_un_ecran_depasse_n_ecrit_rien(desk):
    row = taken(desk)
    with acting(desk.head), pytest.raises(VersionConflict):
        complaints.act(row.pk, version=1, body="Ballon remplacé")


def test_la_reponse_par_e_mail_part_au_client(desk, mailoutbox, django_capture_on_commit_callbacks):
    row = taken(desk)
    with django_capture_on_commit_callbacks(execute=True):
        do(desk, "reply", row, channel="email", body="Toutes nos excuses.")
    (mail,) = mailoutbox
    assert mail.to == [EMAIL] and row.number in mail.subject
    assert "Toutes nos excuses." in mail.body and "douche" not in mail.body
    other = taken(desk, customer_id=None, contact_name="Un passant")
    with refused("CONTACT_INJOIGNABLE"):
        do(desk, "reply", other, channel="email", body="Toutes nos excuses.")
    assert fresh(other).status == "prise_en_charge"


def test_la_reouverture_garde_le_numero_et_repart_de_maintenant(desk):
    row = do(desk, "close", solved(desk))
    before = row.number
    row = do(desk, "reopen", row, reason="L'eau est encore froide")
    assert (row.number, row.status, row.reopened) == (before, "prise_en_charge", 1)
    assert row.owner_id == desk.head.user_id
    assert row.reply_due_at > timezone.now() + 11 * HOUR
    assert (row.replied_at, row.closed_at, row.in_time) == (None, None, True)
    with refused("RECLAMATION_INCOMPLETE"):
        do(desk, "resolve", row, category="technique", cause="Ballon usé")


def test_la_personne_mise_en_cause_ne_traite_ni_ne_lit(desk):
    row = tell(desk)
    base = {"category": "service", "priority": "normale", "place": "Accueil", "reserved": False}
    base["customer_id"] = desk.grace.pk
    do(desk, "edit", row, by=desk.boss, implicated_id=desk.head.user_id, **base)
    with refused("PERSONNE_MISE_EN_CAUSE"):
        do(desk, "assign", row)
    with refused("RESPONSABLE_REFUSE"):
        do(desk, "assign", row, by=desk.boss, owner_id=desk.head.user_id)
    seen = complaints.readable(held(desk.head), desk.head.user_id, desk.pk)
    assert not seen.exists()
    Notification.objects.all().delete()
    do(desk, "assign", row, by=desk.boss)
    do(desk, "escalate", row, by=desk.boss, reason="Grave")
    assert told(desk.head) == []
    # Son nom ne part pas chez le client.
    for text in ("Carla ne recommencera pas", "carla, notre responsable, regrette"):
        with refused("EMPLOYE_CITE"):
            do(desk, "reply", row, by=desk.boss, channel="telephone", body=text)
    with refused("PERSONNE_MISE_EN_CAUSE"):
        do(desk, "edit", row, by=desk.boss, implicated_id=desk.boss.user_id, **base)


def test_la_direction_repond_seule_aux_dossiers_reserves(desk):
    row = taken(desk, reserved=True)
    with refused("REPONSE_RESERVEE"):
        do(desk, "reply", row, channel="telephone", body="Nous vous indemniserons.")
    base = {"category": "", "place": "Escalier", "customer_id": desk.grace.pk}
    with refused("REPONSE_RESERVEE"):
        do(desk, "edit", row, reserved=False, priority="normale", **base)
    with refused("PRIORITE_IMPOSEE"):
        do(desk, "edit", row, reserved=True, priority="basse", **base)
    row = do(
        desk, "reply", row, by=desk.boss, channel="telephone", body="Je m'en occupe.", directs=True
    )
    assert row.status == "repondue"


def test_changer_la_priorite_recalcule_les_delais_depuis_l_ouverture(desk):
    row = taken(desk)
    row = do(
        desk,
        "edit",
        row,
        category="bruit",
        priority="critique",
        place="Chambre 104",
        reserved=False,
        customer_id=desk.grace.pk,
    )
    assert row.reply_due_at - row.clock_at == HOUR
    assert told(desk.boss) == ["critical", "opened"]


# Le temps qui passe.


def test_sans_responsable_le_dossier_monte_a_la_direction(desk):
    row = tell(desk)
    Notification.objects.all().delete()
    assert complaints.follow(row.accept_due_at) == 0
    late = row.accept_due_at + MINUTE
    assert complaints.follow(late) == 1
    assert complaints.follow(late) == 0
    assert told(desk.boss) == ["unassigned"] and told(desk.head) == ["unassigned"]
    assert fresh(row).escalated_at is not None
    assert DomainEvent.objects.filter(kind="crm.complaint_escalated").count() == 1


def test_une_reponse_en_retard_previent_la_relation_client_puis_la_direction(desk):
    row = taken(desk)
    Notification.objects.all().delete()
    late = row.reply_due_at + MINUTE
    assert complaints.follow(late) == 1
    assert complaints.follow(late + 59 * MINUTE) == 0
    assert told(desk.head) == ["late"]
    assert complaints.follow(late + HOUR) == 1
    assert complaints.follow(late + 2 * HOUR) == 0
    assert row.steps.filter(kind="escalade", detail="reponse", author=None).count() == 1
    assert "late" in told(desk.boss)


def test_une_reponse_tardive_reste_comptee_en_retard(desk):
    row = taken(desk)
    Complaint.objects.filter(pk=row.pk).update(reply_due_at=timezone.now() - HOUR)
    assert do(desk, "reply", row, channel="telephone", body="Pardon.").in_time is False


def test_sept_jours_sans_nouvelle_closent_le_dossier(desk):
    row = solved(desk)
    assert complaints.follow(row.resolved_at + 7 * DAY - MINUTE) == 0
    assert complaints.follow(row.resolved_at + 7 * DAY) == 1
    row = fresh(row)
    assert row.status == "close"
    assert row.steps.get(kind="cloture").detail == "sans_nouvelle"


def test_la_reception_sait_le_matin_qu_un_client_mecontent_s_en_va(desk, monkeypatch):
    row = taken(desk)
    leaving = [(desk.grace.pk, "RES-1", "104")]
    monkeypatch.setattr(hotel, "leaving", lambda place, day: leaving)
    Notification.objects.all().delete()
    morning = timezone.now().replace(hour=8, minute=0) + DAY
    Complaint.objects.update(reply_due_at=morning + DAY)
    assert complaints.follow(morning.replace(hour=23)) == 0
    assert complaints.follow(morning) == 1
    assert complaints.follow(morning + HOUR) == 0
    assert told(desk.desk) == ["departure"]
    note = Notification.objects.get(kind="complaint.departure", membership=desk.desk.pk)
    assert note.params == {"number": row.number, "room": "104"}


# Gestes commerciaux.


@pytest.fixture
def circuit(desk):
    approvals.set_policy(
        "complaint_gesture",
        None,
        [{"up_to": None, "steps": [Role.objects.get(code="directeur").pk]}],
        version=0,
        actor=desk.rights,
    )
    return desk


def offer(house, row, amount="40", **values):
    values = {"kind": "remise", "reason": "Deux nuits sans eau chaude", **values}
    return do(house, "ask_gesture", row, amount=amount, **values)


@pytest.mark.parametrize(("answer", "status"), [("approuve", "accorde"), ("refuse", "refuse")])
def test_un_geste_attend_l_accord_de_la_direction(circuit, answer, status):
    row = answered(circuit)
    row = offer(circuit, row)
    with refused("GESTE_EN_ATTENTE"):
        offer(circuit, row)
    with refused("GESTE_EN_ATTENTE"):
        do(circuit, "resolve", row, category="technique", cause="Ballon usé")
    gesture = row.gestures.get()
    with acting(circuit.head), refused("GESTE_CLOS"):
        complaints.end_gesture(gesture.pk, reference="FAC-1")
    pending = Approval.objects.get(kind="complaint_gesture")
    assert (pending.amount, pending.object_id, pending.reference) == (40, row.pk, row.number)
    with acting(circuit.boss):
        approvals.decide(pending.pk, answer, membership_id=circuit.boss.pk, comment="Vu")
    gesture.refresh_from_db()
    assert gesture.status == status
    assert "gesture_decided" in told(circuit.head)
    if status == "accorde":
        with acting(circuit.head):
            with refused("REFERENCE_OBLIGATOIRE"):
                complaints.end_gesture(gesture.pk, reference=" ")
            complaints.end_gesture(gesture.pk, reference="FAC-2026-7")
        gesture.refresh_from_db()
        assert (gesture.status, gesture.reference) == ("fait", "FAC-2026-7")


def test_sous_le_seuil_choisi_le_geste_est_accorde_aussitot(circuit):
    parameters.update(
        "etablissement", values={"crm.gesture_approval_from": "50"}, establishment=circuit.place
    )
    row = offer(circuit, taken(circuit), amount="50")
    assert row.gestures.get().status == "accorde" and not Approval.objects.exists()
    row = offer(circuit, row, amount="50.01")
    assert Approval.objects.get().status == "en_attente"
    waiting = row.gestures.get(status="a_approuver")
    with acting(circuit.head):
        complaints.end_gesture(waiting.pk, dropped=True)
    assert Approval.objects.get().status == "annulee"


def test_la_personne_mise_en_cause_n_accorde_pas_le_geste(circuit):
    row = taken(circuit)
    values = {"category": "service", "priority": "normale", "place": "Bar", "reserved": False}
    values |= {"customer_id": circuit.grace.pk, "implicated_id": circuit.boss.user_id}
    do(circuit, "edit", row, **values)
    offer(circuit, row)
    with acting(circuit.boss), refused("AUTO_APPROBATION"):
        approvals.decide(Approval.objects.get().pk, "approuve", membership_id=circuit.boss.pk)


# Maintenance.


def test_la_panne_reparee_revient_au_responsable_du_dossier(desk):
    row = taken(desk)
    base = {"description": "Pas d'eau chaude", "blocking": False}
    with refused("MODULE_INACTIF"):
        do(desk, "repair", row, location_id=row.pk, family_id=row.pk, **base)
    modules.subscribe("maintenance", starts_on=datetime.date(2020, 1, 1))
    modules.activate(desk.pk, "maintenance")
    where = {
        "location_id": locations.create(desk.pk, name="104", kind="local", parent_id=None).pk,
        "family_id": Family.objects.filter(establishment_id=desk.pk).first().pk,
    }
    row = do(desk, "repair", row, **where, **base)
    made = Request.objects.get()
    assert (made.source_module, made.source_ref) == ("crm", str(row.pk))
    assert row.repair_ref == made.number and "Mbuyi" not in made.description
    with refused("DEMANDE_EXISTANTE"):
        do(desk, "repair", row, **where, **base)
    event = SimpleNamespace(payload={"source_module": "crm", "source_ref": str(row.pk)})
    complaints.on_repaired(event)
    complaints.on_repaired(event)
    assert row.steps.filter(kind="maintenance", detail="resolue").count() == 1
    assert told(desk.head).count("repaired") == 1
    complaints.on_repaired(SimpleNamespace(payload={"source_module": "", "source_ref": ""}))
    while domain_events.deliver():
        pass


# Données du client.


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), "red").save(buffer, "JPEG")
    return buffer.getvalue()


def test_l_anonymisation_efface_les_textes_et_clot_le_dossier(circuit):
    row = answered(circuit)
    with acting(circuit.head):
        complaints.add_photo(row.pk, photo())
    offer(circuit, row)
    customers.anonymise(circuit.grace.pk)
    row = fresh(row)
    assert (row.status, row.description, row.cause) == ("close", "", "")
    assert not row.steps.exclude(body="").exists()
    assert not ComplaintPhoto.objects.exists()
    assert row.gestures.get().status == "abandonne" and row.gestures.get().reason == ""
    assert Approval.objects.get().status == "annulee"
    with refused("CLIENT_INACTIF"):
        do(circuit, "reopen", row, reason="Il rappelle")


def test_la_fusion_reprend_les_reclamations(desk):
    row = tell(desk)
    other = desk.customer(name="Mbuyi Kalala", values=())
    customers.merge(other.pk, desk.grace.pk)
    assert fresh(row).customer_id == other.pk


def test_le_client_recoit_sa_parole_et_nos_reponses_sans_nom_d_employe(desk):
    row = answered(desk)
    (line,) = dossier.content(desk.grace, desk.place)["complaints"]
    assert row.number in line and "La douche est froide" in line[2]
    assert "L'eau chaude est revenue." in line[2]
    assert "Ballon remplacé" not in str(line) and "carla" not in str(line).lower()


def test_la_base_protege_le_journal_et_la_parole_du_client(desk):
    row = answered(desk)
    step = row.steps.get(kind="reponse")
    for change in (
        lambda: ComplaintStep.objects.filter(pk=step.pk).update(body="Autre chose"),
        lambda: ComplaintStep.objects.filter(pk=step.pk).delete(),
        lambda: Complaint.objects.filter(pk=row.pk).update(description="Rien de grave"),
        lambda: Complaint.objects.filter(pk=row.pk).update(status="resolue"),
        lambda: Complaint.objects.filter(pk=row.pk).update(owner=None),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_le_module_ne_se_desactive_pas_avec_un_dossier_ouvert(desk):
    row = answered(desk)
    assert complaints.pending(desk.pk) == ["1 réclamation(s) en cours"]
    do(desk, "resolve", row, category="technique", cause="Ballon usé")
    assert complaints.pending(desk.pk) == []


# Écrans.


def test_l_assistance_ne_lit_ni_le_client_ni_ses_mots(desk):
    row = solved(desk)
    seen = ComplaintSerializer(
        row, context={"support": True, "handles": True, "directs": True}
    ).data
    said = ("douche", "Mbuyi", "Ballon", "eau chaude")
    assert not [word for word in said if word in str(seen)]


def test_l_accueil_voit_qu_un_dossier_est_ouvert_sans_son_texte(desk):
    row = tell(desk)
    found = profiles.summary(desk.grace, desk.pk)
    assert found["complaint"].pk == row.pk


def test_qui_ouvre_suit_son_dossier_et_rien_d_autre(desk, client):
    mine, other = tell(desk), tell(desk, by=desk.head)
    client.force_login(desk.desk.user)
    listed = client.get(f"{API}/complaints?state=live", headers=desk.headers).json()
    assert [line["number"] for line in listed["results"]] == [mine.number]
    seen = client.get(f"{API}/complaints/{mine.pk}", headers=desk.headers).json()
    assert (seen["full"], seen["steps"], seen["description"]) == (False, [], "La douche est froide")
    assert client.get(f"{API}/complaints/{other.pk}", headers=desk.headers).status_code == 404
    path = f"{API}/complaints/{mine.pk}/assign"
    refusal = client.post(
        path, {"version": 1}, content_type="application/json", headers=desk.headers
    )
    assert refusal.status_code == 403


def test_le_parcours_par_les_routes(circuit, client):
    client.force_login(circuit.head.user)

    def post(path, status=200, **body):
        found = client.post(
            f"{API}/{path}", body, content_type="application/json", headers=circuit.headers
        )
        assert found.status_code == status, found.content
        return found.json()

    row = post("complaints", 201, description="Bruit", place="Chambre 2", contact_name="M. K.")
    path = f"complaints/{row['id']}"
    options = client.get(f"{API}/complaints/options", headers=circuit.headers).json()
    assert {p["name"] for p in options["owners"]} >= {"carla T", "max T"}
    assert options["repairs"] is False
    row = post(f"{path}/assign", version=row["version"])
    row = post(
        f"{path}/gestures", version=row["version"], kind="remise", amount="25", reason="Nuit gâchée"
    )
    assert row["gestures"][0]["status"] == "a_approuver"
    row = post(f"gestures/{row['gestures'][0]['id']}/drop")
    row = post(f"{path}/reply", version=row["version"], channel="telephone", body="Pardon.")
    row = post(f"{path}/resolve", version=row["version"], category="bruit", cause="Fête")
    row = post(f"{path}/close", version=row["version"])
    row = post(f"{path}/reopen", version=row["version"], reason="Encore du bruit")
    row = post(f"{path}/escalate", version=row["version"], reason="Client furieux")
    assert row["escalated"] is True and row["status"] == "prise_en_charge"
    late = client.get(f"{API}/complaints?state=late&search=Chambre 2", headers=circuit.headers)
    assert late.json()["count"] == 0


def test_le_tableau_de_bord_ne_montre_que_ce_que_chacun_traite(desk, client):
    solved(desk)
    row = tell(desk)
    Complaint.objects.filter(pk=row.pk).update(accept_due_at=timezone.now() - HOUR)
    found = dashboard.of(desk.pk, held(desk.head), desk.head.user_id)["complaints"]
    assert (found["open"], found["live"], found["late"]) == (1, 1, 1)
    assert (found["opened"], found["judged"], found["in_time"]) == (2, 1, 1)
    assert found["categories"] == [{"category": "technique", "count": 1}]
    assert (found["stays"], found["per_100_stays"]) == (0, None)
    client.force_login(desk.head.user)
    seen = client.get(f"{API}/dashboard", headers=desk.headers).json()
    assert [line["number"] for line in seen["complaints"]["rows"]] == [row.number]
    assert seen["requests"] == {"open": 0, "due_on": None}
    client.force_login(desk.desk.user)
    assert client.get(f"{API}/dashboard", headers=desk.headers).status_code == 403

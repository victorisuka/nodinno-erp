"""Préférences, remarques, anniversaires et demandes (spécifications du CRM, 4 et 11.4 ; CRM-L3)."""

import datetime
from unittest import mock

import pytest
from django.db import Error, transaction
from django.utils import timezone

from apps.core.models import AuditLog, Notification
from apps.core.services import parameters, rights
from apps.crm.models import (
    CustomerFact,
    CustomerNote,
    CustomerPreference,
    CustomerProfile,
    DataRequest,
)
from apps.crm.services import (
    birthdays,
    dossier,
    history,
    notes,
    profiles,
    requests,
    tastes,
)
from apps.pms.services import history as hotel
from apps.pms.services import pre_registration, reservations
from apps.pms.tests.test_reservations import prepare
from apps.socle.services import customers

from .conftest import refused

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


@pytest.fixture
def grace(house):
    house.grace = house.customer()
    return house.grace


def says(house, customer, code="etage_eleve", source="client", member=None):
    return tastes.record(
        customer.pk,
        code,
        source=source,
        establishment_id=house.pk,
        user_id=(member or house.desk).user_id,
    )


def write(house, customer, body="A apprécié la chambre 204", visibility="etablissement", by=None):
    return notes.create(
        customer.pk,
        establishment_id=house.pk,
        body=body,
        visibility=visibility,
        user_id=(by or house.desk).user_id,
    )


def old(*args, days, **options):
    """Remarque écrite il y a longtemps : la base refuse qu'on change ensuite sa date."""
    past = timezone.now() - days * DAY
    with mock.patch("django.utils.timezone.now", return_value=past):
        return write(*args, **options)


def ask(house, customer, kind="acces", received_on=None, checked=True):
    return requests.create(
        customer.pk,
        kind=kind,
        establishment_id=house.pk,
        received_on=received_on or tastes.today(house.pk),
        identity_checked=checked,
        user_id=house.head.user_id,
    )


def seen_by(house, member, customer):
    held_rights = rights.for_membership(member.pk)
    return [n.body for n in notes.listing(customer, held_rights, member.user_id, [house.pk])]


# Préférences.


def test_the_provided_catalogue_stays_away_from_private_life():
    labels = [f"{fr} {en}" for rows in tastes.PROVIDED.values() for _, fr, en in rows]
    assert not [label for label in labels if tastes.HEALTH.search(label)]
    assert not [label for label in labels if tastes.DIET.search(label)]
    codes = [code for rows in tastes.PROVIDED.values() for code, _, _ in rows]
    assert len(codes) == len(set(codes))


def test_what_the_client_says_counts_at_once(house, grace):
    assert tastes.state(says(house, grace)) == "durable"


def test_what_the_team_sees_waits_for_a_second_day(house, grace, monkeypatch):
    row = says(house, grace, source="equipe")
    assert tastes.state(row) == "observee"
    with refused("DEJA_OBSERVEE"):
        says(house, grace, source="equipe")
    with refused("OBSERVATION_UNIQUE"):
        tastes.confirm(row.pk, user_id=house.desk.user_id)
    # Rien d'incertain à l'accueil.
    assert tastes.useful(grace, profiles.USES["chambre"], 3) == []
    tomorrow = tastes.today(house.pk) + DAY
    monkeypatch.setattr(tastes, "today", lambda pk: tomorrow)
    row = says(house, grace, source="equipe")
    assert tastes.state(row) == "a_confirmer"
    tastes.confirm(row.pk, user_id=house.desk.user_id)
    row.refresh_from_db()
    assert (tastes.state(row), row.source) == ("durable", "equipe")


def test_an_old_preference_must_be_checked(house, grace):
    row = says(house, grace)
    CustomerPreference.objects.filter(pk=row.pk).update(confirmed_at=timezone.now() - 731 * DAY)
    row.refresh_from_db()
    assert tastes.state(row) == "a_verifier"
    tastes.confirm(row.pk, user_id=house.desk.user_id)
    row.refresh_from_db()
    assert tastes.state(row) == "durable"


def test_an_added_value_is_reviewed_before_use(house, grace):
    row = tastes.propose(family="chambre", label="Balcon", user_id=house.desk.user_id)
    with refused("PREFERENCE_RETIREE"):
        says(house, grace, row.code)
    tastes.review(row.code, approved=True, user_id=house.head.user_id)
    says(house, grace, row.code)
    # Retirée, elle reste lisible chez qui l'a déjà, mais ne se donne plus.
    tastes.review(row.code, approved=False, user_id=house.head.user_id)
    assert [f["taste"].label for f in tastes.of(grace)] == ["Balcon"]
    with refused("PREFERENCE_RETIREE"):
        says(house, house.customer("Autre", ()), row.code)
    with refused("PREFERENCE_EXISTANTE"):
        tastes.propose(family="chambre", label="balcon", user_id=house.desk.user_id)


def test_a_provided_value_can_be_retired(house, grace):
    tastes.review("lit_double", approved=False, user_id=house.head.user_id)
    with refused("PREFERENCE_RETIREE"):
        says(house, grace, "lit_double")
    tastes.review("lit_double", approved=True, user_id=house.head.user_id)
    assert says(house, grace, "lit_double").pk


@pytest.mark.parametrize("label", ["Allergie aux noix", "Diabétique", "Sans gluten", "Repas halal"])
def test_health_and_religion_are_not_preferences(house, label):
    with refused("PREFERENCE_INTERDITE"):
        tastes.propose(family="restauration", label=label, user_id=house.desk.user_id)


def test_a_religious_meal_is_noted_only_when_the_client_asks(house, grace):
    row = tastes.propose(
        family="restauration", label="Repas halal", client_only=True, user_id=house.desk.user_id
    )
    tastes.review(row.code, approved=True, user_id=house.head.user_id)
    with refused("PREFERENCE_DU_CLIENT"):
        says(house, grace, row.code, source="equipe")
    says(house, grace, row.code)


def test_nothing_is_kept_about_a_child_or_a_walk_in(house):
    child = house.customer("Petit", ())
    customers.update_sensitive(child.pk, birth_date=timezone.localdate() - 3000 * DAY)
    with refused("CLIENT_MINEUR"):
        says(house, child)
    with refused("CLIENT_MINEUR"):
        write(house, child)
    with refused("CLIENT_DE_PASSAGE"):
        birthdays.record(customers.walk_in(house.pk).pk, day=1, month=1)


# Remarques.


def test_a_note_is_corrected_for_a_day_then_replaced(house, grace):
    note = write(house, grace)
    change = {"visibility": "etablissement", "body": "A apprécié la 205"}
    with refused("REMARQUE_FIGEE"):  # Un collègue la remplace, il ne la corrige pas.
        notes.correct(note.pk, user_id=house.head.user_id, **change)
    notes.correct(note.pk, user_id=house.desk.user_id, **change)
    note = old(house, grace, "A apprécié la 205", days=2)
    CustomerNote.objects.exclude(pk=note.pk).delete()
    with refused("REMARQUE_FIGEE"):
        notes.correct(note.pk, user_id=house.desk.user_id, **change)
    with pytest.raises(Error), transaction.atomic():  # La base aussi la garde.
        CustomerNote.objects.filter(pk=note.pk).update(body="Autre")
    fresh = notes.replace(
        note.pk, user_id=house.desk.user_id, visibility="etablissement", body="Préfère la 206"
    )
    assert fresh.replaces_id == note.pk
    assert seen_by(house, house.desk, grace) == ["Préfère la 206"]
    # L'ancienne reste tracée pour qui répond des remarques.
    assert seen_by(house, house.head, grace) == ["Préfère la 206", "A apprécié la 205"]
    with refused("REMARQUE_CLOSE"):
        notes.replace(note.pk, user_id=house.desk.user_id, visibility="relation", body="x")


def test_a_reserved_note_is_for_its_author_and_the_relation_team(house, grace):
    write(house, grace, "À rappeler", "relation", by=house.head)
    other = house.person("paul", "chef_de_salle")
    write(house, grace, "Mienne", "relation", by=other)
    assert seen_by(house, house.head, grace) == ["Mienne", "À rappeler"]
    assert seen_by(house, other, grace) == ["Mienne"]
    assert seen_by(house, house.desk, grace) == []


def test_a_hidden_note_keeps_its_author_and_reason(house, grace):
    note = write(house, grace, "Client pénible")
    with refused("MOTIF_OBLIGATOIRE"):
        notes.hide(note.pk, reason=" ", user_id=house.head.user_id)
    notes.hide(note.pk, reason="Déplacée", user_id=house.head.user_id)
    note.refresh_from_db()
    assert (note.author_id, note.hidden_by_id) == (house.desk.user_id, house.head.user_id)
    assert seen_by(house, house.desk, grace) == []
    with pytest.raises(Error), transaction.atomic():
        CustomerNote.objects.filter(pk=note.pk).update(hidden_at=None, hidden_reason="")
    # Le journal dit qui, jamais quoi.
    told = str(list(AuditLog.objects.values_list("before", "after")))
    assert "pénible" not in told


def test_notes_go_after_three_years_without_a_visit(house, grace):
    loyal = house.customer("Fidèle", ())
    for customer in (grace, loyal):
        old(house, customer, days=1200)
    write(house, grace, "Récente")
    CustomerFact.objects.create(
        profile=CustomerProfile.objects.create(customer=loyal),
        establishment_id=house.pk,
        kind="visit",
        source_module="pos",
        source_ref="x",
        occurred_on=timezone.localdate() - 30 * DAY,
    )
    assert notes.expire() == 1
    left = CustomerNote.objects.values_list("customer__last_name", "body")
    assert sorted(left) == [("Fidèle", "A apprécié la chambre 204"), ("Mbuyi", "Récente")]
    parameters.update("organisation", values={"crm.note_retention_months": 120})
    assert notes.expire() == 0


# Anniversaire.


def test_a_birthday_is_never_the_date_of_the_passport(house, grace):
    customers.update_sensitive(grace.pk, birth_date=datetime.date(1990, 3, 14))
    history.rebuild(house.tenant.organisation.pk, house.pk)
    assert not CustomerProfile.objects.filter(birthday_day__isnull=False).exists()
    with refused("DATE_IMPOSSIBLE"):
        birthdays.record(grace.pk, day=31, month=2)
    birthdays.record(grace.pk, day=29, month=2)
    profile = CustomerProfile.objects.get(customer=grace)
    # Une fête chaque année, même sans 29 février ; et à cheval sur deux années.
    feb = [datetime.date(2030, 2, 20), datetime.date(2030, 3, 2)]
    assert birthdays.between(profile, *feb) == datetime.date(2030, 2, 28)
    assert birthdays.between(profile, datetime.date(2028, 2, 29), datetime.date(2028, 2, 29))
    birthdays.record(grace.pk, day=2, month=1)
    profile.refresh_from_db()
    turn = [datetime.date(2030, 12, 30), datetime.date(2031, 1, 3)]
    assert birthdays.between(profile, *turn) == datetime.date(2031, 1, 2)
    birthdays.forget(grace.pk)
    profile.refresh_from_db()
    assert birthdays.between(profile, *turn) is None


def test_the_desk_is_told_once_in_the_morning(house, grace, monkeypatch):
    now = timezone.now().replace(hour=8)
    birthdays.record(grace.pk, day=now.day, month=now.month)
    monkeypatch.setattr(hotel, "in_house", lambda pk: [(grace.pk, "RES-1", "204")])
    assert birthdays.greet(now.replace(hour=2)) == 0
    assert birthdays.greet(now) > 0
    assert birthdays.greet(now) == 0
    note = Notification.objects.filter(kind="guest.birthday").first()
    assert note.params == {"room": "204", "number": "RES-1"}  # Sans le nom.


def test_the_summary_shows_what_helps_here(house, grace):
    for code in ("etage_eleve", "lit_double", "chambre_calme", "oreiller_ferme", "table_calme"):
        says(house, grace, code)
    start = tastes.today(house.pk)
    party = start + 3 * DAY
    birthdays.record(grace.pk, day=party.day, month=party.month)
    stay = profiles.summary(grace, house.pk, use="chambre", start=start, end=party)
    assert len(stay["preferences"]) == 3
    assert stay["birthday"] == party
    table = profiles.summary(grace, house.pk, use="table")
    assert [f["row"].code for f in table["preferences"]] == ["table_calme"]
    assert table["birthday"] is None
    # On ne cherche pas une date de proche en proche.
    far = start + 100 * DAY
    birthdays.record(grace.pk, day=far.day, month=far.month)
    wide = profiles.summary(grace, house.pk, start=start, end=start + 400 * DAY)
    assert wide["birthday"] is None


# Vie de la fiche.


def test_a_merge_unites_what_is_known(house, grace):
    twin = house.customer("Mbuyi bis", ())
    says(house, grace, source="equipe")
    says(house, twin)
    says(house, twin, "lit_double")
    write(house, twin, "Du doublon")
    birthdays.record(twin.pk, day=14, month=3)
    ask(house, grace), ask(house, twin, received_on=tastes.today(house.pk) - 5 * DAY)
    customers.merge(grace.pk, twin.pk)
    found = {f["row"].code: f["row"].source for f in tastes.of(grace)}
    assert found == {"etage_eleve": "client", "lit_double": "client"}
    assert CustomerNote.objects.get().customer_id == grace.pk
    assert CustomerProfile.objects.get(customer=grace).birthday_month == 3
    assert DataRequest.objects.get().due_on == tastes.today(house.pk) + 25 * DAY


def test_anonymising_erases_every_word(house, grace):
    says(house, grace)
    write(house, grace)
    birthdays.record(grace.pk, day=14, month=3)
    refused_one = ask(house, grace)
    requests.close(refused_one.pk, refusal_reason="Grâce a changé d'avis", user_id=None)
    erase = ask(house, grace, "effacement")
    with refused("EFFACEMENT_A_FAIRE"):
        requests.close(erase.pk, user_id=house.head.user_id)
    customers.anonymise(grace.pk)
    assert not CustomerPreference.objects.exists() and not CustomerNote.objects.exists()
    assert not CustomerProfile.objects.filter(customer=grace).exists()
    erase.refresh_from_db()
    assert erase.status == "repondue"
    assert set(DataRequest.objects.values_list("refusal_reason", flat=True)) == {""}


# Demandes d'accès.


def test_an_access_request_ends_with_the_file(house, grace):
    with refused("IDENTITE_A_VERIFIER"):
        ask(house, grace, checked=False)
    row = ask(house, grace)
    assert row.due_on == row.received_on + 30 * DAY
    with refused("DEMANDE_OUVERTE"):
        ask(house, grace)
    with refused("FICHIER_A_REMETTRE"):
        requests.close(row.pk, user_id=house.head.user_id)
    name, content = dossier.produce(row.pk)
    assert name == f"donnees-{grace.number}.pdf" and content.startswith(b"%PDF")
    assert AuditLog.objects.filter(action="customer_profile.export").count() == 1
    requests.close(row.pk, user_id=house.head.user_id)
    with refused("DEMANDE_CLOSE"):
        dossier.produce(row.pk)


def test_the_file_holds_hidden_notes_but_no_colleague(house, grace):
    note = write(house, grace, "Trop <b>exigeante</b>", "relation")
    notes.hide(note.pk, reason="Déplacée", user_id=house.head.user_id)
    says(house, grace)
    birthdays.record(grace.pk, day=14, month=3)
    customers.update_sensitive(
        grace.pk, documents=[{"doc_type": "passeport", "number": "OP-0099123"}]
    )
    found = dossier.content(customers.resolve(grace.pk), house.place)
    assert [n[1] for n in found["notes"]] == ["Trop <b>exigeante</b>"]
    assert found["preferences"][0][0] == "Étage élevé"
    assert "14/03" in found["preferences"][1][0]
    text = str(found)
    assert "rosa" not in text and "OP-0099123" not in text and "123" in text
    assert dossier.pdf.render_dossier(found).startswith(b"%PDF")


def test_the_file_never_shows_what_someone_else_paid(house, grace):
    boss = customers.create(kind="societe", category="societe", company_name="Transco")
    CustomerFact.objects.create(
        profile=CustomerProfile.objects.create(customer=grace),
        establishment_id=house.pk,
        kind="covered",
        source_module="socle",
        source_ref="f",
        occurred_on=timezone.localdate(),
        reference="FAC-9",
        amount="220",
        currency="USD",
        payer=boss,
    )
    (row,) = dossier.content(grace, house.place)["history"]
    assert "FAC-9" not in row and "220" not in str(row) and "Transco" not in str(row)


def test_a_late_answer_is_announced_once(house, grace):
    row = ask(house, grace, received_on=tastes.today(house.pk) - 24 * DAY)
    assert Notification.objects.filter(kind="data_request.received").exists()
    assert (requests.remind(), requests.remind()) == (1, 0)
    told = Notification.objects.filter(kind="data_request.due").first()
    assert told.params == {"number": grace.number, "day": str(row.due_on)}


# Pré-enregistrement.


def test_the_client_chooses_online(house, grace):
    tastes.propose(
        family="restauration", label="Repas halal", client_only=True, user_id=house.desk.user_id
    )
    for row in tastes.catalogue().values():
        if row.label == "Repas halal":
            tastes.review(row.code, approved=True, user_id=house.head.user_id)
    h = prepare(house.tenant, room_count=1)
    stay = reservations.create(
        establishment_id=house.pk,
        customer_id=grace.pk,
        room_type_id=h["type"].pk,
        plan_id=h["plan"].pk,
        arrival=h["start"] + DAY,
        departure=h["start"] + 2 * DAY,
        adults=1,
        source_id=h["source"].pk,
        idempotency_key="k",
    )[0]
    _, url = pre_registration.send(stay.pk)
    token = url.rsplit("/", 1)[1].split("?")[0]
    asked = pre_registration.public_view(token, "en")["wishes"]
    labels = [row["label"] for row in asked["preferences"]]
    assert "High floor" in labels and "Repas halal" not in labels and asked["birthday"]
    pre_registration.submit(
        token,
        {
            "document_type": "cni",
            "document_number": "1",
            "wishes": ["etage_eleve", "inconnue"],
            "birthday": {"day": 14, "month": 3},
        },
    )
    (found,) = tastes.of(grace)
    assert (found["row"].source, found["state"]) == ("pre_enregistrement", "durable")
    assert CustomerProfile.objects.get(customer=grace).birthday_day == 14


# Routes et droits.


def test_the_desk_writes_but_does_not_judge(client, house, grace):
    path = f"/api/v1/crm/profiles/{grace.pk}"
    client.force_login(house.desk.user)
    send = {"content_type": "application/json", "headers": house.headers}
    assert client.put(f"{path}/birthday", {"day": 14, "month": 3}, **send).status_code == 204
    known = client.get(f"{path}/preferences", headers=house.headers).json()
    # L'accueil sait que la date est connue, pas laquelle.
    assert (known["birthday_known"], known["birthday"]) == (True, None)
    assert client.post(f"{path}/notes", {"body": "Aime le lac"}, **send).status_code == 204
    (note,) = client.get(f"{path}/notes", headers=house.headers).json()
    assert note["correctable"] and note["here"]
    hide = f"/api/v1/crm/notes/{note['id']}/hide"
    assert client.post(hide, {"reason": "x"}, **send).status_code == 403
    assert client.get("/api/v1/crm/data-requests", headers=house.headers).status_code == 403
    client.force_login(house.head.user)
    assert client.post(hide, {"reason": "x"}, **send).status_code == 204
    known = client.get(f"{path}/preferences", headers=house.headers).json()
    assert known["birthday"] == {"day": 14, "month": 3}


def test_the_file_is_downloaded_not_kept(client, house, grace):
    row = ask(house, grace)
    client.force_login(house.head.user)
    answer = client.post(f"/api/v1/crm/data-requests/{row.pk}/file", headers=house.headers)
    assert (answer.status_code, answer["Cache-Control"]) == (200, "no-store")
    listed = client.get("/api/v1/crm/data-requests?status=ouverte", headers=house.headers)
    (shown,) = listed.json()["results"]
    assert (shown["days_left"], shown["erased"]) == (30, False)

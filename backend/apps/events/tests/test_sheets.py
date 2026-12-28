"""Fiche d'exécution et jour J (10.1, 12.6, 16.3 et 16.5)."""

import datetime
import json
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.db import DatabaseError, transaction

from apps.core.models import AuditLog, DomainEvent, Notification
from apps.events.models import Booking, Sheet, SheetAck, SheetItem, StepDone
from apps.events.services import (
    account,
    bookings,
    offers,
    options,
    outcome,
    quotes,
    running,
    sheets,
    spaces,
)
from apps.events.services import slots as lines

from .conftest import DAY, at
from .test_api import api  # noqa: F401 (fixture)
from .test_occupancy import refused
from .test_outcome import bill, confirm, feast, fresh
from .test_quotes import line, sale, text  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal
Status = Booking.Status


@pytest.fixture
def party(sale):  # noqa: F811
    """Un événement confirmé, une cuisinière et un serveur dans leur équipe."""
    house = sale
    house.cook = house.person("awa", "cuisine")
    house.waiter = house.person("sam", "serveur")
    house.tech = house.person("tom", "technicien")
    house.host = house.person("bob", "responsable_banquet")
    sheets.set_team(house.pk, "cuisine", [house.cook.user_id])
    sheets.set_team(house.pk, "salle", [house.waiter.user_id])
    feast(house)
    confirm(house, reason="Ambassade", may_override=True)
    return house


def item(kind="etape", label="Discours", **values):
    if kind == "etape":
        values.setdefault("starts_at", at(20))
    if kind == "allergie":
        values.setdefault("guests", 3)
    return {"kind": kind, "label": label, **values}


def draft(house, *rows):
    """Ouvre un brouillon ; `rows` s'ajoutent à ce qui s'y trouve."""
    sheet = sheets.create(house.booking.pk, user_id=house.host.user_id)
    return change(house, *kept(sheet), *rows)


def kept(sheet):
    names = ("key", "kind", "team", "starts_at", "label", "guests")
    return [{n: getattr(row, n) for n in names} for row in sheet.items.order_by("position")]


def change(house, *rows):
    sheet = sheets.draft_of(house.booking)
    return sheets.save(house.booking.pk, expected_version=sheet.version, items=list(rows))


def publish(house, *rows):
    sheet = sheets.draft_of(house.booking) or draft(house, *rows)
    return sheets.publish(
        house.booking.pk, expected_version=sheet.version, user_id=house.host.user_id
    )


def read(house, member, team):
    sheets.acknowledge(
        house.booking.pk,
        number=sheets.current(house.booking).number,
        team=team,
        user_id=member.user_id,
    )


def told(member, kind):
    return Notification.objects.filter(membership=member, kind=kind).count()


def seen(house, member=None, sees_all=False):
    found = sheets.view(
        fresh(house), user_id=(member or house.host).user_id, sees_all=sees_all or member is None
    )
    return {p["team"]: p for p in found["parts"]}


def begin(house, monkeypatch):
    monkeypatch.setattr(quotes, "today", lambda place: DAY)
    return running.start(house.booking.pk, expected_version=fresh(house).version)


# Construire la fiche.


def test_la_fiche_se_propose_depuis_le_devis_accepte(sale):  # noqa: F811
    refused("DEVIS_NON_ACCEPTE", sheets.create, sale.booking.pk)
    feast(sale)
    sheet = sheets.create(sale.booking.pk)
    assert [(r.label, r.team) for r in sheet.items.order_by("position")] == [
        ("Montage", "salle"),
        ("Accueil des convives", ""),
        ("Fin de l'événement", ""),
        ("Démontage", "salle"),
    ]
    refused("BROUILLON_EXISTANT", sheets.create, sale.booking.pk)
    # Une option n'est pas une vente : rien ne part aux équipes.
    refused(
        "FICHE_NON_DIFFUSABLE",
        sheets.publish,
        sale.booking.pk,
        expected_version=sheet.version,
    )


def test_chaque_equipe_ne_lit_que_sa_partie_sans_aucun_prix(party):
    publish(party, item(team="technique", label="Micro"), item("consigne", "Nappes blanches"))
    parts = seen(party)
    # Rien pour l'hébergement : une consigne à tous ne suffit pas à le mêler à l'événement.
    assert set(parts) == {"salle", "cuisine", "technique"}
    labels = {t: [e["label"] for e in p["entries"]] for t, p in parts.items()}
    assert "Menu" in labels["cuisine"] and "Matériel" not in labels["cuisine"]
    assert "Micro" in labels["technique"] and "Micro" not in labels["salle"]
    menu = next(e for e in parts["cuisine"]["entries"] if e["label"] == "Menu")
    assert menu["quantity"] == "80"  # Une part par personne garantie.
    assert set(seen(party, party.cook)) == {"cuisine"}
    assert seen(party, party.tech) == {}
    stored = json.dumps(sheets.current(party.booking).facts)
    assert "price" not in stored and "3132" not in stored and "Kabeya" not in stored


def test_une_allergie_est_en_premier_et_reservee_a_qui_prepare_ou_sert(party):
    publish(party, item("allergie", "Arachides", guests=3))
    parts = seen(party)
    for team in ("cuisine", "salle"):
        first = parts[team]["entries"][0]
        assert (first["kind"], first["label"], first["quantity"]) == ("allergie", "Arachides", "3")
    for team in ("technique", "hebergement"):
        assert all(e["kind"] != "allergie" for e in parts.get(team, {"entries": []})["entries"])
    # Une donnée de santé ne se recopie ni dans le journal ni dans une notification.
    for model, field in ((AuditLog, "after"), (Notification, "params"), (DomainEvent, "payload")):
        assert all("Arachides" not in str(v) for v in model.objects.values_list(field, flat=True))


@pytest.mark.parametrize(
    ("row", "code"),
    [
        (item(label=" "), "TEXTE_OBLIGATOIRE"),
        (item(starts_at=None), "HEURE_OBLIGATOIRE"),
        (item(starts_at=at(20, day=DAY + datetime.timedelta(20))), "HEURE_HORS_EVENEMENT"),
        (item("allergie", guests=None), "PERSONNES_OBLIGATOIRES"),
    ],
)
def test_une_ligne_incomplete_est_refusee(party, row, code):
    sheets.create(party.booking.pk)
    refused(code, change, party, row)


def test_un_brouillon_se_jette_et_une_version_depassee_est_refusee(party):
    from apps.core.services.legal_entities import VersionConflict

    sheet = sheets.create(party.booking.pk)
    change(party, item())
    with pytest.raises(VersionConflict):
        sheets.save(party.booking.pk, expected_version=sheet.version, items=[])
    sheets.discard(party.booking.pk, expected_version=sheets.draft_of(party.booking).version)
    assert not Sheet.objects.exists()


# Versions et lectures.


def test_la_diffusion_previent_les_equipes_et_attend_leur_lecture(party):
    sheet = publish(party)
    assert (sheet.number, sheet.teams) == (1, ["salle", "cuisine", "technique"])
    assert told(party.cook, "events.sheet_published") == 1
    assert told(party.waiter, "events.sheet_published") == 1
    assert told(party.tech, "events.sheet_published") == 0  # Dans aucune équipe.
    assert DomainEvent.objects.get(kind="events.sheet_published").payload["sheet"] == 1
    assert sheets.waiting(party.booking) == sheet.teams
    read(party, party.cook, "cuisine")
    read(party, party.cook, "cuisine")
    assert SheetAck.objects.count() == 1 and "cuisine" not in sheets.waiting(party.booking)
    refused("EQUIPE_ETRANGERE", read, party, party.cook, "salle")


def test_le_nombre_garanti_change_et_la_cuisine_confirme_a_nouveau(party):
    """Scénario de recette de la section 17.2."""
    publish(party)
    read(party, party.cook, "cuisine")
    assert not sheets.stale(sheets.current(party.booking), fresh(party))
    outcome.guarantee(party.booking.pk, expected_version=fresh(party).version, guests=85)
    assert sheets.stale(sheets.current(party.booking), fresh(party))
    outcome.guarantee(party.booking.pk, expected_version=fresh(party).version, guests=86)
    assert told(party.host, "events.sheet_outdated") == 1  # Une fois par version.
    publish(party)
    assert "cuisine" in sheets.waiting(party.booking)
    (menu,) = [c for c in seen(party)["cuisine"]["changes"] if c["after"]["kind"] == "prestation"]
    assert (menu["change"], menu["before"]["quantity"], menu["after"]["quantity"]) == (
        "changee",
        "80",
        "86",
    )
    refused(
        "FICHE_CHANGEE",
        sheets.acknowledge,
        party.booking.pk,
        number=1,
        team="cuisine",
        user_id=party.cook.user_id,
    )
    read(party, party.cook, "cuisine")
    assert "cuisine" not in sheets.waiting(party.booking)


def test_une_equipe_non_concernee_garde_sa_lecture(party):
    publish(party)
    read(party, party.cook, "cuisine")
    read(party, party.waiter, "salle")
    second = publish(party, item(team="salle", label="Vestiaire"))
    assert second.teams == ["salle"]
    assert told(party.cook, "events.sheet_published") == 1
    assert told(party.waiter, "events.sheet_published") == 2
    assert "cuisine" not in sheets.waiting(party.booking)
    parts = seen(party)
    assert (parts["cuisine"]["number"], parts["salle"]["number"]) == (1, 2)
    assert parts["cuisine"]["changes"] == []
    (added,) = parts["salle"]["changes"]
    assert (added["change"], added["after"]["label"]) == ("ajoutee", "Vestiaire")
    # Rien de plus à dire : une version identique ne sort pas.
    sheets.create(party.booking.pk)
    refused("FICHE_INCHANGEE", publish, party)


def test_les_changements_partent_de_la_derniere_version_lue(party):
    publish(party)
    read(party, party.waiter, "salle")
    publish(party, item(team="salle", label="Vestiaire"))
    publish(party, item(team="salle", label="Tapis rouge"))
    labels = {c["after"]["label"] for c in seen(party)["salle"]["changes"]}
    assert labels == {"Vestiaire", "Tapis rouge"}


def test_une_version_diffusee_est_figee_par_la_base(party):
    sheet = publish(party, item())
    first = sheet.items.first()
    for write in (
        lambda: Sheet.objects.filter(pk=sheet.pk).update(facts={}),
        lambda: Sheet.objects.filter(pk=sheet.pk).update(status="brouillon"),
        lambda: SheetItem.objects.filter(pk=first.pk).update(label="Autre"),
        lambda: SheetItem.objects.filter(pk=first.pk).update(team="cuisine", label=""),
        lambda: SheetItem.objects.filter(pk=first.pk).delete(),
        lambda: SheetItem.objects.create(sheet=sheet, position=99, key=uuid4(), kind="consigne"),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            write()


def test_l_annulation_previent_les_equipes(party):
    publish(party)
    sheets.create(party.booking.pk)
    outcome.cancel(party.booking.pk, expected_version=fresh(party).version, reason="Report")
    assert told(party.cook, "events.sheet_cancelled") == 1
    assert sheets.draft_of(party.booking) is None
    refused("FICHE_FERMEE", read, party, party.cook, "cuisine")


def test_les_equipes_se_composent_avec_qui_peut_lire(party):
    stranger = party.person("eva", "femme_de_chambre")
    refused("PERSONNE_INCONNUE", sheets.set_team, party.pk, "salle", [stranger.user_id])
    sheets.set_team(party.pk, "salle", [])
    assert sheets.members(party.pk)["salle"] == []


# Effacement (16.5).


def test_les_allergies_s_effacent_apres_le_delai(party, monkeypatch):
    publish(party, item("allergie", "Arachides"), item(label="Discours"))
    monkeypatch.setattr(quotes, "today", lambda place: DAY + datetime.timedelta(days=30))
    assert sheets.forget_allergies() == 0
    monkeypatch.setattr(quotes, "today", lambda place: DAY + datetime.timedelta(days=31))
    assert sheets.forget_allergies() == 1 and sheets.forget_allergies() == 0
    assert not SheetItem.objects.filter(label="Arachides").exists()
    assert all(e["kind"] != "allergie" for e in seen(party)["cuisine"]["entries"])
    assert SheetItem.objects.filter(label="Discours").exists()


def test_l_anonymisation_efface_les_textes_libres(party):
    publish(party, item("consigne", "Table de Mme Kabeya"))
    sheets.forget(party.client)
    assert not SheetItem.objects.exclude(label="").exists()


# Jour J.


def test_commencer_puis_terminer(party, monkeypatch):
    version = fresh(party).version
    refused("DEBUT_IMPOSSIBLE", running.start, party.booking.pk, expected_version=version)
    row = begin(party, monkeypatch)
    assert row.status == Status.RUNNING and row.started_at
    # En cours : le dossier, ses créneaux et son devis ne changent plus par les écrans de vente.
    refused("DOSSIER_FERME", lines.add, row.pk, **party.slot(party.b))
    refused("DOSSIER_FERME", quotes.create, row.pk)
    refused("NON_VENDU", outcome.guarantee, row.pk, expected_version=row.version, guests=90)
    refused(
        "ANNULATION_IMPOSSIBLE",
        outcome.cancel,
        row.pk,
        expected_version=row.version,
        reason="x",
    )
    assert bookings.pending(party.pk) == [f"événement en cours : {row.number} (Mariage)"]
    assert bookings.anonymisation_blockers(party.client) == ["événement en cours"]
    done = outcome.finish(row.pk, expected_version=row.version, present=86)
    assert (done.status, done.present) == (Status.FINISHED, 86)


def test_prolonger_jusqu_au_montage_suivant(party, monkeypatch):
    # La salle A finit à 23 h, démontage jusqu'à 23 h 30 ; un usage interne commence à 1 h.
    after = DAY + datetime.timedelta(days=1)
    lines.block(
        party.pk,
        space_id=party.a.pk,
        kind="interne",
        label="Ménage",
        starts_at=at(1, day=after),
        ends_at=at(4, day=after),
    )
    slot = party.booking.slots.get()
    ask = {"expected_version": slot.version}
    refused(
        "PROLONGATION_IMPOSSIBLE",
        running.extend,
        party.booking.pk,
        slot.pk,
        ends_at=at(23, 30),
        **ask,
    )
    begin(party, monkeypatch)
    for wrong in (at(22), at(23), at(23, 30, day=after)):
        refused("DATES_INVALIDES", running.extend, party.booking.pk, slot.pk, ends_at=wrong, **ask)
    text_ = refused(
        "ESPACE_OCCUPE",
        running.extend,
        party.booking.pk,
        slot.pk,
        ends_at=at(0, 45, day=after),
        **ask,
    )
    assert text_ is None or "Ménage" in str(text_)
    slot.refresh_from_db()
    assert slot.is_blocking and slot.ends_at == party.booking.slots.get().ends_at
    done = running.extend(party.booking.pk, slot.pk, ends_at=at(0, 30, day=after), **ask)
    assert done.is_blocking and done.occupations.get().is_blocking


def test_le_tableau_dit_les_retards_et_le_montage_suivant(party, monkeypatch):
    publish(party, item(label="Discours", starts_at=at(20)))
    after = DAY + datetime.timedelta(days=1)
    lines.block(
        party.pk,
        space_id=party.a.pk,
        kind="interne",
        label="Ménage",
        starts_at=at(0, day=after),
        ends_at=at(4, day=after),
    )
    begin(party, monkeypatch)
    zone = sheets.common.zone(party.pk)

    def look(moment):
        monkeypatch.setattr(
            running, "timezone", SimpleNamespace(now=lambda: moment.replace(tzinfo=zone))
        )
        (row,) = running.board(party.pk, DAY)
        return row

    row = look(at(20, 15))
    late = [s["item"].label for s in row["steps"] if s["late"]]
    assert late == ["Montage", "Accueil des convives", "Discours"]
    key = next(s["item"].key for s in row["steps"] if s["item"].label == "Discours")
    sheets.mark(party.booking.pk, key=key, done=True, user_id=party.waiter.user_id, sees_all=False)
    row = look(at(23, 15))
    assert "Discours" not in [s["item"].label for s in row["steps"] if s["late"]]
    (place,) = row["slots"]
    assert place["over"] and not place["threatened"]
    assert look(at(23, 45))["slots"][0]["threatened"]
    assert running.board(party.pk, DAY + datetime.timedelta(days=9))  # Toujours en cours.


def test_une_etape_faite_le_reste_a_la_version_suivante(party):
    publish(party, item(team="salle", label="Vestiaire"))
    key = sheets.current(party.booking).items.get(label="Vestiaire").key
    ask = {"key": key, "sees_all": False}
    refused(
        "EQUIPE_ETRANGERE",
        sheets.mark,
        party.booking.pk,
        done=True,
        user_id=party.cook.user_id,
        **ask,
    )
    sheets.mark(party.booking.pk, done=True, user_id=party.waiter.user_id, **ask)
    publish(party, item(team="salle", label="Tapis"))
    done = {e["label"] for e in seen(party)["salle"]["entries"] if e.get("done")}
    assert done == {"Vestiaire"}
    sheets.mark(party.booking.pk, done=False, user_id=party.waiter.user_id, **ask)
    assert not StepDone.objects.exists()


def test_une_consommation_se_note_sans_prix_et_se_facture(party, monkeypatch):
    service = offers.save_service(
        party.pk,
        family="materiel",
        label="Heure de sono",
        per_person=False,
        unit_price=D(50),
        sales_family="essai",
    )
    ask = {"service_id": service.pk, "quantity": D(2)}
    refused("COMPTE_FERME", running.consume, party.booking.pk, **ask)
    begin(party, monkeypatch)
    running.consume(party.booking.pk, **ask)
    refused("ELEMENT_INCONNU", running.consume, party.booking.pk, service_id=uuid4(), quantity=D(1))
    row = account.view(fresh(party))["lines"][-1]
    assert (row["label"], row["total_ht"]) == ("Heure de sono", D(100))


def test_le_materiel_revient_avant_la_facture(party, monkeypatch):
    chairs = spaces.save_resource(party.pk, name="Chaises", quantity=100)
    slot = party.booking.slots.get()
    lines.update(
        slot.pk,
        expected_version=slot.version,
        **party.slot(party.a, resources=[{"resource_id": chairs.pk, "quantity": 80}]),
    )
    row = begin(party, monkeypatch)
    outcome.finish(row.pk, expected_version=row.version, present=80)
    refused("MATERIEL_NON_RENDU", bill, party)
    row = fresh(party)
    account.correct(
        row.pk, expected_version=row.version, present=80, returned=True, return_note="2 cassées"
    )
    account.correct(row.pk, expected_version=fresh(party).version, present=81)
    assert fresh(party).return_note == "2 cassées"  # Sans réponse, rien ne change.
    assert bill(party).status == Status.CLOSED


# Routes et droits (16.1).


def test_de_la_fiche_au_jour_j_par_les_routes(party, api, monkeypatch):  # noqa: F811
    house, pk = party, party.booking.pk
    host = api(house.host)
    data = host("get", "sheet", pk).json()
    assert data["can_prepare"] and data["number"] is None and data["draft"] is None
    assert data["billing"] is None  # Le responsable de banquet ne voit pas les montants.
    data = host("post", "sheet", pk).json()
    assert len(data["draft"]["items"]) == 4 and "cuisine" in data["draft"]["teams"]
    rows = data["draft"]["items"] + [
        {"kind": "allergie", "label": "Arachides", "guests": 3},
        {"kind": "etape", "label": "Discours", "team": "", "starts_at": "2090-03-08T20:00"},
    ]
    body = {"version": data["draft"]["version"], "items": rows}
    data = host("put", "sheet", pk, body=body).json()
    data = host("post", "sheet-publish", pk, body={"version": data["draft"]["version"]}).json()
    assert data["number"] == 1 and data["draft"] is None and not data["stale"]
    printed = host("get", "sheet-pdf", pk, team="cuisine")
    words = text(printed.content)
    assert printed["Content-Type"] == "application/pdf"
    assert words.index("Arachides") < words.index("Menu") and "USD" not in words
    assert host("get", "sheet-plan", pk, house.a.pk).status_code == 204

    cook = api(house.cook)
    (row,) = cook("get", "sheet-list").json()
    assert (row["to_read"], row["waiting"]) == (["cuisine"], [])
    data = cook("get", "sheet", pk).json()
    (mine,) = data["parts"]
    assert mine["mine"] and not mine["read"] and mine["entries"][0]["kind"] == "allergie"
    assert cook("get", "sheet-pdf", pk, team="technique").status_code == 404
    body = {"number": 1, "team": "cuisine"}
    data = cook("post", "sheet-acknowledge", pk, body=body).json()
    assert data["parts"][0]["read"] and data["parts"][0]["acks"][0]["by"] == "awa T"
    step = next(e for e in mine["entries"] if e["label"] == "Discours")
    done = cook("post", "sheet-step", pk, body={"key": step["key"], "done": True})
    assert done.status_code == 204

    monkeypatch.setattr(quotes, "today", lambda place: DAY)
    host = api(house.host)
    (row,) = host("get", "today").json()["events"]
    assert row["waiting"] == ["salle", "technique"]
    assert host("post", "booking-start", pk, body={"version": row["version"]}).status_code == 204
    (row,) = host("get", "today", day="2090-03-08").json()["events"]
    place = row["slots"][0]
    body = {"slot_id": place["id"], "version": place["version"], "ends_at": "2090-03-08T23:30"}
    assert host("post", "booking-extend", pk, body=body).status_code == 204
    (row,) = host("get", "today").json()["events"]
    assert row["slots"][0]["ends_at"] == "2090-03-08T23:30" and row["stale"]
    body = {"version": row["version"], "present": 86}
    assert host("post", "booking-end", pk, body=body).status_code == 204
    (row,) = host("get", "today").json()["events"]
    assert (row["status"], row["present"]) == ("termine", 86)
    assert not row["stale"]  # Terminé : plus rien à remettre à jour.
    body = {"version": row["version"], "present": 84}
    assert host("post", "booking-end", pk, body=body).status_code == 204


def test_les_droits_de_la_fiche(party, api):  # noqa: F811
    pk = party.booking.pk
    publish(party)
    seller = api(party.seller)
    data = seller("get", "sheet", pk).json()
    assert data["billing"]["total"] == "3132.00"
    assert seller("get", "today").status_code == 403  # Le jour J est au responsable de banquet.
    tech = api(party.tech)
    assert tech("get", "sheet-list").json() == []
    assert tech("get", "sheet", pk).status_code == 404  # Dans aucune équipe.
    cook = api(party.cook)
    assert cook("post", "sheet", pk).status_code == 403
    assert cook("get", "team-list").status_code == 403
    assert cook("get", "booking", pk).status_code == 403
    assert api(party.host)("get", "booking", pk).status_code == 403
    maid = api(party.person("eva", "femme_de_chambre"))
    assert maid("get", "sheet-list").status_code == 403


def test_composer_une_equipe_par_la_route(party, api):  # noqa: F811
    host = api(party.host)
    data = host("get", "team-list").json()
    assert {p["name"] for p in data["people"]} >= {"awa T", "sam T", "tom T"}
    body = {"team": "technique", "user_ids": [str(party.tech.user_id)]}
    data = host("put", "team-list", body=body).json()
    found = {row["team"]: [m["name"] for m in row["members"]] for row in data["teams"]}
    assert found["technique"] == ["tom T"] and found["cuisine"] == ["awa T"]


def test_une_option_n_apparait_pas_dans_les_fiches(party, api):  # noqa: F811
    other = party.ask(party.slot(party.b), title="Séminaire")
    options.take(other.pk, expected_version=other.version)
    rows = api(party.host)("get", "sheet-list").json()
    assert [r["title"] for r in rows] == ["Mariage"]


def test_le_personnel_demande_par_la_fiche(party):
    want = {"label": "Service en salle", "team": "salle", "guests": 6, "starts_at": at(18)}
    row = item("personnel", **want, ends_at=at(23))
    draft(party)
    for wrong in ({"ends_at": None}, {"guests": None}, {"team": ""}, {"ends_at": at(17)}):
        refused("PERSONNEL_INCOMPLET", change, party, {**row, **wrong})
    refused("HEURE_OBLIGATOIRE", change, party, {**row, "starts_at": None})
    change(party, row)
    day = at(18).date()
    after = day + datetime.timedelta(days=1)
    find = {"establishment_id": party.pk, "team": "salle", "first": day, "last": day}
    assert sheets.staff(**find) == []  # Un brouillon n'engage personne.
    publish(party)
    (found,) = sheets.staff(**find)
    assert (found.guests, found.label, found.ends_at.hour) == (6, "Service en salle", 23)
    assert sheets.staff(**{**find, "team": "cuisine"}) == []
    assert sheets.staff(**{**find, "first": after, "last": after}) == []
    # La version suivante reprend la demande.
    again = sheets.create(party.booking.pk, user_id=party.host.user_id)
    copy = again.items.get(kind="personnel")
    assert (copy.guests, copy.ends_at.hour) == (6, 23)

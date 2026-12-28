"""Formations, certificats, matrice et effet sur le planning (8.1)."""

import datetime

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction

from apps.core.models import DomainEvent, Notification
from apps.core.services import rights
from apps.hr.models import Certificate, Department, Employee
from apps.hr.services import accounts, common, deadlines, lists, trainings

from .conftest import acting
from .test_employees import refused
from .test_planning import DAY, Board, desk, sign, week  # noqa: F401

pytestmark = pytest.mark.django_db
D = datetime.date
TODAY = D(2026, 6, 15)
PDF = b"%PDF-1.4 essai"


@pytest.fixture
def june(monkeypatch):
    monkeypatch.setattr(common, "today", lambda: TODAY)


def certify(employee, training, issued_on=TODAY, **values):
    return trainings.certify(
        employee.pk, training_id=training.pk, issued_on=issued_on, issuer="Croix-Rouge", **values
    )


def require(site, training, effect, **target):
    training.refresh_from_db()
    return trainings.set_requirements(
        site.rights,
        training.pk,
        expected_version=training.version,
        rows=[{"effect": effect, **target}],
    )


def test_catalogue_and_certificate_length(site, june):
    aid = trainings.create(name="Secourisme", valid_months=24)
    refused("CODE_EXISTANT", trainings.create, name="secourisme")
    refused("VALEUR_INVALIDE", trainings.create, name="Autre", valid_months=0)
    marie = site.hire()
    row = certify(marie, aid, D(2026, 1, 31))
    assert row.expires_on == D(2028, 1, 30)
    assert certify(marie, aid, D(2026, 1, 1), expires_on=D(2026, 7, 1)).expires_on == D(2026, 7, 1)
    refused("DATE_INVALIDE", certify, marie, aid, TODAY + DAY)
    refused("PERIODE_INVALIDE", certify, marie, aid, TODAY, expires_on=TODAY - DAY)
    # Un renouvellement garde l'ancien (RG-FOR-02), et la base interdit de réécrire.
    assert marie.certificates.count() == 2
    with pytest.raises(IntegrityError), transaction.atomic():
        Certificate.objects.filter(pk=row.pk).update(expires_on=D(2030, 1, 1))
    with pytest.raises(IntegrityError), transaction.atomic():
        row.delete()


def test_a_session_gives_a_certificate_to_those_present(site, june):
    fire = trainings.create(name="Incendie", valid_months=12)
    marie, paul = site.hire(), site.hire("Paul", "Kabila")
    values = {"held_on": D(2026, 6, 10), "trainer": "Pompiers"}
    row = trainings.plan(
        site.rights,
        site.pk,
        training_id=fire.pk,
        employee_ids=[marie.pk, paul.pk],
        cost=50,
        currency="usd",
        **values,
    )
    assert (row.currency, row.people.count()) == ("USD", 2)
    refused(
        "DEVISE_INCONNUE",
        trainings.plan,
        site.rights,
        site.pk,
        training_id=fire.pk,
        cost=5,
        **values,
    )
    refused("PRESENCE_INVALIDE", trainings.hold, site.pk, row.pk, expected_version=1,
            present_ids=[site.hire("Ana", "X").pk])  # fmt: skip
    trainings.hold(site.pk, row.pk, expected_version=1, present_ids=[marie.pk])
    kept = marie.certificates.get()
    assert (kept.issued_on, kept.expires_on) == (D(2026, 6, 10), D(2027, 6, 9))
    assert (kept.issuer, kept.session_id) == ("Pompiers", row.pk)
    assert not paul.certificates.exists()
    refused("SEANCE_CLOSE", trainings.cancel, site.pk, row.pk, expected_version=2)
    late = trainings.plan(site.rights, site.pk, training_id=fire.pk, employee_ids=[paul.pk],
                          held_on=TODAY + DAY, trainer="Pompiers")  # fmt: skip
    refused("DATE_INVALIDE", trainings.hold, site.pk, late.pk, expected_version=1,
            present_ids=[paul.pk])  # fmt: skip


def test_matrix_states(site, june):
    aid = trainings.create(name="Secourisme")
    names = {"Un": 400, "Deux": 20, "Trois": -1, "Quatre": None}
    for name, left in names.items():
        person = site.hire(name, name)
        if left is not None:
            certify(person, aid, D(2025, 1, 1), expires_on=TODAY + left * DAY)
    cook = site.hire("Paul", "Kabila", site.kitchen, site.cook)
    require(site, aid, "alerte", position_id=site.maid.pk)

    def read(**values):
        found = trainings.matrix(site.rights, site.pk, day=TODAY, horizon=60, **values)
        return {p["employee"].split()[0]: [c["state"] for c in p["cells"]] for p in found["people"]}

    assert read() == {
        "Un": ["valable"],
        "Deux": ["bientot"],
        "Trois": ["expiree"],
        "Quatre": ["manquante"],
        "Paul": [],  # Rien ne l'exige de lui.
    }
    assert set(read(department_id=site.kitchen.pk)) == {cook.first_name}
    assert read(working=True) == {}
    # Retiré pour erreur : il reste au dossier, sans compter.
    row = Certificate.objects.get(employee__first_name="Un")
    refused("MOTIF_REQUIS", trainings.withdraw, row.pk, reason=" ")
    trainings.withdraw(row.pk, reason="Faux certificat")
    assert read()["Un"] == ["manquante"]
    refused("CERTIFICAT_FIGE", trainings.withdraw, row.pk, reason="Encore")


def test_a_blocking_certificate_stops_a_new_shift_only(site, desk):  # noqa: F811
    aid = trainings.create(name="Secourisme", valid_months=12)
    published = desk.draft()
    desk.put(published)
    desk.publish(published)  # Avant que l'exigence existe.
    require(site, aid, "blocage", position_id=site.maid.pk)

    again = desk.draft()
    assert desk.found(again)["CERTIFICATION_MANQUANTE"]["level"] == "alerte"
    desk.put(again, day=1)
    assert desk.found(again)["CERTIFICATION_MANQUANTE"]["level"] == "blocage"
    refused("CERTIFICATION_MANQUANTE", desk.publish, again)

    # Valable le lundi seulement : le mardi bloque encore.
    certify(desk.maria, aid, common.today(), expires_on=desk.week)
    issue = desk.found(again)["CERTIFICATION_MANQUANTE"]
    assert (issue["level"], issue["day"]) == ("blocage", desk.week + DAY)
    certify(desk.maria, aid, common.today())
    assert "CERTIFICATION_MANQUANTE" not in desk.found(again)


def test_requirements_stay_in_one_s_perimeter(site, elsewhere):
    aid = trainings.create(name="Hygiène")
    require(site, aid, "blocage", department_id=elsewhere.pk)
    here = site.person("lia", "responsable_rh", [site.pk])
    held = rights.for_membership(here.pk)
    aid.refresh_from_db()
    with pytest.raises(Department.DoesNotExist):
        trainings.set_requirements(
            held, aid.pk, expected_version=aid.version,
            rows=[{"department_id": elsewhere.pk, "effect": "alerte"}],
        )  # fmt: skip
    trainings.set_requirements(
        held, aid.pk, expected_version=aid.version,
        rows=[{"position_id": site.cook.pk, "effect": "alerte"}],
    )  # fmt: skip
    assert aid.requirements.count() == 2  # Celle de l'autre hôtel reste.
    away = Employee.objects.get(pk=site.hire("Zoé", "Loin", elsewhere).pk)
    with pytest.raises(Employee.DoesNotExist):
        trainings.plan(held, site.pk, training_id=aid.pk, employee_ids=[away.pk],
                       held_on=TODAY, trainer="X")  # fmt: skip


def test_expiry_warns_the_person_the_chief_and_hr_once(site, june, monkeypatch):
    marie, lead = site.hire(), site.hire("Chloé", "Mbuyi")
    member = site.person("marie", "femme_de_chambre")
    accounts.link(marie.pk, expected_version=1, membership_id=member.pk)
    accounts.link(lead.pk, expected_version=1, membership_id=site.chief.pk)
    lists.update_department(site.floors.pk, expected_version=1, name="Étages", manager_id=lead.pk)
    aid = trainings.create(name="Secourisme")
    certify(marie, aid, D(2025, 1, 1), expires_on=TODAY + 60 * DAY)
    kind = "employee.deadline_certification"

    def told():
        rows = Notification.objects.filter(kind=kind)
        return set(rows.values_list("membership_id", flat=True)), rows.count()

    deadlines.warn()
    deadlines.warn()
    assert {member.pk, site.chief.pk, site.head.pk} <= told()[0]
    assert told()[1] == len(told()[0])
    assert DomainEvent.objects.filter(kind="hr.certificate_expiring").count() == 1
    monkeypatch.setattr(common, "today", lambda: TODAY + 30 * DAY)
    deadlines.warn()
    assert told()[1] == 2 * len(told()[0])

    # Expirée : signalée seulement si le poste l'exige ; renouvelée : plus rien.
    monkeypatch.setattr(common, "today", lambda: TODAY + 90 * DAY)

    def listed():
        rows = deadlines.listing(site.rights, site.pk)
        return [r["label"] for r in rows if r["kind"] == "certification"]

    assert listed() == []
    require(site, aid, "alerte", department_id=site.floors.pk)
    assert listed() == ["Secourisme"]
    certify(marie, aid, TODAY + 80 * DAY)
    assert listed() == []


def test_routes(site, api):
    marie, cook = site.hire(), site.hire("Paul", "Kabila", site.kitchen, site.cook)
    lead = site.hire("Chloé", "Mbuyi")
    accounts.link(lead.pk, expected_version=1, membership_id=site.chief.pk)
    lists.update_department(site.floors.pk, expected_version=1, name="Étages", manager_id=lead.pk)
    row = api(site.head, "post", "trainings", {"name": "Hygiène", "valid_months": 12}, 201)
    api(site.chief, "post", "trainings", {"name": "Non"}, 403)
    target = {"position_id": str(site.maid.pk), "effect": "blocage"}
    row = api(
        site.head, "put", f"trainings/{row['id']}/requirements",
        {"version": 1, "requirements": [target]},
    )  # fmt: skip
    assert row["requirements"][0]["target"] == "Femme de chambre"

    path = f"employees/{marie.pk}/certificates"
    data = {"training_id": row["id"], "issued_on": "2026-06-01", "issuer": "Labo",
            "file": SimpleUploadedFile("a.pdf", PDF)}  # fmt: skip
    kept = api(site.head, "post", path, status=201, data=data)[0]
    assert (kept["has_file"], kept["expires_on"]) == (True, "2027-05-31")
    assert api(site.chief, "get", f"certificates/{kept['id']}/file").content == PDF
    api(site.chief, "get", f"employees/{cook.pk}/certificates", status=404)
    api(site.chief, "post", f"certificates/{kept['id']}/withdraw", {"reason": "x"}, 403)

    seen = api(site.chief, "get", "skills-matrix")
    assert {p["employee"] for p in seen["people"]} == {"Marie Ilunga", "Chloé Mbuyi"}
    assert [d["name"] for d in seen["departments"]] == ["Étages"]
    options = api(site.head, "get", "training-options")
    assert len(options["people"]) == 3

    body = {"training_id": row["id"], "held_on": "2026-06-02", "trainer": "Labo",
            "employee_ids": [str(cook.pk)]}  # fmt: skip
    session = api(site.head, "post", "training-sessions", body, 201)
    session = api(
        site.head, "put", f"training-sessions/{session['id']}",
        {**body, "version": 1, "cost": "12.50", "currency": "USD"},
    )  # fmt: skip
    assert session["cost"] == "12.50"
    session = api(
        site.head, "post", f"training-sessions/{session['id']}/hold",
        {"version": 2, "present_ids": [str(cook.pk)]},
    )  # fmt: skip
    assert session["status"] == "tenue"
    with acting(site.head):
        assert cook.certificates.count() == 1

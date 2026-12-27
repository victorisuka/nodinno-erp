"""Données privées et comptes de paiement : chiffrés, journalisés, accordés à deux (10.3, 15.3)."""

import io

import pytest
from PIL import Image

from apps.core.models import AuditLog, Notification, StoredFile
from apps.hr.models import EmployeeBank, EmployeePrivate
from apps.hr.services import accounts

pytestmark = pytest.mark.django_db
SECRET = {
    "version": 0,
    "birth_date": "1990-05-01",
    "address": "12 avenue du Lac",
    "document_type": "Carte d'électeur",
    "document_number": "ZX-998877",
    "emergency_name": "Joseph",
    "emergency_phone": "0812345678",
    "dependants": [{"name": "Petit Louis", "birth_date": "2020-01-01"}],
}
ACCOUNT = {
    "kind": "banque",
    "holder": "Marie Ilunga",
    "institution": "Banque du Lac",
    "account": "0001 2233 4455",
}


def journal():
    return str(list(AuditLog.objects.values_list("action", "before", "after")))


def test_private_data_is_sealed_and_each_reading_is_logged(site, api):
    employee = site.hire()
    path = f"employees/{employee.pk}/private"
    assert api(site.head, "get", path)["version"] == 0
    saved = api(site.head, "put", path, SECRET)
    assert (saved["version"], saved["emergency_phone"]) == (1, "+243812345678")
    sealed = EmployeePrivate.objects.get().payload_encrypted
    for word in ("Lac", "998877", "1990", "Louis"):
        assert word not in sealed and word not in journal()
    assert api(site.head, "get", path)["dependants"][0]["birth_date"] == "2020-01-01"
    assert AuditLog.objects.filter(action="employee.view_private").count() == 2
    log = AuditLog.objects.get(action="employee.edit_private")
    assert "address" in log.after["fields"] and "nationality" not in log.after["fields"]
    # Jamais dans la liste ni dans le dossier.
    for shown in ("employees", f"employees/{employee.pk}"):
        assert "Lac" not in str(api(site.head, "get", shown))
    assert api(site.head, "put", path, SECRET, status=409)["code"] == "VERSION_DEPASSEE"


def test_private_data_needs_its_right(site, api):
    path = f"employees/{site.hire().pk}/private"
    api(site.boss, "get", path, status=403)  # Le Directeur voit l'annuaire, pas la vie privée.
    assert AuditLog.objects.filter(action="access.denied").exists()
    assert not AuditLog.objects.filter(action="employee.view_private").exists()
    wrong = {**SECRET, "document_type": ""}
    assert api(site.head, "put", path, wrong, status=409)["code"] == "PIECE_INCOMPLETE"
    wrong = {**SECRET, "birth_date": "2999-01-01"}
    assert api(site.head, "put", path, wrong, status=409)["code"] == "DATE_INVALIDE"


def test_a_payment_account_takes_two_people(site, api):
    employee = site.hire()
    accounts.link(employee.pk, expected_version=1, membership_id=site.chief.pk)
    path = f"employees/{employee.pk}/bank-accounts"
    body = api(site.head, "post", path, ACCOUNT, status=201)
    row = body["accounts"][0]
    assert (row["hint"], row["status"], row["mine"], row["readable"], body["told"]) == (
        "4455",
        "en_attente",
        True,
        False,
        True,
    )
    assert "2233" not in journal() + EmployeeBank.objects.get().details_encrypted
    told = Notification.objects.filter(
        membership=site.chief, kind__startswith="employee."
    ).values_list("kind", flat=True)
    assert list(told) == ["employee.bank_asked"]
    assert Notification.objects.filter(membership=site.boss, kind="employee.bank_pending").exists()
    assert api(site.head, "post", path, ACCOUNT, status=409)["code"] == "PROPOSITION_EN_ATTENTE"
    one = f"bank-accounts/{row['id']}"
    api(site.head, "post", f"{one}/confirm", {}, status=403)
    api(site.head, "post", f"{one}/reveal", {}, status=403)  # « Personne désignée » seulement.
    assert api(site.boss, "get", "bank-accounts/pending")[0]["name"] == "Marie Ilunga"
    # Qui accorde lit ce qu'il accorde, tant que la demande attend.
    assert api(site.boss, "post", f"{one}/reveal", {})["account"] == "000122334455"
    assert AuditLog.objects.filter(action="employee.view_bank").count() == 1
    done = api(site.boss, "post", f"{one}/confirm", {})["accounts"][0]
    assert (done["status"], done["readable"]) == ("en_vigueur", False)
    api(site.boss, "post", f"{one}/reveal", {}, status=403)
    assert "employee.bank_changed" in set(
        Notification.objects.filter(
            membership=site.chief, kind__startswith="employee."
        ).values_list("kind", flat=True)
    )
    assert api(site.boss, "post", f"{one}/confirm", {}, status=409)["code"] == "PROPOSITION_TRAITEE"


def test_a_new_account_replaces_the_old_and_can_be_withdrawn(site, api):
    path = f"employees/{site.hire().pk}/bank-accounts"
    for account in ("0812345678", "0899999999"):
        body = {**ACCOUNT, "kind": "mobile", "institution": "Opérateur", "account": account}
        row = api(site.head, "post", path, body, status=201)["accounts"][0]
        api(site.boss, "post", f"bank-accounts/{row['id']}/confirm", {})
    assert [r["status"] for r in api(site.boss, "get", path)["accounts"]] == [
        "en_vigueur",
        "remplace",
    ]
    row = api(site.head, "post", path, ACCOUNT, status=201)["accounts"][0]
    left = api(site.head, "post", f"bank-accounts/{row['id']}/reject", {})["accounts"]
    assert [r["status"] for r in left] == ["refuse", "en_vigueur", "remplace"]
    short = {**ACCOUNT, "account": "12"}
    assert api(site.head, "post", path, short, status=409)["code"] == "COMPTE_INVALIDE"


def test_nobody_approves_the_own_account(site, api):
    employee = site.hire()
    accounts.link(employee.pk, expected_version=1, membership_id=site.boss.pk)
    path = f"employees/{employee.pk}/bank-accounts"
    row = api(site.head, "post", path, ACCOUNT, status=201)["accounts"][0]
    assert api(site.boss, "get", path)["accounts"][0]["decidable"] is False
    assert api(site.boss, "get", "bank-accounts/pending") == []
    refused = api(site.boss, "post", f"bank-accounts/{row['id']}/confirm", {}, status=409)
    assert refused["code"] == "AUTO_APPROBATION"
    assert not Notification.objects.filter(
        membership=site.boss, kind="employee.bank_pending"
    ).exists()


def test_photo_is_redrawn_and_leaves_no_file(site, api):
    employee = site.hire()
    path = f"employees/{employee.pk}/photo"
    assert api(site.head, "get", path, status=204).content == b""
    out = io.BytesIO()
    Image.new("RGB", (1200, 900), "red").save(out, "PNG")
    for _ in range(2):
        out.seek(0)
        out.name = "p.png"
        assert api(site.head, "post", path, data={"file": out})["has_photo"] is True
    assert (
        StoredFile.objects.filter(name__startswith="photo-").count() == 1
    )  # L'ancienne photo est effacée.
    shown = api(site.boss, "get", path)
    assert Image.open(io.BytesIO(shown.content)).size == (600, 450)
    bad = io.BytesIO(b"%PDF-1.4")
    bad.name = "p.pdf"
    refused = api(site.head, "post", path, data={"file": bad}, status=409)
    assert refused["code"] == "PHOTO_INVALIDE"
    api(site.head, "delete", path, status=204)
    assert not StoredFile.objects.filter(name__startswith="photo-").exists()


def test_creation_through_the_api(site, api):
    body = {
        "first_name": "Marie",
        "last_name": "Ilunga",
        "birth_date": "1990-05-01",
        "assignment": {
            "department_id": str(site.floors.pk),
            "position_id": str(site.maid.pk),
            "starts_on": "2026-01-01",
        },
    }
    made = api(site.head, "post", "employees", body, status=201)
    assert (made["number"], made["place"]["department"], made["whole"]) == (
        "S00001",
        "Étages",
        True,
    )
    again = api(site.head, "post", "employees", body, status=409)
    assert again["code"] == "DOUBLON_PROBABLE"
    assert (again["candidates"][0]["visible"], "1990" in str(again)) == (True, False)
    api(site.boss, "post", "employees", body, status=403)
    row = made["assignments"][0]
    api(site.head, "delete", f"assignments/{row['id']}?version=1", status=409)
    # L'invitation crée un compte : elle demande aussi le droit du CORE.
    invite = {"version": 1, "email": "marie@example.test"}
    api(site.head, "post", f"employees/{made['id']}/invitation", invite, status=403)

# ruff: noqa: F401, F811 — les fixtures importées portent le nom des paramètres.
"""Qui lit et qui signe ; pièces du dossier, modèles, échéances (10, 14)."""

import datetime

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.models import AuditLog, Notification, StoredFile
from apps.hr.models import EmployeeDocument
from apps.hr.services import common, contracts, deadlines, papers, templates

from .test_contracts import PAY, PDF, fixed, law, marie, prepare, sign, tells_pay
from .test_employees import refused

pytestmark = pytest.mark.django_db
D = datetime.date
DAY = datetime.timedelta(days=1)


def upload(content=PDF):
    return SimpleUploadedFile("piece.pdf", content, content_type="application/pdf")


def test_from_the_form_to_the_signature(site, law, marie, api):
    options = api(site.head, "get", "contract-options")
    body = {
        "legal_entity_id": options["legal_entities"][0]["id"],
        "kind": "duree_indeterminee",
        "starts_on": "2026-01-01",
        "position_id": str(site.maid.pk),
        "weekly_hours": "45",
        "salary": {"amount": "450.00", "currency": "USD", "frequency": "mois"},
    }
    made = api(site.head, "post", f"employees/{marie.pk}/contracts", body, status=201)
    path, terms = f"contracts/{made['id']}", made["versions"][0]
    assert terms["has_salary"] and not tells_pay(made)
    assert api(site.head, "get", f"{path}/check?signed_on={common.today()}") == []
    data = {"version": made["version"], "signed_on": common.today(), "file": upload()}
    signed = api(site.head, "post", f"{path}/sign", data=data)
    assert (signed["status"], signed["versions"][0]["has_file"]) == ("actif", True)
    shown = api(site.head, "post", f"contract-versions/{terms['id']}/salary")
    assert shown["salary"]["amount"] == "450.00"
    assert AuditLog.objects.filter(action="employment_contract.view_salary").count() == 1
    file = api(site.head, "get", f"contract-versions/{terms['id']}/file")
    assert file.content == PDF and "no-store" in file["Cache-Control"]
    assert len(api(site.head, "get", f"employees/{marie.pk}/contracts")) == 1


def test_a_chief_reads_neither_contract_nor_salary(site, law, marie, api):
    from apps.hr.services import accounts, lists

    chief = site.hire("Chloé", "Chef")
    accounts.link(chief.pk, expected_version=chief.version, membership_id=site.chief.pk)
    lists.update_department(site.floors.pk, expected_version=1, name="Étages", manager_id=chief.pk)
    row = sign(prepare(site, marie, salary=PAY))
    first = row.versions.get()
    api(site.chief, "get", f"employees/{marie.pk}")
    for path in (f"employees/{marie.pk}/contracts", f"contracts/{row.pk}", "deadlines"):
        api(site.chief, "get", path, status=403)
    api(site.chief, "post", f"contract-versions/{first.pk}/salary", status=403)
    papers.add(marie.pk, category="diplome", name="CAP", content=PDF)
    assert api(site.chief, "get", f"employees/{marie.pk}/documents") == {
        "categories": [],
        "documents": [],
    }


def test_the_director_reads_but_does_not_sign(site, law, marie, api):
    row = prepare(site, marie, salary=PAY)
    api(site.boss, "get", f"contracts/{row.pk}")
    data = {"version": 1, "signed_on": common.today()}
    api(site.boss, "post", f"contracts/{row.pk}/sign", status=403, data=data)


def test_papers_follow_their_category(site, marie, api):
    path = f"employees/{marie.pk}/documents"
    for category in ("diplome", "identite"):
        body = {"category": category, "name": category, "file": upload()}
        api(site.head, "post", path, status=201, data=body)
    seen = api(site.boss, "get", path)["documents"]
    assert [d["category"] for d in seen] == ["diplome"]
    hidden = EmployeeDocument.objects.get(category="identite")
    api(site.boss, "get", f"documents/{hidden.pk}", status=403)
    api(site.head, "get", f"documents/{hidden.pk}")
    assert AuditLog.objects.filter(action="employee.view_document").count() == 1
    api(site.boss, "delete", f"documents/{hidden.pk}", status=403)
    count = StoredFile.objects.count()
    api(site.head, "delete", f"documents/{hidden.pk}", status=204)
    assert StoredFile.objects.count() == count - 1
    bad = {"category": "diplome", "name": "x", "file": upload(b"MZ programme")}
    assert api(site.head, "post", path, status=409, data=bad)["code"] == "DOCUMENT_INVALIDE"


def test_a_template_fills_itself_and_guards_the_salary(
    site,
    law,
    marie,
    api,
):
    row = sign(prepare(site, marie, salary=PAY))
    first = row.versions.get()
    path = f"contract-versions/{first.pk}/document"
    assert api(site.head, "get", path, status=409)["code"] == "MODELE_MANQUANT"
    values = {"target": "duree_indeterminee", "title": "Contrat"}
    refused("CHAMP_INCONNU", templates.save, body="{{religion}}", **values)
    template = templates.save(
        body="# Parties\n{{salarie}} <b> {{salaire}} {{ terme }} {{naissance}}", **values
    )
    text = templates.fill(template, row, first)
    assert "Marie Ilunga <b> 450 USD par mois …" in text and "01/05/1990" in text
    assert api(site.head, "get", path).content.startswith(b"%PDF")
    # Le Directeur lit le salaire, pas les données privées.
    api(site.boss, "get", path, status=403)
    templates.save(target="attestation_emploi", title="Attestation", body="{{salarie}}")
    assert api(site.boss, "get", f"contracts/{row.pk}/certificate").content.startswith(b"%PDF")


def test_deadlines_warn_once_per_step(site, law, marie, monkeypatch):
    today = common.today()
    sign(fixed(site, marie, D(2026, 1, 1), today + 45 * DAY))
    papers.add(
        marie.pk, category="permis_travail", name="Permis", content=PDF, expires_on=today + 5 * DAY
    )
    kinds = Notification.objects.filter(kind__startswith="employee.deadline", membership=site.head)
    assert deadlines.warn() == 2 and deadlines.warn() == 0
    assert set(kinds.values_list("kind", flat=True)) == {
        "employee.deadline_terme",
        "employee.deadline_document",
    }
    monkeypatch.setattr(common, "today", lambda: today + 16 * DAY)
    assert deadlines.warn() == 1  # 29 jours avant le terme ; le permis est passé.
    # Un permis renouvelé fait taire l'ancien.
    renewed = {"category": "permis_travail", "name": "Permis 2", "content": PDF}
    papers.add(marie.pk, expires_on=today + 900 * DAY, **renewed)
    found = deadlines.listing(site.rights, site.pk)
    assert [item["kind"] for item in found] == ["terme", "version_signee"]


def test_the_list_says_who_works_without_a_contract(site, marie, api):
    found = api(site.head, "get", "deadlines")
    assert [(item["kind"], item["employee"]) for item in found] == [
        ("sans_contrat", "Marie Ilunga")
    ]


def test_another_company_is_not_shown(site, law, marie, elsewhere):
    """Droit limité à un établissement : seuls les contrats de sa société."""
    from apps.core.services import rights

    row = prepare(site, marie)
    local = site.person("lucie", "responsable_rh", places=[elsewhere.establishment_id])
    seen = rights.for_membership(local.pk)
    assert not contracts.visible(seen).filter(pk=row.pk).exists()


def test_the_social_profile_proposes_and_never_applies(site, api):
    profile = api(site.head, "get", "social-profile")
    topic = next(r for r in profile["rules"] if r["code"] == "fixed_term_max_months")
    assert topic["proposal"]["value"] == 24 and topic["rows"] == []
    assert next(r for r in profile["rules"] if r["code"] == "min_age")["proposal"] is None

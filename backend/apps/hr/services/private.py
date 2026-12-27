"""Données privées d'un salarié : un bloc chiffré, ouvert par un geste journalisé (10.3).

Ni religion, ni opinion politique, ni appartenance syndicale : ces champs n'existent pas (3.1).
"""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.core.services.legal_entities import VersionConflict
from apps.socle.services import customers

from ..models import EmployeePrivate
from . import common

EMPTY = {
    "birth_date": None,
    "address": "",
    "nationality": "",
    "document_type": "",
    "document_number": "",
    "social_number": "",
    "emergency_name": "",
    "emergency_relation": "",
    "emergency_phone": "",
    "dependants": [],
}


def _content(employee_id) -> tuple[dict, int]:
    row = EmployeePrivate.objects.filter(employee_id=employee_id).first()
    if row is None:
        return dict(EMPTY), 0
    return {**EMPTY, **common.unseal(row.payload_encrypted)}, row.version


def birth_date(employee_id) -> str | None:
    """Pour reconnaître un doublon, sans l'afficher : rien à journaliser."""
    return _content(employee_id)[0]["birth_date"]


def read(employee) -> dict:
    """En clair ; la consultation est journalisée, sans aucune valeur."""
    content, version = _content(employee.pk)
    audit.record("employee.view_private", employee)
    return {**content, "version": version}


def _clean(values) -> dict:
    clean = {}
    for field, empty in EMPTY.items():
        value = values.get(field, empty)
        clean[field] = common.text(value) if empty == "" else value
    if clean["emergency_phone"]:
        clean["emergency_phone"] = customers.normalise_phone(clean["emergency_phone"])
    if clean["document_number"] and not clean["document_type"]:
        raise Refused("Précisez la pièce d'identité.", code="PIECE_INCOMPLETE")
    if clean["birth_date"] is not None:
        if clean["birth_date"] >= common.today():
            raise Refused("Cette date de naissance est à venir.", code="DATE_INVALIDE")
        clean["birth_date"] = clean["birth_date"].isoformat()
    clean["dependants"] = [
        {
            "name": common.needed(row["name"], "Nommez chaque personne à charge."),
            "relation": common.text(row.get("relation")),
            "birth_date": row["birth_date"].isoformat() if row.get("birth_date") else None,
        }
        for row in clean["dependants"] or []
    ]
    return clean


def write(employee_id, *, expected_version, **values) -> dict:
    """Le journal dit quels champs ont changé, jamais leur valeur."""
    clean = _clean(values)
    with transaction.atomic():
        employee = common.open_file(employee_id)
        before, version = _content(employee.pk)
        if version != expected_version:
            raise VersionConflict
        EmployeePrivate.objects.update_or_create(
            employee=employee,
            defaults={"payload_encrypted": common.seal(clean), "version": version + 1},
        )
        fields = sorted(field for field in EMPTY if before[field] != clean[field])
        audit.record("employee.edit_private", employee, after={"fields": fields})
    return {**clean, "version": version + 1}

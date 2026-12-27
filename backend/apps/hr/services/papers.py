"""Pièces du dossier, classées par catégorie : chacune a ses lecteurs (3.1, 10.3)."""

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, uploads

from ..models import EmployeeDocument
from . import common, scope

Category = EmployeeDocument.Category
CONTRACT, PRIVATE = "employment_contract.view", "employee.view_private"
READS = {
    Category.DIPLOMA: CONTRACT,
    Category.CERTIFICATE: CONTRACT,
    Category.OTHER: CONTRACT,
    Category.IDENTITY: PRIVATE,
    Category.PERMIT: PRIVATE,
    Category.SOCIAL: PRIVATE,
    Category.DISCIPLINE: PRIVATE,
}


def readable(rights, employee) -> list[str]:
    """Catégories que la personne peut lire dans ce dossier."""
    open_to = {
        code: scope.employees(rights, code).filter(pk=employee.pk).exists()
        for code in (CONTRACT, PRIVATE)
    }
    return [category.value for category, code in READS.items() if open_to[code]]


def add(
    employee_id, *, category, name, content, issued_on=None, expires_on=None
) -> EmployeeDocument:
    if issued_on and expires_on and expires_on < issued_on:
        raise Refused("La fin de validité précède la date de la pièce.", code="PERIODE_INVALIDE")
    name = common.needed(name, "Nommez ce document.")
    body, content_type, extension = uploads.checked(content)
    with transaction.atomic():
        employee = common.open_file(employee_id)
        row = EmployeeDocument.objects.create(
            employee=employee,
            category=category,
            name=name,
            issued_on=issued_on,
            expires_on=expires_on,
            file=files.store(
                body, name=f"{category}-{employee.number}.{extension}", content_type=content_type
            ),
            added_by_id=current().user_id,
        )
        audit.record("employee.add_document", employee, after={"category": category})
        common.changed()
    return row


def read(row) -> bytes:
    """Chaque ouverture est journalisée."""
    audit.record("employee.view_document", row.employee, after={"category": row.category})
    return files.read(row.file)


def remove(pk) -> None:
    """Pièce classée par erreur ou devenue inutile : son fichier est effacé."""
    with transaction.atomic():
        row = EmployeeDocument.objects.select_for_update().get(pk=pk)
        common.open_file(row.employee_id)
        audit.record("employee.remove_document", row.employee, before={"category": row.category})
        stored = row.file
        row.delete()
        files.remove(stored)
        common.changed()

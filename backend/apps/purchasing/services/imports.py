"""Import de fournisseurs depuis un CSV : simulé d'abord, écrit ensuite (3.1, EF-TRA-30)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, csv_files

from ..models import ListStatus, SupplierCategory
from . import lists, suppliers

MAX_BYTES = 2 * 1024 * 1024
MAX_LINES = 500
HEADERS = {
    "code": ("code",),
    "name": ("nom", "raison sociale", "raison_sociale", "fournisseur"),
    "category": ("catégorie", "categorie"),
    "tax": ("identifiant fiscal", "identifiant_fiscal", "nif"),
    "contact": ("contact", "personne"),
    "phone": ("téléphone", "telephone", "tel", "tél"),
    "email": ("e-mail", "email", "mail", "courriel"),
    "address": ("adresse",),
    "city": ("ville",),
    "currency": ("devise",),
    "lead_time": ("délai", "delai", "délai (jours)", "delai (jours)"),
}
CREATED, DOUBLE, ERROR = "a_creer", "doublon", "erreur"
CODE = "IMPORT_INVALIDE"


def _values(cells) -> dict:
    values = {"code": cells["code"], "name": cells["name"], "currency": cells["currency"]}
    if cells["category"]:
        wanted = cells["category"].casefold()
        rows = lists.rows(SupplierCategory).filter(status=ListStatus.ACTIVE)
        found = next((row for row in rows if row.name.casefold() == wanted), None)
        if found is None:
            raise Refused(f"Catégorie inconnue : {cells['category']}.")
        values["category_id"] = found.pk
    if cells["tax"]:
        values["tax_identifiers"] = [{"type": "NIF", "value": cells["tax"][:100]}]
    if cells["lead_time"]:
        if not cells["lead_time"].isdigit() or int(cells["lead_time"]) > 365:
            raise Refused(f"Délai illisible : {cells['lead_time']}.")
        values["lead_time_days"] = int(cells["lead_time"])
    if any(cells[field] for field in ("contact", "phone", "email")):
        values["contacts"] = [
            {"name": cells["contact"][:100], "phone": cells["phone"], "email": cells["email"]}
        ]
    if cells["address"] or cells["city"]:
        values["addresses"] = [
            {
                "kind": "siege",
                "lines": (cells["address"] or cells["city"])[:300],
                "city": cells["city"][:100],
            }
        ]
    if len(cells["name"]) > 120 or len(cells["code"]) > 20:
        raise Refused("Nom (120 caractères) ou code (20) trop long.")
    return values


def _lines(content) -> list[dict]:
    if len(content) > MAX_BYTES:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code=CODE)
    rows = csv_files.rows(content)
    columns = csv_files.columns(rows[0], HEADERS) if rows else {}
    if "name" not in columns:
        raise Refused("La première ligne doit nommer les colonnes, dont « nom ».", code=CODE)
    lines = []
    for number, row in enumerate(rows[1:], start=2):
        if any(cell.strip() for cell in row):
            cells = {
                name: row[columns[name]].strip()
                if name in columns and columns[name] < len(row)
                else ""
                for name in HEADERS
            }
            lines.append({"line": number, "name": cells["name"], "cells": cells})
    if not lines:
        raise Refused("Le fichier ne contient aucun fournisseur.", code=CODE)
    if len(lines) > MAX_LINES:
        raise Refused(f"{MAX_LINES} fournisseurs au plus par fichier.", code=CODE)
    return lines


class _Simulated(Exception):
    pass


def run(content, *, establishment_id, confirm=False) -> list[dict]:
    """[{"line", "name", "status", "message"}]. Sans `confirm`, rien n'est gardé.

    Chaque ligne passe par la vraie création, dans l'ordre : deux lignes proches du même fichier
    se voient donc aussi. Les lignes en erreur et les doublons ne sont jamais créés.
    """
    report = []
    try:
        with transaction.atomic():
            for row in _lines(content):
                status, message = CREATED, ""
                try:
                    with transaction.atomic():
                        suppliers.create(establishment_id=establishment_id, **_values(row["cells"]))
                except suppliers.Duplicate as error:
                    first = error.candidates[0]
                    status, message = DOUBLE, f"Proche de {first['name']} ({first['code']})."
                except Refused as error:
                    status, message = ERROR, str(error.detail)
                report.append(
                    {
                        "line": row["line"],
                        "name": row["name"],
                        "status": status,
                        "message": message,
                    }
                )
            if not confirm:
                raise _Simulated
            created = sum(row["status"] == CREATED for row in report)
            place = Establishment.objects.get(pk=establishment_id)
            audit.record("supplier.import", place, after={"created": created})
    except _Simulated:
        pass
    return report

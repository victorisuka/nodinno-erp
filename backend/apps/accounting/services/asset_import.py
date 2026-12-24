"""Reprise des immobilisations d'un autre système : un CSV, simulé d'abord (section 12.1)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import csv_files

from ..models import AssetFamily, Department
from . import assets, common, ledgers

MAX_BYTES, MAX_LINES = 2 * 1024 * 1024, 2000
CODE = "IMPORT_INVALIDE"
HEADERS = {
    "code": ("code",),
    "label": ("bien", "libellé", "libelle", "nom"),
    "family": ("famille",),
    "establishment": ("établissement", "etablissement"),
    "department": ("service",),
    "location": ("lieu",),
    "serial_number": ("n° de série", "numéro de série", "numero de serie"),
    "acquired_on": ("date d'acquisition", "acquisition"),
    "in_service_on": ("date de mise en service", "mise en service"),
    "cost": ("coût d'entrée", "coût", "cout"),
    "residual": ("valeur résiduelle", "valeur residuelle"),
    "months": ("durée en mois", "duree en mois", "durée"),
    "opening": ("déjà amorti", "deja amorti", "cumul amorti"),
}
NEEDED = {"label", "family", "establishment", "department", "acquired_on", "cost"}


def _table(content) -> list[dict]:
    if len(content) > MAX_BYTES:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code=CODE)
    if content.startswith(b"PK"):
        raise Refused("Enregistrez le classeur au format CSV, puis importez-le.", code=CODE)
    rows = csv_files.rows(content)
    columns = csv_files.columns(rows[0], HEADERS) if rows else {}
    if missing := sorted(HEADERS[name][0] for name in NEEDED - set(columns)):
        raise Refused(f"Colonnes absentes : {', '.join(missing)}.", code=CODE)
    found = [
        {
            "line": rank,
            **{
                name: row[columns[name]].strip()
                if name in columns and columns[name] < len(row)
                else ""
                for name in HEADERS
            },
        }
        for rank, row in enumerate(rows[1:], start=2)
        if any(cell.strip() for cell in row)
    ]
    if not 1 <= len(found) <= MAX_LINES:
        raise Refused(f"De 1 à {MAX_LINES} biens par fichier.", code=CODE)
    return found


def _value(row, name, read, what):
    if not row[name]:
        return None
    try:
        return read(row[name])
    except ValueError:
        raise Refused(f"{what} illisible : « {row[name]} ».", code=CODE) from None


def _data(row, families, places, services) -> dict:
    def known(name, choices, what):
        found = choices.get(row[name].casefold())
        if found is None:
            raise Refused(f"{what} inconnu : « {row[name]} ».", code=CODE)
        return found

    family = known("family", families, "Famille")
    cost = _value(row, "cost", csv_files.decimal, "Coût")
    if cost is None:
        raise Refused("Coût absent.", code=CODE)
    months = _value(row, "months", int, "Durée") or family.months
    return {
        "code": row["code"],
        "label": row["label"],
        "family_id": family.pk,
        "establishment_id": known("establishment", places, "Établissement"),
        "department_id": known("department", services, "Service"),
        "location": row["location"],
        "serial_number": row["serial_number"],
        "acquired_on": _value(row, "acquired_on", csv_files.date, "Date d'acquisition"),
        "in_service_on": _value(row, "in_service_on", csv_files.date, "Date de mise en service"),
        "costs": [{"amount": cost}],
        "components": [
            {
                "cost": cost,
                "residual": _value(row, "residual", csv_files.decimal, "Valeur résiduelle"),
                "opening": _value(row, "opening", csv_files.decimal, "Cumul amorti"),
                "method": family.method,
                "months": months,
                "depreciation_account_id": family.depreciation_account_id,
                "charge_account_id": family.charge_account_id,
            }
        ],
    }


def run(ledger_id, content, *, sites, confirm=False) -> list[dict]:
    """[{line, code, label, message}]. Une seule erreur, ou pas de `confirm` : rien n'est gardé."""
    rows, report = _table(content), []
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        active = {"ledger": ledger, "status": "actif"}
        families = {row.label.casefold(): row for row in AssetFamily.objects.filter(**active)}
        services = {}
        for row in Department.objects.filter(**active):
            services[row.code.casefold()] = services[row.label.casefold()] = row.pk
        places = {}
        for place in ledgers.places(ledger.legal_entity_id).filter(pk__in=sites):
            places[place.code.casefold()] = places[place.name.casefold()] = place.pk
        for row in rows:
            told = {"line": row["line"], "code": row["code"], "label": row["label"], "message": ""}
            try:
                with transaction.atomic():
                    data = _data(row, families, places, services)
                    if data["acquired_on"] is None:
                        raise Refused("Date d'acquisition absente.", code=CODE)
                    told["code"] = assets.create(ledger.pk, data).code
            except Refused as error:
                told["message"] = str(error.detail)
            report.append(told)
        if not confirm or any(row["message"] for row in report):
            transaction.set_rollback(True)
    return report

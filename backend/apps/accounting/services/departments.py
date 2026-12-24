"""Services de la société : l'axe exigé sur chaque charge et chaque produit (11.1, 11.2)."""

from django.db import transaction

from apps.core.services import audit

from ..models import Department
from . import common

Section = Department.Section
# Lecture hôtelière du résultat (11.2) ; chaque société complète ou archive.
DEFAULTS = (
    ("HEB", "Hébergement", Section.OPERATED),
    ("RES", "Restauration", Section.OPERATED),
    ("AUT", "Autres services exploités", Section.OPERATED),
    ("ADM", "Administration", Section.SHARED),
    ("INF", "Informatique et télécoms", Section.SHARED),
    ("VEN", "Ventes et marketing", Section.SHARED),
    ("ENT", "Entretien", Section.SHARED),
    ("ENE", "Énergie, eau et déchets", Section.SHARED),
    ("GES", "Gestion, loyers et assurances", Section.AFTER),
)
TAKEN = "Ce code est déjà celui d'un autre service."


def defaults(ledger) -> None:
    """Rejouable : ne crée que les codes absents."""
    known = set(Department.objects.filter(ledger=ledger).values_list("code", flat=True))
    for code, label, section in DEFAULTS:
        if code not in known:
            Department(ledger=ledger, code=code, label=label, section=section).save()


def propose(ledger_id) -> None:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        defaults(ledger)
        audit.record("department.defaults", ledger)
        common.changed()


def create(ledger_id, *, code, label, section="") -> Department:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = Department(
            ledger=ledger, code=code.strip().upper(), label=label.strip(), section=section
        )
        common.save(row, TAKEN)
        audit.record(
            "department.create",
            row,
            after={"code": row.code, "label": row.label, "section": row.section},
        )
        common.changed()
    return row


def update(ledger_id, department_id, *, expected_version, **changes) -> Department:
    with transaction.atomic():
        common.lock(ledger_id)
        row = Department.objects.select_for_update().get(pk=department_id, ledger_id=ledger_id)
        common.check_version(row, expected_version)
        common.apply(row, changes, action="department.edit", duplicate=TAKEN)
    return row

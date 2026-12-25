"""Contrôles obligatoires : échéance, ordre et rapport (3.3, RG-MPR-03).

L'établissement saisit ses contrôles, leur fréquence et leur organisme : Nodinno n'en propose aucun.
"""

import datetime

from django.db import transaction
from django.db.models import Q

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, parameters, uploads

from ..models import (
    Equipment,
    Inspection,
    InspectionReport,
    ListStatus,
    Location,
    WorkOrder,
)
from . import common, equipment, orders, plans

LEGAL = "Contrôle obligatoire"


def of_place(establishment_id):
    return Inspection.objects.filter(establishment_id=establishment_id)


def followed(rows):
    """Contrôles qui comptent : un équipement sorti n'est plus vérifié (RG-EQU-02)."""
    return rows.filter(status=ListStatus.ACTIVE).filter(
        Q(equipment=None) | ~Q(equipment__status=Equipment.Status.OUT)
    )


def overdue(establishment_id, today):
    return followed(of_place(establishment_id)).filter(next_due_on__lt=today)


def _open_order(row) -> WorkOrder | None:
    return row.orders.exclude(status__in=WorkOrder.ENDED).order_by("-created_at").first()


def _body(establishment_id, values, row=None) -> dict:
    body_id = values.get("body_id")
    if row is not None and body_id is not None and row.body_ref == body_id:
        return {}
    ref, name = equipment.supplier(establishment_id, body_id, values.get("body_name"))
    return {"body_ref": ref, "body_name": name[:150]}


def create(
    establishment_id, *, next_due_on, interval_months, equipment_id=None, location_id=None, **values
) -> Inspection:
    name = common.needed(values.get("name"), "Donnez un nom au contrôle.", "NOM_OBLIGATOIRE")
    if (equipment_id is None) == (location_id is None):
        raise Refused("Choisissez un équipement ou un lieu.", code="LIEU_OBLIGATOIRE")
    with transaction.atomic():
        row = Inspection.objects.create(
            establishment_id=establishment_id,
            name=name,
            equipment=equipment.usable(establishment_id, equipment_id) if equipment_id else None,
            location=common.in_place(Location, establishment_id, location_id, "Lieu")
            if location_id
            else None,
            interval_months=interval_months,
            next_due_on=next_due_on,
            note=common.text(values.get("note")),
            **_body(establishment_id, values),
        )
        audit.record(
            "maintenance_inspection.create",
            row,
            after={"name": name, "due_on": str(next_due_on), "months": interval_months},
        )
        common.changed()
    return row


def update(inspection_id, *, expected_version, next_due_on, interval_months, **values):
    """L'échéance s'avance librement. La repousser reviendrait à sauter le contrôle : c'est
    possible pour corriger une saisie, tant qu'aucun ordre n'est créé et qu'elle n'est pas passée.
    """
    name = common.needed(values.get("name"), "Donnez un nom au contrôle.", "NOM_OBLIGATOIRE")
    with transaction.atomic():
        row = common.locked(Inspection, inspection_id, expected_version)
        if next_due_on > row.next_due_on and (
            row.next_due_on < common.today(row.establishment_id) or _open_order(row)
        ):
            raise Refused(
                "Un contrôle obligatoire ne se repousse pas : déposez son rapport.",
                code="CONTROLE_OBLIGATOIRE",
            )
        common.apply(
            row,
            {
                "name": name,
                "interval_months": interval_months,
                "next_due_on": next_due_on,
                "note": common.text(values.get("note")),
                **_body(row.establishment_id, values, row),
            },
            action="maintenance_inspection.edit",
        )
    return row


def archive(inspection_id, *, expected_version, archived, reason="") -> Inspection:
    """Un contrôle qui ne s'applique plus s'arrête avec un motif, tracé."""
    if archived:
        reason = common.needed(
            reason, "Dites pourquoi ce contrôle ne s'applique plus.", "MOTIF_OBLIGATOIRE"
        )
    with transaction.atomic():
        row = common.locked(Inspection, inspection_id, expected_version)
        common.apply(
            row,
            {
                "status": ListStatus.ARCHIVED if archived else ListStatus.ACTIVE,
                "archive_reason": reason[:300] if archived else "",
            },
            action="maintenance_inspection.status",
        )
    return row


def report(
    inspection_id,
    content,
    *,
    expected_version,
    done_on,
    outcome,
    body_name="",
    next_due_on=None,
    remarks="",
) -> InspectionReport:
    """Dépôt du rapport : il répond à l'échéance en cours et fixe la suivante."""
    body, content_type, extension = uploads.checked(content)
    with transaction.atomic():
        row = common.locked(Inspection, inspection_id, expected_version)
        if row.status != ListStatus.ACTIVE:
            raise Refused("Ce contrôle est arrêté.", code="ETAT_INCOMPATIBLE")
        if done_on > common.today(row.establishment_id):
            raise Refused("Un contrôle ne se fait pas dans l'avenir.", code="DATES_INVALIDES")
        last = row.reports.order_by("-done_on").first()
        if last and done_on < last.done_on:
            raise Refused("Un rapport plus récent existe déjà.", code="DATES_INVALIDES")
        next_due_on = next_due_on or plans.add_months(done_on, row.interval_months)
        if next_due_on <= done_on:
            raise Refused("La prochaine échéance suit le contrôle.", code="DATES_INVALIDES")
        organism = common.needed(
            common.text(body_name) or row.body_name,
            "Nommez l'organisme qui a fait le contrôle.",
            "ORGANISME_OBLIGATOIRE",
        )
        filed = InspectionReport.objects.create(
            inspection=row,
            order=_open_order(row),
            due_on=row.next_due_on,
            done_on=done_on,
            next_due_on=next_due_on,
            body_name=organism[:150],
            outcome=outcome,
            remarks=common.text(remarks),
            file=files.store(body, name=f"rapport.{extension}", content_type=content_type),
            added_by_id=current().user_id,
        )
        common.apply(row, {"next_due_on": next_due_on}, action="maintenance_inspection.report")
    return filed


def run(establishment_id=None) -> int:
    """Crée l'ordre de chaque contrôle qui approche ; un seul par échéance, jamais sauté."""
    rows = followed(Inspection.objects.all())
    if establishment_id is not None:
        rows = rows.filter(establishment_id=establishment_id)
    count = 0
    for pk, place in list(rows.values_list("pk", "establishment_id")):
        if common.active(place, "maintenance"):
            with transaction.atomic():
                count += _prepare(Inspection.objects.select_for_update().get(pk=pk))
    return count


def _prepare(row) -> int:
    today = common.today(row.establishment_id)
    ahead = parameters.get("maintenance.plan_lead_days", row.establishment_id)
    if row.next_due_on > today + datetime.timedelta(days=ahead) or _open_order(row):
        return 0
    # Un rapport déposé ouvre une nouvelle échéance : son rang fait la clé de l'ordre.
    key = str(row.reports.count() + 1)
    if row.orders.filter(due_key=key).exists():
        return 0
    order = orders.create(
        row.establishment_id,
        title=row.name,
        kind=WorkOrder.Kind.INSPECTION,
        location_id=row.location_id,
        equipment_id=row.equipment_id,
        description=row.note,
    )
    worker = {}
    if row.body_name:
        worker = {
            "assignee_kind": WorkOrder.Assignee.PROVIDER,
            "provider_ref": row.body_ref,
            "provider_name": row.body_name,
            "warranty_reason": LEGAL
            if row.equipment and equipment.under_warranty(row.equipment, today)
            else "",
        }
    orders.originate(
        order,
        {
            "inspection": row,
            "due_key": key,
            "due_on": row.next_due_on,
            "planned_on": max(row.next_due_on, today),
            **worker,
        },
    )
    return 1

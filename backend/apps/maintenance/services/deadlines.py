"""Échéances des contrats, des contrôles et des garanties : alertes et tableau (3.3)."""

import datetime

from apps.core.services import domain_events, notifications, parameters

from ..models import Contract, DeadlineWarning, Equipment, Inspection, ListStatus
from . import common, inspections

READS = "maintenance_contract.view"
Kind = DeadlineWarning.Kind
SETTINGS = (
    "maintenance.alert_first_days",
    "maintenance.alert_second_days",
    "maintenance.alert_last_days",
)
OVERDUE = -1
FIELDS = {Kind.CONTRACT: "ends_on", Kind.INSPECTION: "next_due_on", Kind.WARRANTY: "warranty_until"}


def steps(establishment_id) -> list[int]:
    """Jours d'avance, du plus proche au plus lointain."""
    return sorted({parameters.get(key, establishment_id) for key in SETTINGS})


def _rows(kind, establishment_id):
    if kind == Kind.CONTRACT:
        return Contract.objects.filter(
            establishment_id=establishment_id, status=ListStatus.ACTIVE, ends_on__isnull=False
        )
    if kind == Kind.INSPECTION:
        return inspections.followed(inspections.of_place(establishment_id))
    return Equipment.objects.filter(
        establishment_id=establishment_id, warranty_until__isnull=False
    ).exclude(status=Equipment.Status.OUT)


def upcoming(establishment_id, today) -> list[dict]:
    """Ce qui arrive à échéance dans la première alerte ; un contrat ou un contrôle passé reste."""
    end = today + datetime.timedelta(days=steps(establishment_id)[-1])
    found = []
    for kind, field in FIELDS.items():
        rows = _rows(kind, establishment_id).filter(**{f"{field}__lte": end})
        if kind == Kind.WARRANTY:
            rows = rows.filter(warranty_until__gte=today)
        for row in rows:
            day = getattr(row, field)
            found.append(
                {
                    "kind": kind,
                    "id": row.pk,
                    "name": row.name,
                    "due_on": day,
                    "days": (day - today).days,
                }
            )
    return sorted(found, key=lambda item: (item["due_on"], item["name"]))


def _once(kind, item, days) -> bool:
    return DeadlineWarning.objects.get_or_create(
        kind=kind, object_id=item["id"], due_on=item["due_on"], days=days
    )[1]


def _overdue(establishment_id, item) -> None:
    row = Inspection.objects.get(pk=item["id"])
    domain_events.publish(
        "maintenance.inspection_overdue",
        {
            "inspection_id": str(row.pk),
            "establishment_id": str(establishment_id),
            "name": row.name,
            "due_on": item["due_on"].isoformat(),
        },
        producer="maintenance",
    )


def warn(establishment_id) -> int:
    """Une alerte par palier franchi, une fois ; une nouvelle échéance repart de zéro."""
    today, count = common.today(establishment_id), 0
    levels = steps(establishment_id)
    for item in upcoming(establishment_id, today):
        kind, left = item["kind"], item["days"]
        if left < 0:
            if kind != Kind.INSPECTION or not _once(kind, item, OVERDUE):
                continue
            _overdue(establishment_id, item)
            message = "maintenance.inspection_overdue"
        else:
            level = next(days for days in levels if left <= days)
            if not _once(kind, item, level):
                continue
            message = f"maintenance.deadline_{kind.value}"
        notifications.notify_holders(
            READS,
            establishment_id,
            message,
            name=item["name"],
            day=item["due_on"].isoformat(),
        )
        count += 1
    return count


def warn_all() -> int:
    from django.db import transaction

    from apps.core.models import Establishment

    count = 0
    for establishment_id in list(Establishment.objects.values_list("pk", flat=True)):
        if common.active(establishment_id, "maintenance"):
            with transaction.atomic():
                count += warn(establishment_id)
    return count

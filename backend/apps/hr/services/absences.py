"""Types d'absence, jours fériés et périodes fermées (section 6.1 et 6.4)."""

import datetime

from django.db import transaction
from django.db.models import Q

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit

from ..models import AbsenceType, ClosedPeriod, Counter, Department, Holiday, ListStatus
from . import common, social

Proof, Pay = AbsenceType.Proof, AbsenceType.Pay
ANNUAL, SICKNESS, FAMILY = "conge_annuel", "maladie", "evenement_familial"

# Tableau 6.1. La paie d'une maladie, d'une maternité ou d'un événement dépend de la loi : le client
# la précise.
BUILTIN = {
    ANNUAL: {"name": "Congé annuel", "counter": Counter.ANNUAL, "pay": Pay.FULL},
    "recuperation": {
        "name": "Repos à récupérer",
        "counter": Counter.RECOVERY,
        "pay": Pay.FULL,
    },
    FAMILY: {
        "name": "Événement familial",
        "proof": Proof.PAPER,
        "discreet": True,
        "limited": False,
    },
    SICKNESS: {
        "name": "Maladie ou accident",
        "proof": Proof.MEDICAL,
        "discreet": True,
        "limited": False,
    },
    "maternite": {
        "name": "Maternité",
        "proof": Proof.MEDICAL,
        "discreet": True,
        "limited": False,
    },
    "formation": {"name": "Formation"},
    "sans_solde": {"name": "Sans solde", "proof": Proof.AGREEMENT, "pay": Pay.NONE},
    "non_justifiee": {
        "name": "Absence non justifiée",
        "proof": Proof.FINDING,
        "limited": False,
        "pay": Pay.NONE,
    },
}
# Événements familiaux relevés (6.2) : le client les crée d'un geste, après vérification.
PROPOSALS = {
    "CD": [
        ("Mariage du salarié", 2),
        ("Naissance", 2),
        ("Décès du conjoint ou d'un parent au premier degré", 4),
        ("Mariage d'un enfant", 1),
        ("Décès d'un parent au second degré", 2),
    ]
}
NAME_TAKEN = "Un type d'absence actif porte déjà ce nom."


def types():
    """Types de l'organisation ; ceux de l'ERP se créent à la première lecture."""
    known = set(AbsenceType.objects.exclude(code="").values_list("code", flat=True))
    for code, values in BUILTIN.items():
        if code not in known:
            AbsenceType.objects.get_or_create(code=code, defaults=values)
    return AbsenceType.objects.order_by("status", "name")


def proposals() -> list[dict]:
    taken = {name.lower() for name in AbsenceType.objects.values_list("name", flat=True)}
    return [
        {"name": name, "max_days": days, "source": social.LAWYER}
        for name, days in PROPOSALS.get(social.country(), [])
        if name.lower() not in taken
    ]


def create_type(*, name, max_days=None, pay=Pay.UNKNOWN, family=False) -> AbsenceType:
    """Type ajouté par le client : un événement familial, ou une absence ordinaire."""
    row = AbsenceType(
        name=common.needed(name, "Donnez un nom à ce type d'absence."),
        max_days=max_days,
        pay=pay,
        proof=Proof.PAPER if family else Proof.NONE,
        discreet=family,
        limited=not family,
    )
    with transaction.atomic():
        common.save(row, NAME_TAKEN)
        audit.record("absence_type.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def update_type(pk, *, expected_version, archived=False, **values) -> AbsenceType:
    """Un type de l'ERP garde son nom et ne s'archive pas ; sa paie et sa durée se précisent."""
    with transaction.atomic():
        row = common.locked(AbsenceType, pk, expected_version)
        if row.code and (archived or common.text(values.get("name", row.name)) != row.name):
            raise Refused(
                "Ce type vient de l'ERP : il garde son nom et reste actif.", code="TYPE_DE_BASE"
            )
        changes = {k: values[k] for k in ("max_days", "pay") if k in values}
        if "name" in values:
            changes["name"] = common.needed(values["name"], "Donnez un nom à ce type d'absence.")
        changes["status"] = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(row, changes, action="absence_type.update", message=NAME_TAKEN)
    return row


# Jours fériés.


def holidays(establishment_id, first, last) -> dict:
    """{jour : nom} pour un établissement."""
    rows = Holiday.objects.filter(day__range=(first, last)).filter(
        Q(establishment=None) | Q(establishment=establishment_id)
    )
    return dict(rows.order_by("establishment_id").values_list("day", "name"))


def add_holiday(*, day, name, establishment_id=None) -> Holiday:
    row = Holiday(
        day=day,
        name=common.needed(name, "Donnez le nom de ce jour férié."),
        establishment_id=establishment_id,
    )
    with transaction.atomic():
        common.save(row, "Ce jour est déjà enregistré.")
        audit.record("holiday.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def remove(model, pk, **scope) -> None:
    """Jour férié ou période fermée saisis par erreur. Les demandes déjà comptées ne bougent pas."""
    with transaction.atomic():
        row = model.objects.select_for_update().get(pk=pk, **scope)
        audit.record(f"{model.__name__.lower()}.delete", row, before=audit.snapshot(row))
        row.delete()
        common.changed()


# Périodes fermées.


def close(establishment_id, *, starts_on, ends_on, reason, department_id=None, max_absent=0):
    if ends_on and ends_on < starts_on:
        raise Refused("La fin précède le début.", code="PERIODE_INVALIDE")
    if (
        department_id
        and not Department.objects.filter(
            pk=department_id, establishment_id=establishment_id
        ).exists()
    ):
        raise Refused("Service inconnu.", code="ELEMENT_INCONNU")
    row = ClosedPeriod(
        establishment=Establishment.objects.get(pk=establishment_id),
        department_id=department_id,
        starts_on=starts_on,
        ends_on=ends_on,
        max_absent=max_absent,
        reason=common.needed(reason, "Dites pourquoi.", "MOTIF_REQUIS"),
    )
    with transaction.atomic():
        row.save()
        audit.record("closedperiod.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def closed(department, first, last):
    """Périodes qui touchent ce service pendant ces jours."""
    return (
        ClosedPeriod.objects.filter(establishment=department.establishment_id, starts_on__lte=last)
        .filter(Q(ends_on=None) | Q(ends_on__gte=first))
        .filter(Q(department=None) | Q(department=department))
        .order_by("starts_on")
    )


def days(first, last):
    return (first + datetime.timedelta(days=n) for n in range((last - first).days + 1))

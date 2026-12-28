"""Départ annoncé d'une personne : ce que les autres services doivent respecter."""

from apps.core.errors_identity import Refused

from ..models import Journey, JourneyKind

OPEN = (Journey.Status.ANNOUNCED, Journey.Status.RUNNING)


def of(employee_id) -> Journey | None:
    return Journey.objects.filter(
        employee=employee_id, kind=JourneyKind.DEPARTURE, status__in=OPEN
    ).first()


def refuse(employee_id) -> None:
    """La fin d'un contrat suit celle du départ : on change le départ, pas le contrat."""
    if of(employee_id):
        raise Refused(
            "Un départ est annoncé pour cette personne : modifiez-le ou annulez-le.",
            code="DEPART_EN_COURS",
        )


def check(employee_id, ends_on) -> None:
    """Aucune affectation ne dépasse le dernier jour annoncé."""
    row = of(employee_id)
    if row and (ends_on is None or ends_on > row.day):
        raise Refused(
            f"Cette personne part le {row.day:%d/%m/%Y} : l'affectation finit au plus tard ce "
            "jour-là.",
            code="DEPART_EN_COURS",
        )

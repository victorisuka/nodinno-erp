"""Qui voit quel salarié (spécifications RH, 10.2).

`employee.view` seule est la portée « équipe » : les services que la personne dirige. Avec
`employee.view_all`, tout l'établissement. Toute lecture ou écriture d'un dossier passe par ici.
"""

from django.db.models import Exists, OuterRef, Q, Subquery

from apps.core.services.rights import EVERYWHERE

from ..models import Assignment, Department, Employee, ListStatus
from . import common

VIEW, VIEW_ALL = "employee.view", "employee.view_all"


def _both(first, second):
    if first == EVERYWHERE:
        return second
    return first if second == EVERYWHERE else first & second


def wide(rights, code=VIEW):
    """Établissements où la personne exerce ce droit sur tous les salariés."""
    return _both(rights.scope(code), rights.scope(VIEW_ALL))


def led(rights, code=VIEW):
    """Services actifs que la personne dirige, là où elle a ce droit."""
    found = Department.objects.filter(
        status=ListStatus.ACTIVE,
        manager__membership_id=rights.membership_id,
        manager__status=ListStatus.ACTIVE,
    )
    if rights.membership_id is None:
        return found.none()
    scope = rights.scope(code)
    return found if scope == EVERYWHERE else found.filter(establishment_id__in=scope)


def live(rows, day):
    """Affectations en cours ou à venir."""
    return rows.filter(Q(ends_on__isnull=True) | Q(ends_on__gte=day))


def whole(rights, code=VIEW):
    """Dossiers vus en entier : la personne travaille ici, ou y a travaillé en dernier.

    Un dossier suit la personne : un ancien établissement ne le voit plus.
    """
    places = wide(rights, code)
    if places == EVERYWHERE:
        return Employee.objects.all()
    rows = Assignment.objects.filter(employee=OuterRef("pk"))
    now = live(rows, common.today())
    last = rows.order_by("-ends_on", "-starts_on").values("establishment_id")[:1]
    return Employee.objects.alias(last=Subquery(last)).filter(
        Q(Exists(now.filter(establishment_id__in=places))) | (~Q(Exists(now)) & Q(last__in=places))
    )


def employees(rights, code=VIEW):
    """Dossiers sur lesquels la personne exerce ce droit : en entier, ou dans son équipe."""
    if wide(rights, code) == EVERYWHERE:
        return Employee.objects.all()
    team = live(Assignment.objects.filter(department__in=led(rights, code)), common.today())
    return Employee.objects.filter(
        Q(pk__in=whole(rights, code).values("pk")) | Q(pk__in=team.values("employee_id"))
    )


def assignments(rights, code=VIEW):
    """Affectations montrées : toutes avec la vue complète, celles de ses services pour un chef."""
    if wide(rights, code) == EVERYWHERE:
        return Assignment.objects.all()
    return Assignment.objects.filter(
        Q(employee__in=whole(rights, code).values("pk")) | Q(department__in=led(rights, code))
    )


def departments(rights, code=VIEW):
    """Services proposés dans les filtres et les formulaires."""
    places = wide(rights, code)
    if places == EVERYWHERE:
        return Department.objects.all()
    return Department.objects.filter(
        Q(establishment_id__in=places) | Q(pk__in=led(rights, code).values("pk"))
    )

"""Listes de l'établissement : familles (types de problème) et équipes."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, notifications

from ..models import Family, ListStatus, Team, TeamMember
from . import common

FAMILIES = (
    "Climatisation",
    "Plomberie",
    "Électricité",
    "Cuisine",
    "Ascenseur",
    "Groupe électrogène",
    "Mobilier",
    # Une panne qui n'entre nulle part se signale quand même.
    "Autre",
)
EXECUTE = "work_order.execute"


def defaults(establishment_id) -> None:
    """Familles de départ (3.2), à l'activation du module ; rejouable."""
    if not Family.objects.filter(establishment_id=establishment_id).exists():
        for name in FAMILIES:
            Family.objects.create(establishment_id=establishment_id, name=name)


def discard(establishment_id) -> None:
    """Un brouillon supprimé n'a que les familles de `defaults` : aucune route ne l'ouvre."""
    Family.objects.filter(establishment_id=establishment_id).delete()


def save_family(establishment_id, *, name, family_id=None, expected_version=None, archived=False):
    name = common.needed(name, "Donnez un nom à la famille.", "NOM_OBLIGATOIRE")
    duplicate = "Une famille porte déjà ce nom."
    with transaction.atomic():
        if family_id is None:
            row = Family(establishment_id=establishment_id, name=name)
            common.save(row, duplicate)
            audit.record("maintenance_family.create", row, after={"name": name})
            common.changed()
            return row
        row = common.locked(Family, family_id, expected_version)
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(
            row,
            {"name": name, "status": status},
            action="maintenance_family.edit",
            duplicate=duplicate,
        )
    return row


def technicians(establishment_id) -> list[Membership]:
    """Personnes à qui l'on peut confier un ordre ici."""
    rows = notifications.holders(EXECUTE, establishment_id)
    return sorted(rows, key=lambda m: (m.user.first_name, m.user.last_name))


def technician_ids(establishment_id) -> set:
    return {member.user_id for member in notifications.holders(EXECUTE, establishment_id)}


def save_team(
    establishment_id, *, name, user_ids, team_id=None, expected_version=None, archived=False
) -> Team:
    name = common.needed(name, "Donnez un nom à l'équipe.", "NOM_OBLIGATOIRE")
    duplicate = "Une équipe porte déjà ce nom."
    wanted = set(user_ids)
    with transaction.atomic():
        row = None
        if team_id is not None:
            row = common.locked(Team, team_id, expected_version)
        present = set(row.members.values_list("user_id", flat=True)) if row else set()
        if wanted - present - technician_ids(establishment_id):
            raise Refused(
                "Une personne choisie ne peut pas exécuter d'ordre dans cet établissement.",
                code="EXECUTANT_INCONNU",
            )
        if row is None:
            row = Team(establishment_id=establishment_id, name=name)
            common.save(row, duplicate)
            audit.record("maintenance_team.create", row, after={"name": name})
            common.changed()
        else:
            status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
            common.apply(
                row,
                {"name": name, "status": status},
                action="maintenance_team.edit",
                duplicate=duplicate,
            )
        if wanted != present:
            row.members.exclude(user_id__in=wanted).delete()
            for user_id in wanted - present:
                TeamMember.objects.create(team=row, user_id=user_id)
            audit.record(
                "maintenance_team.members",
                row,
                before={"users": sorted(map(str, present))},
                after={"users": sorted(map(str, wanted))},
            )
    return row

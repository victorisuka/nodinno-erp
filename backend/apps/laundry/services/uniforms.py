"""Uniformes remis au personnel contre signature (6.4). Ils restent comptés en service."""

from uuid import UUID

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, files, images, rights

from ..models import Discard, LinenType, Movement, Place, State, UniformIssue
from . import common, discards, movements

RETURN_STATES = (State.DIRTY, State.CLEAN, State.REPAIR)


# Lecture.


def outstanding(rows=None):
    """Remises qui ne sont pas entièrement rendues. Prêt pour un module du personnel."""
    rows = UniformIssue.objects.all() if rows is None else rows
    return rows.filter(quantity__gt=F("returned") + F("lost"))


def held_by(establishment_ids, *, membership_id, name) -> list[dict]:
    """Uniformes qu'une personne garde, pour le module du personnel. Une remise faite sans compte
    ne se reconnaît qu'au nom : `by_name` le dit, à vérifier par la personne qui lit."""
    known = Q(member=None, person_name__iexact=name)
    if membership_id:
        known |= Q(member=membership_id)
    rows = outstanding(UniformIssue.objects.filter(known, establishment__in=establishment_ids))
    return [
        {
            "label": str(row.linen_type),
            "establishment": row.establishment.name,
            "quantity": row.held,
            "issued_on": row.issued_at.astimezone(common.zone(row.establishment)).date(),
            "by_name": row.member_id is None,
        }
        for row in rows.select_related("linen_type", "establishment").order_by("issued_at")
    ]


def staff(establishment_id) -> list[Membership]:
    """Personnes qui ont un rôle dans cet établissement."""
    rows = Membership.objects.filter(status=Membership.Status.ACTIVE).select_related("user")
    found = [
        row
        for row in rows
        if any(grant.covers(establishment_id) for grant in rights.for_membership(row.pk).grants)
    ]
    return sorted(found, key=lambda m: (m.user.last_name.lower(), m.user.first_name.lower()))


def name_of(member) -> str:
    return f"{member.user.first_name} {member.user.last_name}".strip()


# Gestes.


def _place(establishment_id, pk, states, message) -> Place:
    place = movements.lock_place(establishment_id, pk)
    if place.state not in states:
        raise Refused(message, code="LIEU_INADAPTE")
    return place


def _person(establishment_id, member_id, name) -> tuple[Membership | None, str]:
    if member_id is None:
        return None, common.needed(name, "Qui reçoit cet uniforme ?", "NOM_OBLIGATOIRE")
    member = next((m for m in staff(establishment_id) if m.pk == member_id), None)
    if member is None:
        raise Refused("Cette personne ne travaille pas ici.", code="ELEMENT_INCONNU")
    return member, name_of(member)


def issue(
    establishment_id,
    *,
    gesture_id,
    linen_type_id,
    from_place_id,
    place_id,
    quantity,
    member_id=None,
    person_name="",
    note="",
    signature=None,
    on_paper=False,
) -> UniformIssue:
    """`signature` : image tracée à l'écran ; `on_paper` : le bon signé est gardé sur papier."""
    if signature is None and not on_paper:
        raise Refused(
            "Faites signer la personne, ou indiquez que le bon est signé sur papier.",
            code="SIGNATURE_OBLIGATOIRE",
        )
    if signature is not None:
        signature = images.clean(signature, size=(1200, 600), kind="JPEG", code="SIGNATURE")
    with transaction.atomic():
        types = movements.lock_types(establishment_id, [linen_type_id])
        done = UniformIssue.objects.filter(gesture_id=gesture_id).first()
        if done:
            return done
        linen_type = common.known(LinenType, establishment_id, linen_type_id, "Uniforme")
        if not linen_type.uniform:
            raise Refused(f"« {linen_type} » n'est pas un uniforme.", code="PAS_UN_UNIFORME")
        member, name = _person(establishment_id, member_id, person_name)
        source = _place(
            establishment_id, from_place_id, (State.CLEAN,), "Un uniforme propre se remet."
        )
        target = _place(
            establishment_id,
            place_id,
            (State.IN_SERVICE,),
            "Un uniforme remis se compte dans un lieu de linge en service.",
        )
        row = UniformIssue(
            establishment_id=establishment_id,
            linen_type=linen_type,
            place=target,
            member=member,
            person_name=name,
            quantity=quantity,
            note=common.text(note),
            gesture_id=gesture_id,
            issued_by_id=current().user_id,
        )
        if signature is not None:
            row.signature = files.store(signature, name="signature.jpg", content_type="image/jpeg")
        _move(row, types[linen_type_id], quantity, source, target)
        row.save()
        audit.record(
            "uniform.issue",
            row,
            after={"person": name, "linen": str(linen_type), "quantity": quantity},
        )
        common.changed()
    return row


def _move(row, linen_type, quantity, source, target, gesture_id=None) -> None:
    movements.write(
        linen_type,
        kind=Movement.Kind.MOVE,
        quantity=quantity,
        from_place=source,
        to_place=target,
        owned=source.pk == row.place_id,
        note=f"Uniforme de {row.person_name}"[:200],
        gesture_id=gesture_id,
        source_type=movements.UNIFORM,
        source_id=row.pk,
    )


def _held(issue_id, quantity) -> tuple[UniformIssue, LinenType]:
    """La remise et son type, verrouillés, s'il reste assez de pièces chez la personne."""
    found = UniformIssue.objects.get(pk=issue_id)
    types = movements.lock_types(found.establishment_id, [found.linen_type_id])
    row = UniformIssue.objects.select_for_update().get(pk=issue_id)
    if quantity > row.held:
        raise Refused(
            f"{row.person_name} n'a plus que {row.held} pièce(s).", code="QUANTITE_INVALIDE"
        )
    return row, types[found.linen_type_id]


def _already(gesture_id) -> bool:
    return (
        Movement.objects.filter(gesture_id=gesture_id).exists()
        or Discard.objects.filter(gesture_id=gesture_id).exists()
    )


def _saved(row, action, **after) -> UniformIssue:
    row.version += 1
    row.save()
    audit.record(action, row, after={"person": row.person_name, **after})
    common.changed()
    return row


def give_back(issue_id, *, gesture_id: UUID, quantity, to_place_id) -> UniformIssue:
    """La personne rend tout ou partie."""
    with transaction.atomic():
        found = UniformIssue.objects.get(pk=issue_id)
        movements.lock_types(found.establishment_id, [found.linen_type_id])
        if _already(gesture_id):
            return UniformIssue.objects.get(pk=issue_id)
        row, linen_type = _held(issue_id, quantity)
        target = _place(
            row.establishment_id,
            to_place_id,
            RETURN_STATES,
            "Un uniforme rendu va au sale, au propre ou en réparation.",
        )
        _move(row, linen_type, quantity, row.place, target, gesture_id)
        row.returned, row.returned_at = row.returned + quantity, timezone.now()
        return _saved(row, "uniform.return", quantity=quantity, place=target.name)


def swap(issue_id, *, gesture_id: UUID, quantity, dirty_place_id, clean_place_id) -> UniformIssue:
    """Un uniforme porté contre un propre : la personne en garde le même nombre."""
    with transaction.atomic():
        found = UniformIssue.objects.get(pk=issue_id)
        movements.lock_types(found.establishment_id, [found.linen_type_id])
        if _already(gesture_id):
            return UniformIssue.objects.get(pk=issue_id)
        row, linen_type = _held(issue_id, quantity)
        here = row.establishment_id
        dirty = _place(here, dirty_place_id, (State.DIRTY,), "L'uniforme porté va au sale.")
        clean = _place(here, clean_place_id, (State.CLEAN,), "Un uniforme propre se remet.")
        _move(row, linen_type, quantity, row.place, dirty, gesture_id)
        _move(row, linen_type, quantity, clean, row.place)
        return _saved(row, "uniform.swap", quantity=quantity)


def lose(issue_id, *, gesture_id: UUID, quantity, cause, reason) -> UniformIssue:
    """Perdu, volé ou trop usé : la sortie suit la règle des rebuts (RG-LIN-04)."""
    with transaction.atomic():
        found = UniformIssue.objects.get(pk=issue_id)
        movements.lock_types(found.establishment_id, [found.linen_type_id])
        if _already(gesture_id):
            return UniformIssue.objects.get(pk=issue_id)
        row, _ = _held(issue_id, quantity)
        discards.request(
            row.establishment_id,
            gesture_id=gesture_id,
            linen_type_id=row.linen_type_id,
            place_id=row.place_id,
            quantity=quantity,
            cause=cause,
            reason=reason,
            uniform_issue=row,
        )
        row.lost += quantity
        return _saved(row, "uniform.lost", quantity=quantity, cause=cause)

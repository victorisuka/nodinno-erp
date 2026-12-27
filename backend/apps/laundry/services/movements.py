"""Mouvements du linge : la somme des lieux égale toujours le total en circulation (6.2).

Chaque geste verrouille ses types de linge, dans l'ordre : deux gestes simultanés se suivent.
"""

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Balance, LinenType, Movement, Place
from . import common

Kind = Movement.Kind


def lock_types(establishment_id, type_ids) -> dict:
    rows = LinenType.objects.select_for_update().filter(
        establishment_id=establishment_id, pk__in=type_ids
    )
    return {row.pk: row for row in rows.order_by("pk")}


def _lock_place(establishment_id, pk) -> Place:
    """Le lieu ne change ni d'état ni de statut pendant le geste."""
    place = common.known(Place, establishment_id, pk, "Lieu")
    return Place.objects.select_for_update(of=("self",)).get(pk=place.pk)


def quantity_in(linen_type, place) -> int:
    row = Balance.objects.filter(linen_type=linen_type, place=place).first()
    return row.quantity if row else 0


def write(linen_type, *, kind, quantity, from_place=None, to_place=None, **values) -> Movement:
    """Écrit un mouvement et ses deux quantités. Le type est déjà verrouillé."""
    for place, sign in ((from_place, -1), (to_place, 1)):
        if place is None:
            continue
        row, _ = Balance.objects.get_or_create(linen_type=linen_type, place=place)
        if row.quantity + sign * quantity < 0:
            raise Refused(
                f"{linen_type} : il n'y a que {row.quantity} pièce(s) dans « {place} ».",
                code="LINGE_INSUFFISANT",
            )
        row.quantity += sign * quantity
        row.save(update_fields=["quantity", "updated_at"])
    return Movement.objects.create(
        establishment_id=linen_type.establishment_id,
        kind=kind,
        linen_type=linen_type,
        quantity=quantity,
        from_place=from_place,
        from_state=from_place.state if from_place else "",
        to_place=to_place,
        to_state=to_place.state if to_place else "",
        on_date=common.today(linen_type.establishment_id),
        created_by_id=current().user_id,
        **values,
    )


def _wanted(lines) -> dict:
    wanted = {row["linen_type_id"]: row["quantity"] for row in lines}
    if not wanted:
        raise Refused("Indiquez au moins un type de linge.", code="LIGNES_OBLIGATOIRES")
    if len(wanted) != len(lines):
        raise Refused("Un type de linge est présent deux fois.", code="ELEMENT_EN_DOUBLE")
    return wanted


def move(establishment_id, *, gesture_id, from_place_id=None, to_place_id, lines, note=""):
    """Déplace du linge, ou le met en circulation quand il ne vient de nulle part.

    `lines` : [{linen_type_id, quantity}]. Un geste renvoyé rend ce qu'il avait déjà écrit.
    """
    wanted = _wanted(lines)
    with transaction.atomic():
        types = lock_types(establishment_id, wanted)
        done = list(Movement.objects.filter(gesture_id=gesture_id))
        if done:
            return done
        if from_place_id == to_place_id:
            raise Refused("Choisissez deux lieux différents.", code="MEME_LIEU")
        places = {
            pk: _lock_place(establishment_id, pk)
            for pk in sorted({from_place_id, to_place_id} - {None}, key=str)
        }
        kind = Kind.MOVE if from_place_id else Kind.ENTRY
        rows = []
        for pk, quantity in wanted.items():
            common.known(LinenType, establishment_id, pk, "Type de linge")
            rows.append(
                write(
                    types[pk],
                    kind=kind,
                    quantity=quantity,
                    from_place=places.get(from_place_id),
                    to_place=places[to_place_id],
                    note=common.text(note),
                    gesture_id=gesture_id,
                )
            )
        if kind == Kind.ENTRY:
            audit.record(
                "linen.entry",
                rows[0],
                after={
                    "place": places[to_place_id].name,
                    "lines": [f"{row.quantity} × {row.linen_type}" for row in rows],
                },
            )
        common.changed()
    return rows


def reverse(movement_id, *, note, may_discard=False) -> Movement:
    """RG-LIN-02 : un mouvement se corrige par son inverse, une seule fois."""
    note = common.needed(note, "Indiquez pourquoi ce mouvement s'annule.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        found = Movement.objects.get(pk=movement_id)
        linen_type = lock_types(found.establishment_id, [found.linen_type_id])[found.linen_type_id]
        if found.kind in (Kind.REVERSAL, Kind.COUNT):
            raise Refused(
                "Une annulation ou un écart d'inventaire se corrige par un nouvel inventaire.",
                code="MOUVEMENT_FIGE",
            )
        if Movement.objects.filter(reverses=found).exists():
            raise Refused("Ce mouvement est déjà annulé.", code="MOUVEMENT_ANNULE")
        if found.kind != Kind.MOVE and not may_discard:
            raise Refused(
                "Annuler une entrée ou une sortie change le total : demandez à un responsable.",
                code="ACCORD_NECESSAIRE",
            )
        places = {
            pk: _lock_place(found.establishment_id, pk)
            for pk in sorted({found.from_place_id, found.to_place_id} - {None}, key=str)
        }
        row = write(
            linen_type,
            kind=Kind.REVERSAL,
            quantity=found.quantity,
            from_place=places.get(found.to_place_id),
            to_place=places.get(found.from_place_id),
            note=note,
            unit_cost=found.unit_cost,
            reverses=found,
        )
        audit.record(
            "linen.reverse",
            row,
            before={"kind": found.kind, "quantity": found.quantity, "linen": str(linen_type)},
            after={"reason": note},
        )
        common.changed()
    return row

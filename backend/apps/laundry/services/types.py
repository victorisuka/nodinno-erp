"""Types de linge et leurs dotations (EF-LAU-01, 6.1)."""

from django.db import transaction
from django.db.models import F

from apps.core.errors_identity import Refused
from apps.core.services import audit, parameters

from ..models import Allotment, Balance, LinenType, ListStatus
from . import common, stock

Target = Allotment.Target
DUPLICATE = "Un type de linge actif porte déjà ce nom, cette taille et cette couleur."


def _clean(establishment_id, values, row=None) -> dict:
    name = common.needed(values["name"], "Donnez un nom au linge.", "NOM_OBLIGATOIRE")
    return {
        "name": name,
        "size": common.text(values.get("size")),
        "colour": common.text(values.get("colour")),
        "life_washes": values.get("life_washes"),
        "replacement_cost": values.get("replacement_cost"),
        "uniform": _uniform(values.get("uniform", False), row),
        **_article(establishment_id, values.get("stock_item_id"), row),
    }


def _article(establishment_id, item_id, row) -> dict:
    """Article du Stock d'où sort le linge neuf ; déjà relié, il reste si le module s'arrête."""
    if item_id is None:
        return {"stock_item_ref": None, "stock_item_name": ""}
    if row is not None and row.stock_item_ref == item_id:
        return {"stock_item_ref": item_id, "stock_item_name": row.stock_item_name}
    if not stock.active(establishment_id):
        raise Refused("Le module Stock n'est pas actif ici.", code="STOCK_INACTIF")
    item = stock.linkable(establishment_id, item_id)
    return {"stock_item_ref": item.pk, "stock_item_name": item.name}


def _uniform(wanted, row) -> bool:
    if row is not None and row.uniform and not wanted:
        if row.issues.filter(quantity__gt=F("returned") + F("lost")).exists():
            raise Refused(
                f"« {row} » est encore remis à des personnes : il reste un uniforme.",
                code="UNIFORME_REMIS",
            )
    return wanted


def _write_allotments(linen_type, rows) -> None:
    """`rows` : [{target, target_ref, target_name, units, quantity, sets}]."""
    rooms = common.pms(linen_type.establishment_id)
    names = (
        {r["id"]: r["name"] for r in rooms.counted(linen_type.establishment_id)} if rooms else {}
    )
    kept = {row.target_ref: row.target_name for row in linen_type.allotments.all()}
    linen_type.allotments.all().delete()
    for position, row in enumerate(rows, start=1):
        target, ref, units = row["target"], None, row.get("units")
        name = common.text(row.get("target_name"))
        if target == Target.ROOM_TYPE:
            ref, units = row.get("target_ref"), None
            # Hébergement désactivé depuis : la dotation garde le type qu'elle avait.
            name = names.get(ref) or kept.get(ref)
            if ref is None or name is None:
                raise Refused("Type de chambre inconnu.", code="ELEMENT_INCONNU")
        elif target == Target.ROOM and rooms:
            units = None
        elif units is None:
            raise Refused(
                "Indiquez le nombre de chambres, de tables ou de personnes.",
                code="NOMBRE_OBLIGATOIRE",
            )
        if target == Target.OTHER and not name:
            raise Refused("Précisez à quoi sert cette dotation.", code="NOM_OBLIGATOIRE")
        Allotment.objects.create(
            linen_type=linen_type,
            position=position,
            target=target,
            target_ref=ref,
            target_name=name,
            units=units,
            quantity=row["quantity"],
            sets=row.get("sets"),
        )


def _trace(linen_type) -> list[str]:
    return [
        f"{row.quantity} par {row.target_name or row.target} × {row.sets or 'jeux'}"
        for row in linen_type.allotments.order_by("position")
    ]


def create(establishment_id, *, allotments, **values) -> LinenType:
    with transaction.atomic():
        row = LinenType(establishment_id=establishment_id, **_clean(establishment_id, values))
        common.save(row, DUPLICATE)
        _write_allotments(row, allotments)
        audit.record("linen_type.create", row, after={"name": str(row), "allotments": _trace(row)})
        common.changed()
    return row


def update(type_id, *, expected_version, allotments, **values) -> LinenType:
    with transaction.atomic():
        row = common.locked(LinenType, type_id, expected_version)
        before = _trace(row)
        _write_allotments(row, allotments)
        after = _trace(row)
        if before != after:
            audit.record(
                "linen_type.allotments",
                row,
                before={"allotments": before},
                after={"allotments": after},
            )
        clean = _clean(row.establishment_id, values, row)
        common.apply(row, clean, action="linen_type.edit", duplicate=DUPLICATE)
    return row


def set_archived(type_id, *, expected_version, archived) -> LinenType:
    with transaction.atomic():
        row = common.locked(LinenType, type_id, expected_version)
        if archived and Balance.objects.filter(linen_type=row, quantity__gt=0).exists():
            raise Refused(
                f"Il reste des pièces de « {row} » en circulation : sortez-les d'abord.",
                code="LINGE_EN_CIRCULATION",
            )
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(
            row,
            {"status": status},
            action="linen_type.archive" if archived else "linen_type.reactivate",
            duplicate=DUPLICATE,
        )
    return row


# Besoin.


class Needs:
    """Besoin de chaque type : unités × pièces × jeux. Les chambres se comptent une seule fois."""

    def __init__(self, establishment_id):
        self.sets = parameters.get(common.SETS, establishment_id)
        rooms = common.pms(establishment_id)
        self.rooms = None
        if rooms:
            self.rooms = {r["id"]: r["rooms"] for r in rooms.counted(establishment_id)}

    def units(self, row) -> int | None:
        """Vide : compté dans l'hébergement, qui n'est plus actif."""
        if row.units is not None and not (row.target == Target.ROOM and self.rooms is not None):
            return row.units
        if self.rooms is None:
            return None
        if row.target == Target.ROOM_TYPE:
            return self.rooms.get(row.target_ref, 0)
        return sum(self.rooms.values())

    def of(self, rows) -> int | None:
        """Vide sans dotation, ou si une dotation ne se compte plus."""
        parts = []
        for row in rows:
            units = self.units(row)
            if units is None:
                return None
            parts.append(units * row.quantity * (row.sets or self.sets))
        return sum(parts) if parts else None

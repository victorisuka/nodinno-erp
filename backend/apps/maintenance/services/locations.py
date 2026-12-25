"""Lieux en arbre (3.1). Les chambres, leurs étages et leurs bâtiments viennent du PMS actif et ne
se modifient pas ici ; les autres lieux se créent dans la maintenance."""

from uuid import UUID

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import (
    Equipment,
    EquipmentMove,
    Inspection,
    ListStatus,
    Location,
    Plan,
    PlanTarget,
    Request,
    WorkOrder,
)
from . import common

Kind = Location.Kind
PMS = "pms"
DUPLICATE = "Un lieu actif porte déjà ce nom à cet endroit."


def of_place(establishment_id):
    return Location.objects.filter(establishment_id=establishment_id)


def tree(rows) -> list[tuple[Location, int, str]]:
    """Lieux dans l'ordre de l'arbre : (lieu, profondeur, chemin lisible)."""
    children, known = {}, {row.pk for row in rows}
    for row in sorted(rows, key=lambda r: (r.kind == Kind.ROOM, _natural(r.name))):
        parent = row.parent_id if row.parent_id in known else None
        children.setdefault(parent, []).append(row)
    found = []

    def visit(parent, depth, trail):
        for row in children.get(parent, []):
            path = f"{trail} › {row.name}" if trail else row.name
            found.append((row, depth, path))
            visit(row.pk, depth + 1, path)

    visit(None, 0, "")
    return found


def _natural(name):
    """« Étage 2 » avant « Étage 10 »."""
    digits = "".join(c for c in name if c.isdigit())
    return ("".join(c for c in name.lower() if not c.isdigit()), int(digits or 0), name)


def paths(establishment_id) -> dict:
    return {row.pk: path for row, _, path in tree(list(of_place(establishment_id)))}


def below(location) -> set:
    """Le lieu et tout ce qu'il contient."""
    found, queue = {location.pk}, [location.pk]
    while queue:
        children = Location.objects.filter(parent_id__in=queue).values_list("pk", flat=True)
        queue = [pk for pk in children if pk not in found]
        found.update(queue)
    return found


def _parent(establishment_id, parent_id, row=None):
    if parent_id is None:
        return None
    parent = common.in_place(Location, establishment_id, parent_id, "Lieu")
    if parent.kind == Kind.ROOM:
        raise Refused("Une chambre ne contient pas d'autre lieu.", code="PARENT_INVALIDE")
    if row is not None and parent.pk in below(row):
        raise Refused("Un lieu ne se range pas dans lui-même.", code="PARENT_INVALIDE")
    return parent


def _kind(establishment_id, kind) -> None:
    if kind == Kind.ROOM and common.active(establishment_id, PMS):
        raise Refused("Les chambres se créent dans l'hébergement.", code="CHAMBRE_DU_PMS")


def _own(row) -> None:
    if row.source_module:
        raise Refused(
            f"« {row.name} » vient de l'hébergement : modifiez-le là-bas.", code="CHAMBRE_DU_PMS"
        )


def create(establishment_id, *, name, kind, parent_id=None) -> Location:
    name = common.needed(name, "Donnez un nom au lieu.", "NOM_OBLIGATOIRE")
    with transaction.atomic():
        _kind(establishment_id, kind)
        row = Location(
            establishment_id=establishment_id,
            name=name,
            kind=kind,
            parent=_parent(establishment_id, parent_id),
        )
        common.save(row, DUPLICATE)
        audit.record("maintenance_location.create", row, after={"name": name, "kind": kind})
        common.changed()
    return row


def update(location_id, *, expected_version, name, kind, parent_id=None) -> Location:
    name = common.needed(name, "Donnez un nom au lieu.", "NOM_OBLIGATOIRE")
    with transaction.atomic():
        row = common.locked(Location, location_id, expected_version)
        _own(row)
        if kind != row.kind:
            _kind(row.establishment_id, kind)
            if kind == Kind.ROOM and row.children.exists():
                raise Refused("Une chambre ne contient pas d'autre lieu.", code="PARENT_INVALIDE")
        parent = row.parent
        if parent_id != row.parent_id:
            parent = _parent(row.establishment_id, parent_id, row)
        common.apply(
            row,
            {"name": name, "kind": kind, "parent": parent},
            action="maintenance_location.edit",
            duplicate=DUPLICATE,
        )
    return row


def _used(row) -> bool:
    return (
        Equipment.objects.filter(location=row).exists()
        or WorkOrder.objects.filter(location=row).exists()
        or Request.objects.filter(location=row).exists()
        or EquipmentMove.objects.filter(from_location=row).exists()
        or EquipmentMove.objects.filter(to_location=row).exists()
        or Plan.objects.filter(location=row).exists()
        or PlanTarget.objects.filter(location=row).exists()
        or Inspection.objects.filter(location=row).exists()
    )


def remove(location_id) -> None:
    """Seulement un lieu qui n'a jamais servi ; sinon il s'archive (RG-EQU-05)."""
    with transaction.atomic():
        row = common.locked(Location, location_id)
        _own(row)
        if row.children.exists() or _used(row):
            raise Refused(f"« {row.name} » a déjà servi : archivez-le.", code="ELEMENT_UTILISE")
        audit.record("maintenance_location.delete", row, before={"name": row.name})
        row.delete()
        common.changed()


def archive(location_id, *, expected_version, move_to=None) -> Location:
    """Archive un lieu ; ce qu'il contient part d'abord ailleurs (RG-EQU-05)."""
    from . import equipment

    with transaction.atomic():
        row = common.locked(Location, location_id, expected_version)
        if row.status == ListStatus.ARCHIVED:
            return row
        if row.kind == Kind.ROOM:
            _own(row)
        children = list(row.children.filter(status=ListStatus.ACTIVE))
        rooms = [c for c in children if c.source_module]
        if rooms:
            raise Refused(
                f"« {row.name} » contient des chambres de l'hébergement.", code="CHAMBRE_DU_PMS"
            )
        open_work = WorkOrder.objects.filter(location=row).exclude(status__in=WorkOrder.ENDED)
        if (
            open_work.exists()
            or Request.objects.filter(location=row, status__in=Request.OPEN).exists()
        ):
            raise Refused(
                f"Une demande ou un ordre est encore ouvert dans « {row.name} ».",
                code="ELEMENT_UTILISE",
            )
        inside = list(row.equipment.exclude(status=Equipment.Status.OUT))
        if children or inside:
            if move_to is None:
                raise Refused(
                    f"« {row.name} » contient {len(children)} lieu(x) et {len(inside)}"
                    " équipement(s) : dites où les déplacer.",
                    code="CONTENU_A_DEPLACER",
                )
            target = _parent(row.establishment_id, move_to, row) if children else None
            for child in children:
                common.apply(
                    child,
                    {"parent": target},
                    action="maintenance_location.edit",
                    duplicate=f"« {child.name} » existe déjà à cet endroit.",
                )
            for item in inside:
                item.refresh_from_db()  # Un contenant a pu l'emmener avec lui.
                if item.location_id == row.pk:
                    equipment.move(item.pk, location_id=move_to)
        common.apply(row, {"status": ListStatus.ARCHIVED}, action="maintenance_location.archive")
    return row


def reactivate(location_id, *, expected_version) -> Location:
    with transaction.atomic():
        row = common.locked(Location, location_id, expected_version)
        if row.kind == Kind.ROOM:
            _own(row)
        if row.parent is not None and row.parent.status != ListStatus.ACTIVE:
            raise Refused("Réactivez d'abord le lieu qui le contient.", code="PARENT_INVALIDE")
        common.apply(
            row,
            {"status": ListStatus.ACTIVE},
            action="maintenance_location.reactivate",
            duplicate=DUPLICATE,
        )
    return row


# Chambres de l'hébergement.


def _node(establishment_id, *, kind, name, parent, ref, status=ListStatus.ACTIVE) -> Location:
    """Lieu tenu par le PMS : retrouvé par sa référence, sinon adopté par son nom, sinon créé."""
    row = of_place(establishment_id).filter(source_module=PMS, source_ref=ref).first()
    if row is None:
        row = of_place(establishment_id).filter(
            source_module="", kind=kind, name=name, parent=parent, status=ListStatus.ACTIVE
        ).first() or Location(establishment_id=establishment_id)
    wanted = {
        "kind": kind,
        "name": name,
        "parent": parent,
        "source_module": PMS,
        "source_ref": ref,
        "status": status,
    }
    if row._state.adding or any(getattr(row, key) != value for key, value in wanted.items()):
        # Un lieu créé ici sous ce nom laisse sa place : la chambre garde son numéro.
        for twin in (
            of_place(establishment_id)
            .filter(kind=kind, name=name, parent=parent, status=ListStatus.ACTIVE)
            .exclude(pk=row.pk)
        ):
            if status == ListStatus.ACTIVE and not twin.source_module:
                twin.name = f"{twin.name[:70]} (local)"
                twin.save()
        for key, value in wanted.items():
            setattr(row, key, value)
        row.version += 0 if row._state.adding else 1
        row.save()
    return row


def follow_rooms(establishment_id, room_id=None) -> None:
    """Range les chambres du PMS dans l'arbre ; rejouable, sans rien écrire si rien n'a changé."""
    if not common.active(establishment_id, PMS):
        return
    from apps.pms.services import rooms

    found = rooms.directory(establishment_id, room_id)
    with transaction.atomic():
        # Deux numéros échangés se croiseraient sur le nom : on libère d'abord ceux qui bougent.
        here = {
            row.source_ref: row
            for row in of_place(establishment_id).filter(source_module=PMS, kind=Kind.ROOM)
        }
        numbers = {room["id"]: room["number"] for room in rooms.directory(establishment_id)}
        for ref, row in here.items():
            if ref in numbers and row.name != numbers[ref] and row.status == ListStatus.ACTIVE:
                Location.objects.filter(pk=row.pk).update(name=f"~{row.pk}")
                found += [r for r in rooms.directory(establishment_id, ref) if r not in found]
        for room in found:
            parent = None
            if room["building"]:
                ref = f"b:{room['building']}"
                parent = _node(
                    establishment_id,
                    kind=Kind.BUILDING,
                    name=room["building"],
                    parent=None,
                    ref=ref,
                )
            if room["floor"]:
                parent = _node(
                    establishment_id,
                    kind=Kind.FLOOR,
                    name=room["floor"],
                    parent=parent,
                    ref=f"b:{room['building']}|f:{room['floor']}",
                )
            _node(
                establishment_id,
                kind=Kind.ROOM,
                name=room["number"],
                parent=parent,
                ref=room["id"],
                status=ListStatus.ACTIVE if room["active"] else ListStatus.ARCHIVED,
            )
        if found:
            common.changed()


def on_room(event) -> None:
    """Une chambre du PMS a changé ; sans maintenance ici, elle suivra à l'activation."""
    establishment_id = UUID(event.payload["establishment_id"])
    if common.active(establishment_id, "maintenance"):
        follow_rooms(establishment_id, event.payload["room_id"])

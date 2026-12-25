"""Équipements : fiche, déplacements, relevés, garantie (EF-MNT-01, section 3.4)."""

from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, sequences, uploads

from ..models import (
    Equipment,
    EquipmentMove,
    Family,
    Location,
    MeterReading,
    Photo,
    Priority,
    Request,
    WorkOrder,
)
from . import common, locations

Status = Equipment.Status
SEQUENCE = "equipment"
DUPLICATE = "Un équipement porte déjà ce code."
# Priorité proposée d'après la criticité (3.2) ; le demandeur ou le responsable peut la changer.
PROPOSED = {
    Equipment.Criticality.VITAL: Priority.HIGH,
    Equipment.Criticality.IMPORTANT: Priority.NORMAL,
    Equipment.Criticality.ORDINARY: Priority.NORMAL,
}
TEXTS = (
    "brand",
    "model",
    "serial_number",
    "warranty_scope",
    "warranty_contact",
    "note",
)
DATES = ("purchased_on", "in_service_on", "warranty_from", "warranty_until")


def of_place(establishment_id):
    return Equipment.objects.filter(establishment_id=establishment_id)


def search(establishment_id, query="", *, family=None, location=None, status=None, warranty=None):
    rows = of_place(establishment_id)
    if query := common.text(query):
        rows = rows.filter(
            Q(code__icontains=query)
            | Q(name__icontains=query)
            | Q(serial_number__icontains=query)
            | Q(brand__icontains=query)
        )
    if family:
        rows = rows.filter(family_id=family)
    if location:
        place = locations.of_place(establishment_id).get(pk=location)
        rows = rows.filter(location_id__in=locations.below(place))
    if status:
        rows = rows.filter(status=status)
    if warranty:
        rows = rows.filter(warranty_until__gte=common.today(establishment_id))
    return rows.order_by("name", "code")


def under_warranty(row, day=None) -> bool:
    day = day or common.today(row.establishment_id)
    return row.warranty_until is not None and row.warranty_until >= day


def usable(establishment_id, equipment_id) -> Equipment:
    """Équipement qui peut recevoir une demande ou un ordre (RG-EQU-02)."""
    row = of_place(establishment_id).filter(pk=equipment_id).first()
    if row is None:
        raise Refused("Équipement inconnu.", code="ELEMENT_INCONNU")
    if row.status == Status.OUT:
        raise Refused(f"« {row.name} » est sorti du parc.", code="EQUIPEMENT_SORTI")
    return row


# Ce que les autres modules savent, s'ils sont actifs.


def suppliers(establishment_id) -> list[dict]:
    if not common.active(establishment_id, "purchasing"):
        return []
    from apps.purchasing.services import suppliers as registry

    rows = registry.search(establishment_id=establishment_id)
    return [{"id": row.pk, "name": row.name} for row in rows]


def supplier(establishment_id, supplier_id, name) -> tuple:
    """(identifiant, nom) : la fiche des Achats, sinon le texte saisi."""
    if supplier_id is None:
        return None, common.text(name)
    found = next((s for s in suppliers(establishment_id) if s["id"] == supplier_id), None)
    if found is None:
        raise Refused("Fournisseur inconnu dans cet établissement.", code="FOURNISSEUR_INCONNU")
    return found["id"], found["name"][:150]


def assets(establishment_id) -> list[dict]:
    if not common.active(establishment_id, "accounting"):
        return []
    from apps.accounting.services import asset_register

    return asset_register.directory(establishment_id)


def _asset(establishment_id, asset_id) -> tuple:
    if asset_id is None:
        return None, ""
    found = next((a for a in assets(establishment_id) if a["id"] == asset_id), None)
    if found is None:
        raise Refused("Immobilisation inconnue dans cet établissement.", code="FICHE_INCONNUE")
    return found["id"], found["code"]


# Écriture.


def _clean(establishment_id, values, row=None) -> dict:
    """Champs communs à la création et à la modification ; le lieu se change par `move`."""
    clean = {key: common.text(values.get(key)) for key in TEXTS}
    clean["name"] = common.needed(
        values.get("name"), "Donnez un nom à l'équipement.", "NOM_OBLIGATOIRE"
    )
    clean.update({key: values.get(key) for key in (*DATES, "purchase_value")})
    since, until = clean["warranty_from"], clean["warranty_until"]
    if since and until and until < since:
        raise Refused("La garantie finit avant de commencer.", code="DATES_INVALIDES")
    if since and not until:
        raise Refused("Indiquez la fin de la garantie.", code="DATES_INVALIDES")
    clean["criticality"] = values.get("criticality") or Equipment.Criticality.ORDINARY
    family_id = values["family_id"]
    if row is None or row.family_id != family_id:
        clean["family"] = common.in_place(Family, establishment_id, family_id, "Famille")
    # Une référence déjà enregistrée reste, même si la fiche a disparu de la liste.
    supplier_id = values.get("supplier_id")
    if row is None or supplier_id is None or row.supplier_ref != supplier_id:
        clean["supplier_ref"], clean["supplier_name"] = supplier(
            establishment_id, supplier_id, values.get("supplier_name")
        )
    asset_id = values.get("asset_id")
    if row is None or asset_id is None or row.asset_ref != asset_id:
        clean["asset_ref"], clean["asset_code"] = _asset(establishment_id, asset_id)
    unit = values.get("meter_unit") or ""
    if row is not None and row.meter_unit and unit != row.meter_unit and row.readings.exists():
        raise Refused(
            "Ce compteur a déjà des relevés : son unité ne change plus.", code="RELEVE_INVALIDE"
        )
    clean["meter_unit"] = unit
    return clean


def _container(establishment_id, parent_id, row=None) -> Equipment | None:
    if parent_id is None:
        return None
    parent = usable(establishment_id, parent_id)
    if row is not None:
        above = parent
        while above is not None:
            if above.pk == row.pk:
                raise Refused(
                    "Un équipement ne se range pas dans lui-même.", code="PARENT_INVALIDE"
                )
            above = above.parent
    return parent


def _next_code(establishment_id) -> str:
    """Numéro suivant ; un code déjà saisi à la main se saute."""
    while True:
        code = sequences.take(establishment_id, SEQUENCE)[0]
        if not of_place(establishment_id).filter(code=code).exists():
            return code


def create(establishment_id, *, location_id=None, parent_id=None, code="", **values) -> Equipment:
    with transaction.atomic():
        clean = _clean(establishment_id, values)
        parent = _container(establishment_id, parent_id)
        # Dans un autre équipement, il est là où est son contenant.
        place = (
            parent.location
            if parent
            else common.in_place(Location, establishment_id, location_id, "Lieu")
        )
        code = common.text(code).upper() or _next_code(establishment_id)
        row = Equipment(
            establishment_id=establishment_id, code=code, location=place, parent=parent, **clean
        )
        common.save(row, DUPLICATE)
        audit.record(
            "equipment.create", row, after={"code": row.code, "name": row.name, "at": place.name}
        )
        common.changed()
    return row


def update(equipment_id, *, expected_version, **values) -> Equipment:
    with transaction.atomic():
        row = common.locked(Equipment, equipment_id, expected_version)
        clean = _clean(row.establishment_id, values, row)
        if not clean["meter_unit"]:
            clean["meter_value"] = None
        common.apply(row, clean, action="equipment.edit", duplicate=DUPLICATE)
    return row


def _carry(row, target) -> None:
    """Déplace l'équipement et ce qu'il contient ; chaque déplacement garde sa trace."""
    if row.location_id != target.pk:
        EquipmentMove.objects.create(
            equipment=row,
            from_location=row.location,
            to_location=target,
            moved_by_id=current().user_id,
        )
        common.apply(row, {"location": target}, action="equipment.move")
    for part in row.parts.select_for_update():
        _carry(part, target)


def move(equipment_id, *, location_id=None, parent_id=None, expected_version=None) -> Equipment:
    """Un seul lieu à la fois. Un ordre ouvert garde son lieu de départ (16.3)."""
    with transaction.atomic():
        row = common.locked(Equipment, equipment_id, expected_version)
        parent = _container(row.establishment_id, parent_id, row)
        target = (
            parent.location
            if parent
            else common.in_place(Location, row.establishment_id, location_id, "Lieu")
        )
        if (parent.pk if parent else None) != row.parent_id:
            common.apply(row, {"parent": parent}, action="equipment.contain")
        _carry(row, target)
    return row


def set_status(equipment_id, status, *, expected_version=None, reason="") -> Equipment:
    with transaction.atomic():
        row = common.locked(Equipment, equipment_id, expected_version)
        if row.status == status:
            return row
        if status == Status.OUT:
            reason = common.needed(
                reason, "Dites pourquoi l'équipement sort du parc.", "MOTIF_OBLIGATOIRE"
            )
            if (
                row.orders.exclude(status__in=WorkOrder.ENDED).exists()
                or row.requests.filter(status__in=Request.OPEN).exists()
            ):
                raise Refused(
                    "Une demande ou un ordre est encore ouvert sur cet équipement.",
                    code="ELEMENT_UTILISE",
                )
            if row.parts.exclude(status=Status.OUT).exists():
                raise Refused(
                    "Cet équipement en contient d'autres : déplacez-les d'abord.",
                    code="ELEMENT_UTILISE",
                )
        before = row.status
        row.status = status
        row.version += 1
        row.save()
        audit.record(
            "equipment.status",
            row,
            before={"status": before},
            after={"status": status, "reason": common.text(reason)},
        )
        common.changed()
    return row


def remove(equipment_id) -> None:
    """Une fiche créée par erreur se supprime ; sinon l'équipement sort du parc (RG-EQU-01)."""
    with transaction.atomic():
        row = common.locked(Equipment, equipment_id)
        if (
            row.orders.exists()
            or row.requests.exists()
            or row.readings.exists()
            or row.parts.exists()
            or row.plans.exists()
            or row.inspections.exists()
            or row.contracts.exists()
        ):
            raise Refused(
                f"« {row.name} » a un historique : passez-le à « sorti ».",
                code="ELEMENT_UTILISE",
            )
        audit.record("equipment.delete", row, before={"code": row.code, "name": row.name})
        kept = [stored for stored in (row.photo, row.manual) if stored]
        row.delete()
        for stored in kept:
            files.remove(stored)
        common.changed()


def attach(equipment_id, kind, content) -> Equipment:
    """Photo, ou notice en PDF ; l'ancienne est remplacée."""
    if kind == "photo":
        body, content_type, extension = common.photo(content)
    else:
        body, content_type, extension = uploads.checked(content)
    with transaction.atomic():
        row = common.locked(Equipment, equipment_id)
        old = getattr(row, kind)
        stored = files.store(body, name=f"{row.code}-{kind}.{extension}", content_type=content_type)
        setattr(row, kind, stored)
        row.version += 1
        row.save()
        if old:
            files.remove(old)
        audit.record(f"equipment.{kind}", row, after={"file": stored.name})
        common.changed()
    return row


def read_meter(equipment_id, *, value, replaced=False, read_at=None, note="") -> MeterReading:
    """RG-EQU-03 : le relevé ne diminue pas, sauf remplacement déclaré du compteur."""
    read_at = read_at or timezone.now()
    with transaction.atomic():
        row = common.locked(Equipment, equipment_id)
        if row.status == Status.OUT:
            raise Refused(f"« {row.name} » est sorti du parc.", code="EQUIPEMENT_SORTI")
        if not row.meter_unit:
            raise Refused("Cet équipement n'a pas de compteur.", code="RELEVE_INVALIDE")
        if read_at > timezone.now():
            raise Refused("Un relevé ne se fait pas dans l'avenir.", code="RELEVE_INVALIDE")
        last = row.readings.order_by("-read_at", "-created_at").first()
        if last and read_at < last.read_at:
            raise Refused("Un relevé plus récent existe déjà.", code="RELEVE_INVALIDE")
        if last and not replaced and Decimal(value) < last.value:
            raise Refused(
                f"Le compteur marquait déjà {last.value.normalize():f}. S'il a été remplacé,"
                " dites-le.",
                code="RELEVE_INVALIDE",
            )
        reading = MeterReading.objects.create(
            equipment=row,
            value=value,
            replaced=replaced,
            note=common.text(note),
            read_at=read_at,
            read_by_id=current().user_id,
        )
        row.meter_value = value
        row.save(update_fields=["meter_value", "updated_at"])
        if replaced:
            from . import plans

            plans.meter_replaced(row, last.value if last else Decimal(0), Decimal(value))
            audit.record("equipment.meter_replaced", row, after={"value": str(value)})
        common.changed()
    return reading


def history(row) -> list[dict]:
    """Ordres, demandes, déplacements et relevés, du plus récent au plus ancien."""
    found = [
        {
            "kind": "ordre",
            "at": order.closed_at or order.created_at,
            "id": order.pk,
            "label": f"{order.number} · {order.title}",
            "detail": order.solution,
            "status": order.status,
        }
        for order in row.orders.all()
    ]
    found += [
        {
            "kind": "demande",
            "at": asked.created_at,
            "id": asked.pk,
            "label": f"{asked.number} · {asked.description}",
            "detail": "",
            "status": asked.status,
        }
        for asked in row.requests.all()
    ]
    found += [
        {
            "kind": "deplacement",
            "at": moved.created_at,
            "id": None,
            "label": f"{moved.from_location.name} → {moved.to_location.name}",
            "detail": "",
            "status": "",
        }
        for moved in row.moves.select_related("from_location", "to_location")
    ]
    found += [
        {
            "kind": "remplacement" if reading.replaced else "releve",
            "at": reading.read_at,
            "id": None,
            "label": f"{reading.value.normalize():f}",
            "detail": reading.note,
            "status": "",
        }
        for reading in row.readings.all()
    ]
    return sorted(found, key=lambda item: item["at"], reverse=True)[:200]


def broken(row) -> None:
    """Un problème bloquant signalé : l'équipement ne sert plus."""
    if row.status == Status.IN_SERVICE:
        set_status(row.pk, Status.BROKEN)


def repaired(row) -> None:
    """Dernier problème réglé : l'équipement repart, sauf si un autre l'arrête encore."""
    if row.status != Status.BROKEN:
        return
    others = row.orders.exclude(status__in=WorkOrder.ENDED).filter(is_blocking=True)
    if not (
        others.exists() or row.requests.filter(status__in=Request.OPEN, is_blocking=True).exists()
    ):
        set_status(row.pk, Status.IN_SERVICE)


def photo_of(establishment_id, photo_id) -> Photo:
    return Photo.objects.select_related("file", "request", "order").get(
        Q(request__establishment_id=establishment_id) | Q(order__establishment_id=establishment_id),
        pk=photo_id,
    )

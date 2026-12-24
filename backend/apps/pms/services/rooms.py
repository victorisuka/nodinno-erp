"""Parc : types de chambres, chambres, équipements, communications, mises hors service.

Spécifications du PMS, section 3 (lot P-L1). Les réservations (P-L3) et les séjours (P-L5)
s'inscrivent dans `BLOCK_CONFLICTS` et `ARCHIVE_BLOCKERS` pour bloquer une mise hors service
ou un archivage qui les toucherait (RG-PAR-03, RG-PAR-05).
"""

import datetime

from django.db import IntegrityError, transaction
from django.db.models import F, Max, Q

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, domain_events, events, sequences
from apps.core.services.legal_entities import VersionConflict

from ..models import (
    Amenity,
    CleanlinessEvent,
    Closure,
    ConnectingRoom,
    Room,
    RoomBlock,
    RoomType,
    RoomTypePeriod,
)

# Fonctions (chambre, début, fin) -> [motifs] : réservations ou séjours touchés.
BLOCK_CONFLICTS = []
# Fonctions (chambre) -> [motifs] : ce qui empêche d'archiver une chambre.
ARCHIVE_BLOCKERS = []
# Appelés quand une chambre revient à la vente : [(establishment_id)].
ROOM_FREED = []

DEFAULT_AMENITIES = [
    ("CLIM", "Climatisation"),
    ("WIFI", "Wi-Fi"),
    ("TV", "Télévision"),
    ("MINIBAR", "Minibar"),
    ("COFFRE", "Coffre-fort"),
    ("BALCON", "Balcon"),
    ("VUE", "Vue"),
    ("BAIGNOIRE", "Baignoire"),
]
TYPE_FIELDS = {
    "name",
    "translations",
    "max_adults",
    "max_children",
    "max_occupancy",
    "beds",
    "amenities",
    "description",
    "display_order",
}
ROOM_FIELDS = {"number", "floor", "building", "amenities_added", "amenities_removed", "notes"}


def clock_day(establishment_id) -> datetime.date:
    """Journée que donne l'horloge : jour local, avant l'heure de bascule la veille."""
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id))


def today(establishment_id) -> datetime.date:
    """Date d'exploitation du PMS (RG-PMS-04, décision B3) : elle n'avance qu'à la clôture.

    Le lendemain de la dernière journée clôturée ; avant toute clôture, la journée de
    l'horloge. Une clôture oubliée laisse le travail continuer sur l'ancienne date (RG-CLO-05).
    """
    last = Closure.objects.filter(establishment_id=establishment_id).aggregate(day=Max("day"))
    if last["day"] is not None:
        return last["day"] + datetime.timedelta(days=1)
    return clock_day(establishment_id)


# Équipements.


def default_amenities() -> None:
    """Catalogue de départ, créé à l'activation du module ; rejouable."""
    for code, name in DEFAULT_AMENITIES:
        Amenity.objects.get_or_create(code=code, defaults={"name": name})


def add_amenity(*, code, name) -> Amenity:
    code = code.strip().upper()
    if Amenity.objects.filter(code=code).exists():
        raise Refused(f"L'équipement {code} existe déjà.", code="CODE_EXISTANT")
    amenity = Amenity.objects.create(code=code, name=name.strip())
    audit.record("amenity.create", amenity, after={"code": code, "name": amenity.name})
    return amenity


def _amenities(codes) -> list[str]:
    codes = sorted({c.strip().upper() for c in codes or [] if c.strip()})
    known = set(Amenity.objects.filter(code__in=codes).values_list("code", flat=True))
    unknown = [c for c in codes if c not in known]
    if unknown:
        raise Refused(f"Équipement inconnu : {', '.join(unknown)}.", code="EQUIPEMENT_INCONNU")
    return codes


# Types de chambres (section 3.1).


def _capacity(values) -> None:
    adults, children = values["max_adults"], values["max_children"]
    occupancy = values["max_occupancy"]
    if adults < 1:
        raise Refused("Au moins un adulte.", code="CAPACITE_INVALIDE")
    if occupancy < adults or occupancy > adults + children:
        raise Refused(
            "La capacité totale est entre le nombre d'adultes et adultes plus enfants.",
            code="CAPACITE_INVALIDE",
        )


def create_type(
    *,
    establishment_id,
    code,
    name,
    max_adults,
    max_children=0,
    max_occupancy=None,
    translations=None,
    beds=None,
    amenities=None,
    description="",
    display_order=0,
) -> RoomType:
    values = {
        "max_adults": max_adults,
        "max_children": max_children,
        "max_occupancy": max_occupancy or max_adults + max_children,
    }
    _capacity(values)
    with transaction.atomic():
        try:
            with transaction.atomic():
                room_type = RoomType.objects.create(
                    establishment_id=establishment_id,
                    code=code.strip().upper(),
                    name=name.strip(),
                    translations=translations or {},
                    beds=beds or [],
                    amenities=_amenities(amenities),
                    description=description,
                    display_order=display_order,
                    **values,
                )
        except IntegrityError:
            raise Refused(f"Le type {code} existe déjà.", code="CODE_EXISTANT") from None
        audit.record("room_type.create", room_type, after={"code": room_type.code, **values})
    return room_type


def update_type(type_id, *, expected_version, **changes) -> RoomType:
    """Le code ne change pas : il identifie le type sur les réservations et les tarifs."""
    unknown = set(changes) - TYPE_FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        room_type = RoomType.objects.select_for_update().get(pk=type_id)
        if room_type.version != expected_version:
            raise VersionConflict
        before = {field: getattr(room_type, field) for field in changes}
        if "amenities" in changes:
            changes["amenities"] = _amenities(changes["amenities"])
        for field, value in changes.items():
            setattr(room_type, field, value)
        _capacity(
            {
                "max_adults": room_type.max_adults,
                "max_children": room_type.max_children,
                "max_occupancy": room_type.max_occupancy,
            }
        )
        room_type.version += 1
        room_type.save()
        audit.record("room_type.edit", room_type, before=before, after=changes)
    return room_type


def sellable(room_type) -> int:
    """Quantité vendable : chambres actives du type (section 3.1)."""
    return room_type.rooms.filter(status=Room.Status.ACTIVE).count()


def set_type_archived(type_id, archived: bool) -> RoomType:
    """Un type ne se supprime pas : il s'archive et reste lisible (RG-PAR-03, RG-PAR-04)."""
    with transaction.atomic():
        room_type = RoomType.objects.select_for_update().get(pk=type_id)
        if archived and sellable(room_type):
            raise Refused(
                "Des chambres actives sont encore de ce type : changez-les de type ou "
                "archivez-les d'abord.",
                code="TYPE_UTILISE",
            )
        before = room_type.status
        room_type.status = RoomType.Status.ARCHIVED if archived else RoomType.Status.ACTIVE
        room_type.version += 1
        room_type.save()
        audit.record(
            "room_type.archive" if archived else "room_type.reactivate",
            room_type,
            before={"status": before},
            after={"status": room_type.status},
        )
    return room_type


# Chambres (section 3.2).


def _active_type(type_id, establishment_id) -> RoomType:
    room_type = RoomType.objects.filter(pk=type_id, establishment_id=establishment_id).first()
    if room_type is None:
        raise Refused("Type de chambre inconnu.", code="TYPE_INCONNU")
    if room_type.status != RoomType.Status.ACTIVE:
        raise Refused("Ce type est archivé.", code="TYPE_ARCHIVE")
    return room_type


def directory(establishment_id, room_id=None) -> list[dict]:
    """Chambres telles qu'un autre module les cite : ni séjour, ni client."""
    rows = Room.objects.filter(establishment_id=establishment_id)
    if room_id:
        rows = rows.filter(pk=room_id)
    return [
        {
            "id": str(room.pk),
            "number": room.number,
            "building": room.building,
            "floor": room.floor,
            "active": room.status == Room.Status.ACTIVE,
        }
        for room in rows.order_by("number")
    ]


def _saved(room) -> None:
    """La maintenance range ses lieux d'après les chambres."""
    domain_events.publish(
        "room.saved",
        {"room_id": str(room.pk), "establishment_id": str(room.establishment_id)},
        producer="pms",
    )


def create_room(
    *,
    establishment_id,
    number,
    room_type_id,
    floor="",
    building="",
    amenities_added=None,
    amenities_removed=None,
    notes="",
) -> Room:
    room_type = _active_type(room_type_id, establishment_id)
    with transaction.atomic():
        try:
            with transaction.atomic():
                room = Room.objects.create(
                    establishment_id=establishment_id,
                    number=number.strip(),
                    room_type=room_type,
                    floor=floor.strip(),
                    building=building.strip(),
                    amenities_added=_amenities(amenities_added),
                    amenities_removed=_amenities(amenities_removed),
                    notes=notes,
                )
        except IntegrityError:
            raise Refused(
                f"La chambre {number} existe déjà dans l'établissement.", code="NUMERO_EXISTANT"
            ) from None
        RoomTypePeriod.objects.create(
            room=room, room_type=room_type, valid_from=today(establishment_id)
        )
        audit.record("room.create", room, after={"number": room.number, "type": room_type.code})
        _saved(room)
    return room


def update_room(room_id, *, expected_version, **changes) -> Room:
    unknown = set(changes) - ROOM_FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id)
        if room.version != expected_version:
            raise VersionConflict
        before = {field: getattr(room, field) for field in changes}
        for field in ("amenities_added", "amenities_removed"):
            if field in changes:
                changes[field] = _amenities(changes[field])
        if "number" in changes:
            changes["number"] = changes["number"].strip()
        for field, value in changes.items():
            setattr(room, field, value)
        room.version += 1
        try:
            with transaction.atomic():
                room.save()
        except IntegrityError:
            raise Refused(
                f"La chambre {room.number} existe déjà dans l'établissement.",
                code="NUMERO_EXISTANT",
            ) from None
        audit.record("room.edit", room, before=before, after=changes)
        _saved(room)
    return room


def type_on(room, day) -> RoomType | None:
    """Type de la chambre une nuit donnée, d'après l'historique (RG-PAR-02)."""
    period = (
        room.type_periods.filter(valid_from__lte=day)
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=day))
        .select_related("room_type")
        .first()
    )
    return period.room_type if period else None


def change_type(room_id, *, room_type_id, effective_from, reason="") -> Room:
    """Change le type à partir d'une date, jamais avant aujourd'hui : le passé ne bouge pas."""
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id)
        room_type = _active_type(room_type_id, room.establishment_id)
        day = today(room.establishment_id)
        if effective_from < day:
            raise Refused("Un changement de type ne s'applique pas au passé.", code="DATE_PASSEE")
        current = room.type_periods.filter(valid_to__isnull=True).get()
        if current.room_type_id == room_type.pk:
            raise Refused("La chambre est déjà de ce type.", code="TYPE_INCHANGE")
        if effective_from <= current.valid_from:
            raise Refused(
                "Un autre changement de type est déjà prévu à cette date ou après.",
                code="DATE_PASSEE",
            )
        current.valid_to = effective_from
        current.save(update_fields=["valid_to", "updated_at"])
        RoomTypePeriod.objects.create(
            room=room, room_type=room_type, valid_from=effective_from, reason=reason.strip()
        )
        before = room.room_type.code
        if effective_from <= day:
            room.room_type = room_type
        room.version += 1
        room.save()
        audit.record(
            "room.change_type",
            room,
            before={"type": before},
            after={
                "type": room_type.code,
                "from": effective_from.isoformat(),
                "reason": reason,
            },
        )
    return room


def sync_current_types(establishment_id) -> None:
    """Applique les changements de type dont la date est arrivée."""
    day = today(establishment_id)
    due = RoomTypePeriod.objects.filter(
        room__establishment_id=establishment_id, valid_from__lte=day, valid_to__isnull=True
    ).exclude(room__room_type=F("room_type"))
    for period in due.select_related("room"):
        Room.objects.filter(pk=period.room_id).update(room_type=period.room_type_id)


def set_room_archived(room_id, archived: bool) -> Room:
    """Une chambre qui a reçu un séjour s'archive, ne se supprime pas (section 3.2)."""
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id)
        if archived:
            reasons = [reason for check in ARCHIVE_BLOCKERS for reason in check(room)]
            if reasons:
                raise Refused(
                    f"Archivage impossible : {'; '.join(reasons)}.", code="CHAMBRE_UTILISEE"
                )
        elif room.room_type.status != RoomType.Status.ACTIVE:
            raise Refused("Réactivez d'abord le type de la chambre.", code="TYPE_ARCHIVE")
        before = room.status
        room.status = Room.Status.ARCHIVED if archived else Room.Status.ACTIVE
        room.version += 1
        room.save()
        audit.record(
            "room.archive" if archived else "room.reactivate",
            room,
            before={"status": before},
            after={"status": room.status},
        )
        _saved(room)
    return room


# Chambres communicantes (EF-PMS-04, RG-PAR-06).


def _pair(room_id, other_id):
    rooms = {str(r.pk): r for r in Room.objects.filter(pk__in=[room_id, other_id])}
    if str(room_id) == str(other_id):
        raise Refused("Une chambre ne communique pas avec elle-même.", code="LIEN_INVALIDE")
    if len(rooms) != 2:
        raise Room.DoesNotExist
    first, second = rooms[str(room_id)], rooms[str(other_id)]
    if first.establishment_id != second.establishment_id:
        raise Refused(
            "Deux chambres communicantes sont du même établissement.", code="LIEN_INVALIDE"
        )
    return sorted([first, second], key=lambda r: str(r.pk))


def connect(room_id, other_id) -> ConnectingRoom:
    a, b = _pair(room_id, other_id)
    link, created = ConnectingRoom.objects.get_or_create(room_a=a, room_b=b)
    if created:
        audit.record("room.connect", link, after={"rooms": [a.number, b.number]})
    return link


def disconnect(room_id, other_id) -> None:
    a, b = _pair(room_id, other_id)
    deleted, _ = ConnectingRoom.objects.filter(room_a=a, room_b=b).delete()
    if deleted:
        audit.record("room.disconnect", a, after={"rooms": [a.number, b.number]})


def connected(room) -> list[Room]:
    links = ConnectingRoom.objects.filter(Q(room_a=room) | Q(room_b=room))
    ids = [link.room_b_id if link.room_a_id == room.pk else link.room_a_id for link in links]
    return list(Room.objects.filter(pk__in=ids).order_by("number"))


# Mise hors service (section 3.3).


def block(room_id, *, reason, start_date, end_date=None) -> RoomBlock:
    """Retire la chambre de la vente ; refusé s'il reste des réservations à réaffecter."""
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    if end_date is not None and end_date <= start_date:
        raise Refused("La fin est après le début.", code="PERIODE_INVALIDE")
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id)
        if room.status != Room.Status.ACTIVE:
            raise Refused("Cette chambre est archivée.", code="CHAMBRE_ARCHIVEE")
        if start_date < today(room.establishment_id):
            raise Refused(
                "Une mise hors service ne commence pas dans le passé.", code="DATE_PASSEE"
            )
        conflicts = [c for check in BLOCK_CONFLICTS for c in check(room, start_date, end_date)]
        if conflicts:
            raise Refused(
                "Réaffectez d'abord : " + "; ".join(conflicts) + ".", code="RESERVATIONS_EN_CONFLIT"
            )
        try:
            with transaction.atomic():
                blocked = RoomBlock.objects.create(
                    room=room, reason=reason, start_date=start_date, end_date=end_date
                )
        except IntegrityError:
            raise Refused(
                "La chambre est déjà hors service sur une partie de cette période.",
                code="DEJA_HORS_SERVICE",
            ) from None
        audit.record(
            "room.block",
            blocked,
            after={
                "room": room.number,
                "reason": reason,
                "from": start_date.isoformat(),
                "to": end_date.isoformat() if end_date else None,
            },
        )
    return blocked


def release(block_id, *, user_id) -> Room:
    """Remise en service : la chambre revient à la vente et reste sale jusqu'au contrôle."""
    with transaction.atomic():
        blocked = RoomBlock.objects.select_for_update().select_related("room").get(pk=block_id)
        if blocked.released_at:
            raise Refused("Cette mise hors service est déjà levée.", code="DEJA_LEVE")
        room = blocked.room
        day = today(room.establishment_id)
        if blocked.end_date is not None and blocked.end_date <= day:
            raise Refused("Cette mise hors service est déjà terminée.", code="DEJA_LEVE")
        after = {"room": room.number, "reason": blocked.reason}
        if blocked.start_date >= day:
            # Pas encore commencée : elle disparaît, aucune nuit n'a été retirée de la vente.
            audit.record("room.block_cancel", blocked, after=after)
            blocked.delete()
        else:
            blocked.end_date = day
            blocked.released_at = datetime.datetime.now(datetime.UTC)
            blocked.released_by_id = user_id
            blocked.save()
            audit.record("room.release", blocked, after={**after, "to": day.isoformat()})
            set_cleanliness(room, Room.Cleanliness.DIRTY, reason="Remise en service")
        for freed in ROOM_FREED:
            freed(room.establishment_id)
    return room


def set_cleanliness(room, state, *, reason="") -> Room:
    """Change la propreté d'une chambre, tracée et publiée (10.1, RG-HSK-03)."""
    if state not in Room.Cleanliness.values:
        raise Refused("État de propreté inconnu.")
    before = room.cleanliness
    if before == state:
        return room
    room.cleanliness = state
    room.save(update_fields=["cleanliness", "updated_at"])
    CleanlinessEvent.objects.create(room=room, before=before, after=state, reason=reason[:200])
    domain_events.publish(
        "room.cleanliness_changed",
        {
            "room_id": str(room.pk),
            "number": room.number,
            "establishment_id": str(room.establishment_id),
            "before": before,
            "after": state,
        },
        producer="pms",
    )
    events.emit("room.changed", payload={"room_id": str(room.pk)})
    return room


def blocked_on(room, day) -> RoomBlock | None:
    return (
        room.blocks.filter(start_date__lte=day)
        .filter(Q(end_date__isnull=True) | Q(end_date__gt=day))
        .first()
    )

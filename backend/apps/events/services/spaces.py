"""Espaces simples et réunis, capacités, prix, ressources mobiles (8.1 ; EF-EVT-01)."""

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import approvals, audit, files, uploads
from apps.socle.services import money

from ..models import (
    ListStatus,
    Occupation,
    Resource,
    Space,
    SpaceLayout,
    SpacePart,
    SpacePhoto,
    SpaceRate,
)
from . import common

Status = Space.Status
MAX_PHOTOS = 12


def of_place(establishment_id):
    return Space.objects.filter(establishment_id=establishment_id)


def simple_ids(space) -> list:
    """Espaces simples que l'on occupe en prenant celui-ci (M9)."""
    if not space.is_composite:
        return [space.pk]
    return sorted((part.simple_id for part in space.parts.all()), key=str)


def usable(space) -> bool:
    """Une réunion ne se vend que si chacune de ses parties se vend."""
    if space.status != Status.ACTIVE:
        return False
    return all(part.simple.status == Status.ACTIVE for part in space.parts.all())


def _held_later(space_ids) -> bool:
    return Occupation.objects.filter(
        space_id__in=space_ids, is_blocking=True, ends_at__gt=timezone.now()
    ).exists()


def _clean(values) -> dict:
    return {
        "code": common.needed(
            values.get("code"), "Donnez un code à l'espace.", "CODE_OBLIGATOIRE"
        ).upper(),
        "name": common.needed(values.get("name"), "Donnez un nom à l'espace.", "NOM_OBLIGATOIRE"),
        "area": values.get("area"),
        "features": common.text(values.get("features")),
        "opens_at": values.get("opens_at"),
        "closes_at": values.get("closes_at"),
        "quiet_from": values.get("quiet_from"),
    }


def _compose(space, part_ids) -> None:
    """RG-ESP-06 : une réunion ne contient que des espaces simples du même établissement."""
    wanted = set(part_ids or ())
    if not space.is_composite:
        if wanted:
            raise Refused("Un espace simple n'a pas de parties.", code="COMPOSITION_INVALIDE")
        return
    if len(wanted) < 2:
        raise Refused("Une réunion d'espaces en contient au moins deux.", code="REUNION_INCOMPLETE")
    present = set(space.parts.values_list("simple_id", flat=True))
    if wanted == present:
        return
    if space.slots.filter(ends_at__gt=timezone.now()).exists():
        raise Refused(
            "Cette réunion a des créneaux à venir : sa composition ne change plus. Créez-en une"
            " autre.",
            code="ELEMENT_UTILISE",
        )
    found = of_place(space.establishment_id).filter(
        pk__in=wanted, is_composite=False, status=Status.ACTIVE
    )
    if found.count() != len(wanted):
        raise Refused(
            "Une réunion ne contient que des espaces simples et actifs de l'établissement.",
            code="COMPOSITION_INVALIDE",
        )
    space.parts.exclude(simple_id__in=wanted).delete()
    for simple_id in wanted - present:
        SpacePart.objects.create(composite=space, simple_id=simple_id)
    audit.record(
        "event_space.compose",
        space,
        before={"parts": sorted(map(str, present))},
        after={"parts": sorted(map(str, wanted))},
    )


def _layouts(space, rows) -> None:
    if len({row["layout"] for row in rows}) != len(rows):
        raise Refused("Une disposition est saisie deux fois.", code="DISPOSITION_EN_DOUBLE")
    before = _plain(space.layouts.order_by("layout"), LAYOUT_FIELDS)
    space.layouts.all().delete()
    for row in rows:
        SpaceLayout.objects.create(space=space, **row)
    _trace("event_space.layouts", space, before, _plain(rows, LAYOUT_FIELDS, "layout"))


def _rates(space, rows) -> None:
    currency = approvals.currency_of(space.establishment_id)
    before = _plain(space.rates.order_by("unit", "season"), RATE_FIELDS)
    # Un prix déjà saisi garde sa devise si celle de l'établissement a changé depuis.
    clean = []
    for row in rows:
        starts_on, ends_on = row.get("starts_on"), row.get("ends_on")
        if starts_on and ends_on and ends_on < starts_on:
            raise Refused("Une saison finit avant de commencer.", code="DATES_INVALIDES")
        clean.append(
            {
                "unit": row["unit"],
                "season": common.text(row.get("season")),
                "starts_on": starts_on,
                "ends_on": ends_on,
                "weekdays": sorted(set(row.get("weekdays") or ())),
                "price": money.quantize(row["price"], currency),
                "currency": currency,
            }
        )
    space.rates.all().delete()
    for row in clean:
        SpaceRate.objects.create(space=space, **row)
    _trace("event_space.rates", space, before, _plain(clean, RATE_FIELDS, "unit"))


LAYOUT_FIELDS = ("layout", "capacity", "setup_minutes", "teardown_minutes")
RATE_FIELDS = ("unit", "season", "starts_on", "ends_on", "weekdays", "price", "currency")


def _plain(rows, fields, order=None) -> list[dict]:
    found = [
        {f: common.plain(r.get(f) if isinstance(r, dict) else getattr(r, f)) for f in fields}
        for r in rows
    ]
    return sorted(found, key=lambda r: r[order]) if order else found


def _trace(action, space, before, after) -> None:
    if before != after:
        audit.record(action, space, before={"rows": before}, after={"rows": after})


def create(establishment_id, *, is_composite=False, part_ids=(), layouts=(), rates=(), **values):
    with transaction.atomic():
        row = Space(establishment_id=establishment_id, is_composite=is_composite, **_clean(values))
        common.save(row, "Un espace porte déjà ce code.")
        audit.record("event_space.create", row, after={"code": row.code, "name": row.name})
        _compose(row, part_ids)
        _layouts(row, layouts)
        _rates(row, rates)
        common.changed()
    return row


def update(space_id, *, expected_version, part_ids=(), layouts=(), rates=(), **values) -> Space:
    """Simple ou réunion, un espace le reste : ses créneaux passés en dépendent."""
    with transaction.atomic():
        row = common.locked(Space, space_id, expected_version)
        common.apply(
            row,
            _clean(values),
            action="event_space.edit",
            duplicate="Un espace porte déjà ce code.",
        )
        _compose(row, part_ids)
        _layouts(row, layouts)
        _rates(row, rates)
    return row


def set_status(space_id, *, expected_version, status) -> Space:
    """Indisponible : rien de nouveau ne s'y vend ; ce qui est déjà vendu reste à traiter."""
    with transaction.atomic():
        row = common.locked(Space, space_id, expected_version)
        if status == Status.ARCHIVED:
            unions = Space.objects.filter(parts__simple=row).exclude(status=Status.ARCHIVED)
            if unions.exists():
                raise Refused(
                    f"Cet espace fait partie de « {unions.first().name} » : archivez-la d'abord.",
                    code="ELEMENT_UTILISE",
                )
            if row.slots.filter(is_blocking=True, ends_at__gt=timezone.now()).exists() or (
                not row.is_composite and _held_later([row.pk])
            ):
                raise Refused(
                    "Cet espace est encore réservé : déplacez ces créneaux d'abord.",
                    code="ELEMENT_UTILISE",
                )
        common.apply(row, {"status": status}, action="event_space.status")
    return row


def attach_plan(space_id, content) -> Space:
    body, content_type, extension = uploads.checked(content)
    with transaction.atomic():
        row = common.locked(Space, space_id)
        old = row.plan
        row.plan = files.store(body, name=f"plan.{extension}", content_type=content_type)
        row.version += 1
        row.save()
        if old:
            files.remove(old)
        audit.record("event_space.plan", row, after={"file": row.plan.name})
        common.changed()
    return row


def add_photo(space_id, content) -> SpacePhoto:
    body, content_type, extension = uploads.checked(content)
    if content_type != "image/jpeg":
        raise Refused("Choisissez une photo (JPEG ou PNG).", code="FICHIER_INVALIDE")
    with transaction.atomic():
        row = common.locked(Space, space_id)
        if row.photos.count() >= MAX_PHOTOS:
            raise Refused(f"Un espace a {MAX_PHOTOS} photos au plus.", code="TROP_DE_PHOTOS")
        stored = files.store(body, name=f"photo.{extension}", content_type=content_type)
        photo = SpacePhoto.objects.create(space=row, file=stored)
        audit.record("event_space.photo", row, after={"photo": str(photo.pk)})
        common.changed()
    return photo


def remove_photo(photo_id) -> None:
    with transaction.atomic():
        photo = SpacePhoto.objects.select_for_update().get(pk=photo_id)
        stored, space = photo.file, photo.space
        audit.record("event_space.photo_removed", space, before={"photo": str(photo.pk)})
        photo.delete()
        files.remove(stored)
        common.changed()


# Ressources mobiles.


def save_resource(
    establishment_id,
    *,
    name,
    quantity,
    resource_id=None,
    expected_version=None,
    archived=False,
) -> Resource:
    from . import occupancy

    name = common.needed(name, "Donnez un nom au matériel.", "NOM_OBLIGATOIRE")
    duplicate = "Un matériel porte déjà ce nom."
    with transaction.atomic():
        if resource_id is None:
            row = Resource(establishment_id=establishment_id, name=name, quantity=quantity)
            common.save(row, duplicate)
            audit.record("event_resource.create", row, after={"name": name, "quantity": quantity})
            common.changed()
            return row
        row = common.locked(Resource, resource_id, expected_version)
        kept = 0 if archived else quantity
        promised = occupancy.peak(row, timezone.now(), None)
        if promised > kept:
            raise Refused(
                f"{promised} sont déjà réservés sur un même créneau à venir.",
                code="RESSOURCE_INSUFFISANTE",
            )
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(
            row,
            {"name": name, "quantity": quantity, "status": status},
            action="event_resource.edit",
            duplicate=duplicate,
        )
    return row

"""Fiche d'exécution : qui fait quoi, où et quand (10.1).

Ce qui vient du dossier (personnes, espaces, matériel, prestations) se copie à la diffusion ;
le déroulé, le personnel demandé, les consignes et les allergies se saisissent. Chaque équipe ne
lit que sa partie et ne confirme à nouveau que si cette partie change. Aucun prix n'entre dans une
fiche.
"""

import datetime
from collections import defaultdict
from decimal import Decimal
from uuid import UUID, uuid4

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Membership
from apps.core.services import audit, notifications, parameters

from ..models import (
    Booking,
    LineFamily,
    Sheet,
    SheetAck,
    SheetItem,
    StepDone,
    Team,
    TeamMember,
)
from . import common, deposits, lodging, occupancy, outcome, quotes, slots

VIEW = "event_sheet.view"
ALLERGY_DAYS = "events.allergy_days"
Status, Kind = Sheet.Status, SheetItem.Kind
LOCAL = "%Y-%m-%dT%H:%M"
TEAMS = tuple(Team.values)
PUBLISHABLE = (Booking.Status.CONFIRMED, Booking.Status.RUNNING)
WRITABLE = (*slots.EDITABLE, Booking.Status.RUNNING)
MARGIN, DAY = datetime.timedelta(days=7), datetime.timedelta(days=1)

# Qui lit quoi. Une allergie est une donnée de santé : seulement qui prépare et qui sert.
ALLERGY_TEAMS = (Team.KITCHEN, Team.ROOM)
RESOURCE_TEAMS = (Team.ROOM, Team.TECHNICAL)
FAMILY_TEAMS = {
    LineFamily.CATERING: (Team.KITCHEN, Team.ROOM),
    LineFamily.EQUIPMENT: RESOURCE_TEAMS,
    LineFamily.PROVIDER: RESOURCE_TEAMS,
    LineFamily.LODGING: (Team.LODGING,),
    LineFamily.ROOM: (),  # L'espace et son créneau le disent déjà.
}


# Équipes.


def members(establishment_id) -> dict:
    """Personnes de chaque équipe, tant que leur adhésion est active."""
    active = Membership.objects.filter(status=Membership.Status.ACTIVE).values("user_id")
    rows = TeamMember.objects.filter(establishment_id=establishment_id, user_id__in=active)
    found = {team: [] for team in TEAMS}
    for row in rows.select_related("user").order_by("user__first_name", "user__last_name"):
        found[row.team].append(row.user)
    return found


def teams_of(establishment_id, user_id) -> set:
    rows = TeamMember.objects.filter(establishment_id=establishment_id, user_id=user_id)
    return set(rows.values_list("team", flat=True))


def readers(establishment_id) -> list:
    """Personnes qui peuvent lire une fiche ici : on compose les équipes avec elles."""
    rows = notifications.holders(VIEW, establishment_id)
    return sorted((m.user for m in rows), key=lambda u: (u.first_name, u.last_name))


def set_team(establishment_id, team, user_ids) -> None:
    wanted = set(user_ids)
    with transaction.atomic():
        Establishment.objects.select_for_update().get(pk=establishment_id)
        rows = TeamMember.objects.filter(establishment_id=establishment_id, team=team)
        kept = set(rows.values_list("user_id", flat=True))
        if wanted - kept - {u.pk for u in readers(establishment_id)}:
            raise Refused(
                "Cette personne n'a pas le droit de lire les fiches ici.", code="PERSONNE_INCONNUE"
            )
        rows.exclude(user_id__in=wanted).delete()
        for user_id in sorted(wanted - kept):
            TeamMember.objects.create(establishment_id=establishment_id, team=team, user_id=user_id)
        if wanted != kept:
            audit.record(
                "event_sheet.team",
                Establishment.objects.get(pk=establishment_id),
                before={"team": team, "members": sorted(map(str, kept))},
                after={"team": team, "members": sorted(map(str, wanted))},
            )
        common.changed()


# Contenu.


def _count(value) -> str:
    return f"{Decimal(value).normalize():f}"


def facts(booking) -> dict:
    """Ce que le dossier dit aujourd'hui, à l'heure du lieu."""
    zone, quote = common.zone(booking.establishment_id), deposits.contract(booking)

    def local(moment):
        return moment.astimezone(zone).strftime(LOCAL)

    guests = booking.guaranteed or (quote.guests if quote else booking.expected)
    found = {"guests": guests, "slots": [], "resources": [], "lines": []}
    rows = booking.slots.select_related("space").order_by("starts_at", "pk")
    for slot in rows.prefetch_related("resources__resource"):
        held_from, held_to = occupancy.of_slot(slot)
        found["slots"].append(
            {
                "key": str(slot.pk),
                "space_id": str(slot.space_id),
                "label": slot.space.name,
                "layout": slot.layout,
                "guests": slot.guests,
                "starts_at": local(slot.starts_at),
                "ends_at": local(slot.ends_at),
                "held_from": local(held_from),
                "held_to": local(held_to),
            }
        )
        for use in sorted(slot.resources.all(), key=lambda u: u.resource.name):
            found["resources"].append(
                {
                    "key": f"{slot.pk}:{use.resource_id}",
                    "label": use.resource.name,
                    "space": slot.space.name,
                    "quantity": str(use.quantity),
                }
            )
    for line in quote.lines.order_by("position") if quote else ():
        each = line.quantity * guests if line.per_person else line.quantity
        found["lines"].append(
            {
                "key": str(line.key),
                "family": line.family,
                "label": line.label,
                "on_date": line.on_date and line.on_date.isoformat(),
                "quantity": _count(each),
            }
        )
    rooms = lodging.announced(booking)
    if rooms:  # Absent sans contingent : une fiche déjà diffusée reste à jour.
        found["rooms"] = rooms
    return found


BLANK = {
    "team": "",
    "space": "",
    "layout": "",
    "space_id": None,
    "starts_at": None,
    "ends_at": None,
    "held_from": None,
    "held_to": None,
    "on_date": None,
    "to_date": None,
    "quantity": None,
}


def _entry(kind, key, label, **values) -> dict:
    return {**BLANK, "kind": kind, "key": str(key), "label": label, **values}


def _written(items, zone, team) -> dict:
    """Lignes saisies qui regardent cette équipe, par nature ; un texte effacé disparaît."""
    found = defaultdict(list)
    for item in items:
        mine = team in ALLERGY_TEAMS if item.kind == Kind.ALLERGY else item.team in ("", team)
        if mine and item.label:
            found[item.kind].append(
                _entry(
                    item.kind,
                    item.key,
                    item.label,
                    team=item.team,
                    starts_at=item.starts_at and item.starts_at.astimezone(zone).strftime(LOCAL),
                    ends_at=item.ends_at and item.ends_at.astimezone(zone).strftime(LOCAL),
                    quantity=item.guests and str(item.guests),
                )
            )
    for kind in (Kind.STEP, Kind.STAFF):
        found[kind].sort(key=lambda e: e["starts_at"])
    return found


def part(known, items, zone, team) -> list[dict]:
    """La fiche d'une équipe, les allergies en premier (RG-EXE-04). Vide : rien ne la regarde.

    Ce qui s'adresse à toutes les équipes ne suffit pas à y mêler une équipe sans tâche ; la
    salle, elle, sert à tout événement.
    """
    written = _written(items, zone, team)
    own = [
        _entry("prestation", r["key"], r["label"], quantity=r["quantity"], on_date=r["on_date"])
        for r in known.get("lines", ())
        if team in FAMILY_TEAMS[r["family"]]
    ]
    if team in RESOURCE_TEAMS:
        own += [
            _entry("materiel", r["key"], r["label"], quantity=r["quantity"], space=r["space"])
            for r in known.get("resources", ())
        ]
    if team == Team.LODGING:
        own += [
            _entry(
                "chambres",
                r["key"],
                r["label"],
                quantity=str(r["rooms"]),
                on_date=r["arrival"],
                to_date=r["departure"],
            )
            for r in known.get("rooms", ())
        ]
    named = written[Kind.ALLERGY] or any(e["team"] for rows in written.values() for e in rows)
    if not (own or named or team == Team.ROOM):
        return []
    general = [_entry("personnes", "personnes", "", quantity=str(known.get("guests", 0)))]
    general += [
        _entry(
            "espace",
            r["key"],
            r["label"],
            quantity=str(r["guests"]),
            **{
                name: r[name]
                for name in ("space_id", "layout", "starts_at", "ends_at", "held_from", "held_to")
            },
        )
        for r in known.get("slots", ())
    ]
    kinds = (Kind.STAFF, Kind.NOTE, Kind.STEP)
    return [*written[Kind.ALLERGY], *general, *own, *(e for kind in kinds for e in written[kind])]


def changes(before, after) -> list[dict]:
    """Ce qui a été ajouté, retiré ou changé d'une version à l'autre."""
    old, new = ({(e["kind"], e["key"]): e for e in rows} for rows in (before, after))
    found = [
        {
            "change": "changee" if key in old else "ajoutee",
            "before": old.get(key),
            "after": entry,
        }
        for key, entry in new.items()
        if old.get(key) != entry
    ]
    return found + [
        {"change": "retiree", "before": entry, "after": None}
        for key, entry in old.items()
        if key not in new
    ]


def _items(sheet) -> list:
    return list(sheet.items.order_by("position")) if sheet else []


def _parts(known, items, zone) -> dict:
    return {team: part(known, items, zone, team) for team in TEAMS}


def current(booking) -> Sheet | None:
    return booking.sheets.filter(status=Status.PUBLISHED).select_related("published_by").first()


def draft_of(booking) -> Sheet | None:
    return booking.sheets.filter(status=Status.DRAFT).first()


def stale(sheet, booking) -> bool:
    """Le dossier a changé depuis la diffusion."""
    return booking.status in PUBLISHABLE and sheet.facts != facts(booking)


# Lecture.


def reading(booking) -> dict:
    """Par équipe : la version à confirmer et les lectures déjà faites.

    Une version qui ne change rien pour une équipe garde ses confirmations.
    """
    sheets = booking.sheets.exclude(status=Status.DRAFT).order_by("number")
    needed = {team: sheet.number for sheet in sheets for team in sheet.teams}
    found = {team: {"number": needed.get(team), "acks": []} for team in TEAMS}
    rows = SheetAck.objects.filter(sheet__booking=booking).select_related("sheet", "read_by")
    for ack in rows.order_by("created_at"):
        number = needed.get(ack.team)
        if number is not None and ack.sheet.number >= number:
            found[ack.team]["acks"].append(ack)
    return found


def _known_by(booking, team, number) -> Sheet | None:
    """Dernière version que l'équipe a confirmée avant celle-ci : elle n'a pas vu les autres."""
    read = booking.sheets.filter(number__lt=number, acks__team=team)
    return read.order_by("-number").first()


def view(booking, *, user_id, sees_all) -> dict:
    """Les parties que cette personne lit ; toutes pour qui prépare ou conduit l'événement."""
    zone, sheet = common.zone(booking.establishment_id), current(booking)
    mine = teams_of(booking.establishment_id, user_id)
    result = {"sheet": sheet, "stale": False, "mine": mine, "parts": []}
    if sheet is None:
        return result
    people, read = members(booking.establishment_id), reading(booking)
    done = {row.key: row for row in booking.steps_done.select_related("done_by")}
    items = _items(sheet)
    for team in TEAMS:
        if not sees_all and team not in mine:
            continue
        entries = part(sheet.facts, items, zone, team)
        number = read[team]["number"]
        # Une partie vidée se dit encore, le temps que l'équipe en confirme la lecture.
        if number is None or (not entries and read[team]["acks"]):
            continue
        before = _known_by(booking, team, number)
        differences = (
            changes(part(before.facts, _items(before), zone, team), entries) if before else []
        )
        for entry in entries:
            entry["done"] = done.get(UUID(entry["key"])) if entry["kind"] == Kind.STEP else None
        result["parts"].append(
            {
                "team": team,
                "entries": entries,
                "changes": differences,
                "number": number,
                "members": people[team],
                "acks": read[team]["acks"],
            }
        )
    result["stale"] = stale(sheet, booking)
    return result


def staff(establishment_id, team, first, last) -> list[SheetItem]:
    """Service offert aux ressources humaines : personnel demandé à cette équipe, par les fiches
    diffusées, entre ces deux jours."""
    start = common.aware(establishment_id, datetime.datetime.combine(first, datetime.time()))
    end = common.aware(establishment_id, datetime.datetime.combine(last + DAY, datetime.time()))
    rows = SheetItem.objects.filter(
        kind=Kind.STAFF,
        team=team,
        sheet__status=Status.PUBLISHED,
        sheet__booking__establishment=establishment_id,
        sheet__booking__status__in=PUBLISHABLE,
        starts_at__gte=start,
        starts_at__lt=end,
    )
    return list(rows.select_related("sheet__booking").order_by("starts_at", "position"))


def can_prepare(booking) -> bool:
    return booking.status in WRITABLE and deposits.contract(booking) is not None


def allergy_days(establishment_id) -> int:
    return parameters.get(ALLERGY_DAYS, establishment_id)


def draft_view(booking) -> dict | None:
    """Brouillon : ce que le dossier donne aujourd'hui, et les équipes que la diffusion touche."""
    draft = draft_of(booking)
    if draft is None:
        return None
    known, items = facts(booking), _items(draft)
    return {
        "sheet": draft,
        "items": items,
        "facts": _parts(known, [], common.zone(booking.establishment_id)),
        "teams": _concerned(booking, known, items),
    }


def _concerned(booking, known, items) -> list[str]:
    zone, sheet = common.zone(booking.establishment_id), current(booking)
    before = _parts(sheet.facts, _items(sheet), zone) if sheet else dict.fromkeys(TEAMS, [])
    after = _parts(known, items, zone)
    return [team for team in TEAMS if before[team] != after[team]]


def waiting(booking) -> list[str]:
    """Équipes qui n'ont pas encore confirmé."""
    return [t for t, r in reading(booking).items() if r["number"] is not None and not r["acks"]]


def listing(establishment_id, *, user_id, sees_all) -> list[dict]:
    """Événements vendus à venir ou du moment. Une équipe n'y voit que ce qui la regarde."""
    today = quotes.today(establishment_id)
    rows = Booking.objects.filter(
        establishment_id=establishment_id,
        status__in=PUBLISHABLE,
        ends_on__gte=today - datetime.timedelta(days=1),
    )
    mine, found = teams_of(establishment_id, user_id), []
    for booking in rows.prefetch_related("slots__space").order_by("starts_on", "number"):
        sheet, late = current(booking), waiting(booking)
        concerned = {t for t, r in reading(booking).items() if r["number"] is not None} & mine
        if not sees_all and not concerned:
            continue
        found.append(
            {
                "booking": booking,
                "number": sheet.number if sheet else None,
                "has_draft": sees_all and draft_of(booking) is not None,
                "stale": sheet is not None and stale(sheet, booking),
                "waiting": late if sees_all else [],
                "to_read": [team for team in late if team in mine],
            }
        )
    return found


# Préparation.


def _locked(booking_id) -> Booking:
    booking = common.locked(Booking, booking_id)
    if booking.status not in WRITABLE:
        raise common.closed(booking)
    return booking


def _draft(booking, expected_version) -> Sheet:
    draft = draft_of(booking)
    if draft is None:
        raise Refused(
            "Cette fiche n'a pas de brouillon : ouvrez-en un.", code="FICHE_SANS_BROUILLON"
        )
    return common.locked(Sheet, draft.pk, expected_version)


def create(booking_id, *, user_id=None) -> Sheet:
    """Première fiche, proposée depuis le devis accepté ; ensuite, la version suivante."""
    with transaction.atomic():
        booking = _locked(booking_id)
        if deposits.contract(booking) is None:
            raise Refused(
                "La fiche se construit depuis le devis accepté : il n'y en a pas encore.",
                code="DEVIS_NON_ACCEPTE",
            )
        if draft_of(booking) is not None:
            raise Refused("Un brouillon est déjà ouvert.", code="BROUILLON_EXISTANT")
        last = current(booking)
        sheet = Sheet.objects.create(
            booking=booking, number=last.number + 1 if last else 1, created_by_id=user_id
        )
        if last:
            rows = [
                {
                    name: getattr(item, name)
                    for name in ("key", "kind", "team", "starts_at", "ends_at", "label", "guests")
                }
                for item in _items(last)
                if item.label
            ]
        else:
            rows = _proposed(booking)
        _write(sheet, rows)
        common.changed()
    return sheet


def _proposed(booking) -> list[dict]:
    """Déroulé de départ, tiré des créneaux ; tout s'y corrige."""
    rows, several = [], booking.slots.count() > 1
    for slot in booking.slots.select_related("space").order_by("starts_at"):
        held_from, held_to = occupancy.of_slot(slot)
        where = f" – {slot.space.name}" if several else ""
        steps = [
            (held_from, Team.ROOM, "Montage", held_from < slot.starts_at),
            (slot.starts_at, "", "Accueil des convives", True),
            (slot.ends_at, "", "Fin de l'événement", True),
            (slot.ends_at, Team.ROOM, "Démontage", held_to > slot.ends_at),
        ]
        rows += [
            {
                "key": uuid4(),
                "kind": Kind.STEP,
                "team": team,
                "starts_at": moment,
                "label": label + where,
                "guests": None,
            }
            for moment, team, label, useful in steps
            if useful
        ]
    return sorted(rows, key=lambda r: r["starts_at"])


def _write(sheet, rows) -> None:
    sheet.items.all().delete()
    for position, row in enumerate(rows, start=1):
        SheetItem.objects.create(sheet=sheet, position=position, **row)


def _clean(booking, rows, known) -> list[dict]:
    first = common.aware(
        booking.establishment_id, datetime.datetime.combine(booking.starts_on, datetime.time())
    )
    last = common.aware(
        booking.establishment_id, datetime.datetime.combine(booking.ends_on, datetime.time())
    )
    found, used = [], set()
    for row in rows:
        kind, key = row["kind"], row.get("key")
        label = common.needed(row.get("label"), "Une ligne n'a pas de texte.", "TEXTE_OBLIGATOIRE")
        starts_at, ends_at, guests, team = None, None, None, row.get("team") or ""
        if kind in (Kind.STEP, Kind.STAFF):
            if row.get("starts_at") is None:
                raise Refused(f"« {label} » : donnez une heure.", code="HEURE_OBLIGATOIRE")
            starts_at = common.aware(booking.establishment_id, row["starts_at"])
            if not first - MARGIN <= starts_at <= last + MARGIN:
                raise Refused(
                    f"« {label} » est à plus d'une semaine de l'événement.",
                    code="HEURE_HORS_EVENEMENT",
                )
        if kind == Kind.STAFF:
            guests, ends_at = row.get("guests"), row.get("ends_at")
            ends_at = ends_at and common.aware(booking.establishment_id, ends_at)
            if not (guests and team and ends_at):
                raise Refused(
                    f"« {label} » : donnez le nombre de personnes, leur équipe et l'heure de fin.",
                    code="PERSONNEL_INCOMPLET",
                )
            if not starts_at < ends_at <= starts_at + DAY:
                raise Refused(
                    f"« {label} » : la fin suit le début, dans les 24 heures.",
                    code="PERSONNEL_INCOMPLET",
                )
        elif kind == Kind.ALLERGY:
            guests, team = row.get("guests"), ""
            if not guests:
                raise Refused(
                    f"« {label} » : dites combien de personnes sont concernées.",
                    code="PERSONNES_OBLIGATOIRES",
                )
        if key not in known or key in used:
            key = uuid4()
        used.add(key)
        found.append(
            {
                "key": key,
                "kind": kind,
                "team": team,
                "starts_at": starts_at,
                "ends_at": ends_at,
                "label": label,
                "guests": guests,
            }
        )
    return found


def save(booking_id, *, expected_version, items) -> Sheet:
    with transaction.atomic():
        booking = _locked(booking_id)
        sheet = _draft(booking, expected_version)
        known = set(
            SheetItem.objects.filter(sheet__booking=booking, sheet__number__gte=sheet.number - 1)
            .values_list("key", flat=True)
            .distinct()
        )
        _write(sheet, _clean(booking, items, known))
        sheet.version += 1
        sheet.save()
        common.changed()
    return sheet


def discard(booking_id, *, expected_version) -> None:
    with transaction.atomic():
        _draft(_locked(booking_id), expected_version).delete()
        common.changed()


def publish(booking_id, *, expected_version, user_id=None) -> Sheet:
    """Fige la version et prévient les équipes dont la partie change."""
    with transaction.atomic():
        booking = _locked(booking_id)
        if booking.status not in PUBLISHABLE:
            raise Refused(
                "La fiche se diffuse une fois l'événement confirmé.", code="FICHE_NON_DIFFUSABLE"
            )
        sheet = _draft(booking, expected_version)
        known, items = facts(booking), _items(sheet)
        teams = _concerned(booking, known, items)
        if not teams:
            raise Refused("Rien n'a changé depuis la dernière version.", code="FICHE_INCHANGEE")
        booking.sheets.filter(status=Status.PUBLISHED).update(
            status=Status.REPLACED, updated_at=timezone.now()
        )
        sheet.status, sheet.facts, sheet.teams = Status.PUBLISHED, known, teams
        sheet.published_at, sheet.published_by_id = timezone.now(), user_id
        sheet.version += 1
        sheet.save()
        # Ni consigne ni allergie dans le journal, plus largement lu.
        audit.record("event_sheet.publish", booking, after={"number": sheet.number, "teams": teams})
        _tell_teams(booking, teams, "events.sheet_published", but=user_id, version=sheet.number)
        outcome.publish("sheet_published", booking, sheet=sheet.number, teams=teams)
        common.changed()
    return sheet


def _tell_teams(booking, teams, kind, *, but=None, **params) -> None:
    found = members(booking.establishment_id)
    allowed = {u.pk for u in readers(booking.establishment_id)}
    for user_id in {u.pk for team in teams for u in found[team]} & allowed - {but}:
        common.tell(user_id, kind, number=booking.number, title=booking.title, **params)


def follow_booking(booking) -> None:
    """Le dossier vient de changer : l'auteur de la fiche l'apprend, une fois par version."""
    sheet = current(booking)
    if sheet is None or sheet.stale_told or not stale(sheet, booking):
        return
    Sheet.objects.filter(pk=sheet.pk).update(stale_told=True)
    for user_id in {sheet.published_by_id, booking.owner_id} - {None}:
        common.tell(user_id, "events.sheet_outdated", number=booking.number, title=booking.title)


def called_off(booking) -> None:
    """Événement annulé : les équipes qui ont une fiche l'apprennent aussitôt."""
    draft = draft_of(booking)
    if draft is not None:
        draft.delete()
    if current(booking) is not None:
        teams = [team for team, row in reading(booking).items() if row["number"] is not None]
        _tell_teams(booking, teams, "events.sheet_cancelled")


# Lecture confirmée, étapes faites.


def _published(booking_id) -> tuple[Booking, Sheet]:
    booking = common.locked(Booking, booking_id)
    if booking.status not in PUBLISHABLE:
        raise Refused("Cet événement n'est plus en préparation.", code="FICHE_FERMEE")
    sheet = current(booking)
    if sheet is None:
        raise Refused("La fiche n'est pas encore diffusée.", code="FICHE_ABSENTE")
    return booking, sheet


def acknowledge(booking_id, *, number, team, user_id) -> None:
    """La personne confirme avoir lu la version qu'elle a sous les yeux."""
    with transaction.atomic():
        booking, sheet = _published(booking_id)
        if team not in teams_of(booking.establishment_id, user_id):
            raise Refused(
                "Seule une personne de l'équipe confirme sa lecture.", code="EQUIPE_ETRANGERE"
            )
        if number != sheet.number:
            raise Refused(
                f"La version {sheet.number} vient de sortir : relisez la fiche.",
                code="FICHE_CHANGEE",
            )
        SheetAck.objects.get_or_create(sheet=sheet, team=team, read_by_id=user_id)
        common.changed()


def mark(booking_id, *, key, done, user_id, sees_all) -> None:
    """Étape faite, ou décochée. Une équipe ne touche que les siennes et les communes."""
    with transaction.atomic():
        booking, sheet = _published(booking_id)
        item = sheet.items.filter(key=key, kind=Kind.STEP).first()
        if item is None:
            raise Refused("Cette étape n'est plus sur la fiche.", code="FICHE_CHANGEE")
        mine = teams_of(booking.establishment_id, user_id)
        if not sees_all and (not mine or (item.team and item.team not in mine)):
            raise Refused("Cette étape est à une autre équipe.", code="EQUIPE_ETRANGERE")
        if done:
            StepDone.objects.get_or_create(
                booking=booking, key=key, defaults={"done_by_id": user_id}
            )
        else:
            StepDone.objects.filter(booking=booking, key=key).delete()
        common.changed()


# Effacement.


def _erase(items) -> int:
    return items.exclude(label="").update(label="", updated_at=timezone.now())


def forget_allergies() -> int:
    """Une allergie est une donnée de santé : son texte part après le délai réglé (16.5)."""
    count = 0
    for place in Establishment.objects.all():
        limit = quotes.today(place.pk) - datetime.timedelta(days=allergy_days(place.pk))
        count += _erase(
            SheetItem.objects.filter(
                kind=Kind.ALLERGY,
                sheet__booking__establishment=place,
                sheet__booking__ends_on__lt=limit,
            )
        )
    return count


def forget(customer) -> None:
    """Anonymisation : une consigne peut nommer quelqu'un ; tous les textes libres s'effacent."""
    _erase(SheetItem.objects.filter(sheet__booking__customer=customer))

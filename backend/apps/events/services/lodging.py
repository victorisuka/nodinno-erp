"""Contingent de chambres d'un événement (10.3, écran E206 ; décision 0089).

Le dossier demande, l'hôtel décide. La demande part après la confirmation : si l'hôtel ne peut
pas tout accorder, l'événement reste confirmé et son responsable l'apprend. Aucune réservation
n'est lue ni modifiée ici : tout passe par le service de l'hôtel.
"""

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import approvals, audit, modules

from ..models import Booking, LineFamily, Lodging, LodgingLine
from . import common, deposits, slots

PMS = "pms"
Status = Lodging.Status
ASKABLE = (Booking.Status.CONFIRMED, Booking.Status.RUNNING)
FIXED = ("room_type_ref", "plan_ref", "arrival", "departure", "adults", "price")


def holder(booking_id) -> str:
    return f"events:{booking_id}"


def available(establishment_id) -> bool:
    state = modules.situation().state(establishment_id, PMS)
    return state == modules.State.ACTIVE


def _hotel(establishment_id):
    """Le service de l'hôtel ; sans lui, l'hébergement reste une ligne du devis (section 11)."""
    if not available(establishment_id):
        raise Refused(
            "L'hébergement n'est pas actif ici : les chambres restent sur le devis seulement.",
            code="HEBERGEMENT_INACTIF",
        )
    from apps.pms.services import allotments

    return allotments


def of(booking) -> Lodging | None:
    return Lodging.objects.filter(booking=booking).first()


def lines_of(lodging) -> list[LodgingLine]:
    return list(lodging.lines.order_by("position"))


# Lecture.


def announced(booking) -> list[dict]:
    """Ce que la fiche dit à l'hébergement : les chambres accordées et non rendues."""
    rows = LodgingLine.objects.filter(lodging__booking=booking).order_by("position")
    return [
        {
            "key": str(row.pk),
            "label": row.room_type_name,
            "rooms": row.granted - row.released,
            "arrival": row.arrival.isoformat(),
            "departure": row.departure.isoformat(),
        }
        for row in rows
        if row.granted > row.released
    ]


def view(booking) -> dict:
    """E206 : demandé, accordé, pris, restant."""
    place, lodging, quote = booking.establishment_id, of(booking), deposits.contract(booking)
    open_, quoted = available(place), []
    if quote is None:
        quote = booking.quotes.order_by("-number").first()
    if quote is not None:
        quoted = list(quote.lines.filter(family=LineFamily.LODGING).order_by("position"))
    found = {
        "available": open_,
        "currency": approvals.currency_of(place),
        "lodging": lodging,
        "lines": lines_of(lodging) if lodging else [],
        "quoted": quoted,
        "types": [],
        "plans": [],
        "groups": [],
        "situation": [],
        "unnamed": 0,
    }
    if open_:
        hotel = _hotel(place)
        found.update(hotel.choices(place))
        state = hotel.situation(holder(booking.pk))
        found.update(groups=state["groups"], situation=state["lines"], unnamed=state["unnamed"])
    return found


# Demande.


def _checked(booking, hotel, rows) -> list[dict]:
    offered = hotel.choices(booking.establishment_id)
    types = {t.pk: t for t in offered["types"]}
    plans = {p.pk: p for p in offered["plans"]}
    currency = approvals.currency_of(booking.establishment_id)
    seen, found = set(), []
    for row in rows:
        room_type, plan = types.get(row["room_type_id"]), plans.get(row["plan_id"])
        if room_type is None:
            raise Refused("Type de chambre inconnu ou archivé.", code="TYPE_INCONNU")
        if plan is None:
            raise Refused("Plan tarifaire inconnu ou archivé.", code="PLAN_INCONNU")
        if row["departure"] <= row["arrival"]:
            raise Refused("Au moins une nuit : le départ suit l'arrivée.", code="DATES_INVALIDES")
        if row["departure"] < booking.starts_on or row["arrival"] > booking.ends_on:
            raise Refused(
                "Ces nuits ne touchent pas les dates de l'événement.", code="DATES_INVALIDES"
            )
        if row["adults"] > room_type.max_adults:
            raise Refused(
                f"Le type {room_type.name} reçoit au plus {room_type.max_adults} adulte(s).",
                code="CAPACITE_DEPASSEE",
            )
        key = (room_type.pk, row["arrival"], row["departure"])
        if key in seen:
            raise Refused(
                "Deux lignes ont le même type et les mêmes dates : réunissez-les.",
                code="LIGNE_EN_DOUBLE",
            )
        seen.add(key)
        found.append(
            {
                "room_type_ref": room_type.pk,
                "room_type_name": room_type.name[:100],
                "plan_ref": plan.pk,
                "plan_name": plan.name[:100],
                "arrival": row["arrival"],
                "departure": row["departure"],
                "rooms": row["rooms"],
                "adults": row["adults"],
                "price": row["price"],
                "currency": currency,
            }
        )
    return found


def _facts(lodging) -> dict:
    return {
        "billing": str(lodging.billing),
        "release_on": str(lodging.release_on),
        "lines": [
            f"{r.rooms} × {r.room_type_name} {r.arrival}/{r.departure} {r.price} {r.currency}"
            for r in lines_of(lodging)
        ],
    }


def save(booking_id, *, expected_version, billing, release_on, lines) -> Lodging:
    """Prépare la demande. Une ligne déjà accordée ne fait plus qu'augmenter : le reste se
    règle avec la réception, sur le groupe."""
    with transaction.atomic():
        booking = common.locked(Booking, booking_id)
        if booking.status not in (*slots.EDITABLE, Booking.Status.RUNNING):
            raise common.closed(booking)
        hotel = _hotel(booking.establishment_id)
        lodging = Lodging.objects.select_for_update().filter(booking=booking).first()
        if (lodging.version if lodging else None) != expected_version:
            raise common.VersionConflict
        rows = _checked(booking, hotel, lines)
        if not rows:
            raise Refused("Demandez au moins une chambre.", code="LIGNE_OBLIGATOIRE")
        before = _facts(lodging) if lodging else None
        old = lines_of(lodging) if lodging else []
        begun = any(row.granted for row in old)
        if lodging is None or release_on != lodging.release_on:
            hotel.check_release(booking.establishment_id, release_on, [r["arrival"] for r in rows])
        elif release_on > min(r["arrival"] for r in rows):
            raise Refused(
                "La date de libération est au plus tard le jour de la première arrivée.",
                code="LIBERATION_INVALIDE",
            )
        if begun and billing != lodging.billing:
            raise Refused(
                "Des chambres sont déjà accordées : leur facturation se change avec la réception.",
                code="CONTINGENT_ACCORDE",
            )
        if begun and release_on != lodging.release_on:
            hotel.postpone(holder(booking.pk), release_on)
        if lodging is None:
            lodging = Lodging(booking=booking, version=0)
        lodging.billing, lodging.release_on = billing, release_on
        lodging.version += 1
        lodging.save()
        _write(lodging, old, rows)
        if begun:
            _settle(lodging)
        audit.record("event_lodging.save", booking, before=before, after=_facts(lodging))
        common.changed()
    return lodging


def _write(lodging, old, rows) -> None:
    known = {(r.room_type_ref, r.arrival, r.departure): r for r in old}
    kept = []
    for position, row in enumerate(rows, start=1):
        line = known.get((row["room_type_ref"], row["arrival"], row["departure"]))
        line = line or LodgingLine(lodging=lodging)
        if line.granted and (
            row["rooms"] < line.granted or any(row[f] != getattr(line, f) for f in FIXED)
        ):
            raise _granted(line)
        if line.rooms != row["rooms"]:
            line.reason = ""
        for name, value in {**row, "position": position}.items():
            setattr(line, name, value)
        line.save()
        kept.append(line.pk)
    for line in old:
        if line.pk not in kept:
            if line.granted:
                raise _granted(line)
            line.delete()


def _granted(line) -> Refused:
    return Refused(
        f"L'hôtel a déjà accordé {line.granted} chambre(s) {line.room_type_name} : cette ligne"
        " ne peut qu'augmenter. Le reste se règle avec la réception.",
        code="CONTINGENT_ACCORDE",
    )


def _settle(lodging) -> None:
    """Statut tiré des lignes ; une demande augmentée redevient incomplète."""
    rows = lines_of(lodging)
    granted = sum(r.granted for r in rows)
    if granted == sum(r.rooms for r in rows):
        lodging.status = Status.GRANTED
    else:
        lodging.status = Status.PARTIAL if granted else Status.REFUSED
    lodging.save(update_fields=["status", "updated_at"])


def ask(booking_id, *, expected_version=None) -> Lodging:
    """Demande à l'hôtel ce qui n'est pas encore accordé. Rejouable : rien n'est pris deux fois."""
    from . import sheets

    with transaction.atomic():
        booking = common.locked(Booking, booking_id)
        if booking.status not in ASKABLE:
            raise Refused(
                "Les chambres se demandent quand l'événement est confirmé.", code="NON_VENDU"
            )
        lodging = Lodging.objects.select_for_update().filter(booking=booking).first()
        if lodging is None:
            raise Refused("Dites d'abord combien de chambres.", code="LIGNE_OBLIGATOIRE")
        if expected_version is not None and lodging.version != expected_version:
            raise common.VersionConflict
        missing = [row for row in lines_of(lodging) if row.granted < row.rooms]
        if not missing:
            return lodging
        lodging.answer = _submit(booking, lodging, missing)[:500]
        lodging.asked_at = timezone.now()
        lodging.version += 1
        lodging.save()
        _settle(lodging)
        audit.record(
            "event_lodging.ask",
            booking,
            after={
                "status": str(lodging.status),
                "granted": sum(r.granted for r in lines_of(lodging)),
                "asked": sum(r.rooms for r in lines_of(lodging)),
            },
        )
        sheets.follow_booking(booking)
        common.changed()
    return lodging


def _submit(booking, lodging, missing) -> str:
    """Envoie la demande et range la réponse sur les lignes ; renvoie le refus global."""
    try:
        with transaction.atomic():
            answers = _hotel(booking.establishment_id).request(
                establishment_id=booking.establishment_id,
                holder=holder(booking.pk),
                name=f"{booking.title} ({booking.number})",
                leader_id=booking.customer_id,
                billing=lodging.billing,
                release_on=lodging.release_on,
                lines=[
                    {
                        "room_type_id": row.room_type_ref,
                        "plan_id": row.plan_ref,
                        "arrival": row.arrival,
                        "departure": row.departure,
                        "rooms": row.rooms - row.granted,
                        "adults": row.adults,
                        "price": row.price,
                    }
                    for row in missing
                ],
            )
    except Refused as error:
        return str(error.detail)
    for row, answer in zip(missing, answers, strict=True):
        row.granted += answer["granted"]
        row.reason = answer["reason"][:300]
        row.save(update_fields=["granted", "reason", "updated_at"])
    return ""


def release(booking_id, *, expected_version) -> int:
    """Rend tout de suite à l'hôtel les chambres sans nom."""
    with transaction.atomic():
        booking = common.locked(Booking, booking_id)
        lodging = Lodging.objects.select_for_update().filter(booking=booking).first()
        if lodging is None:
            raise Refused("Ce dossier n'a pas de chambres.", code="LIGNE_OBLIGATOIRE")
        if lodging.version != expected_version:
            raise common.VersionConflict
        count = _hotel(booking.establishment_id).release(
            holder(booking.pk), reason=f"Chambres rendues par le dossier {booking.number}"
        )
        if not count:
            raise Refused("Aucune chambre sans nom à rendre.", code="RIEN_A_RENDRE")
        lodging.version += 1
        lodging.save(update_fields=["version", "updated_at"])
        audit.record("event_lodging.release", booking, after={"rooms": count})
        common.changed()
    return count


# Suites des faits du dossier et de l'hôtel.


def on_confirmed(event) -> None:
    booking = Booking.objects.filter(pk=event.payload["booking_id"]).first()
    if booking is None or booking.status not in ASKABLE:
        return
    lodging = of(booking)
    if lodging is None or lodging.asked_at is not None:
        return
    lodging = ask(booking.pk)
    if lodging.status != Status.GRANTED:
        rows = lines_of(lodging)
        common.tell(
            booking.owner_id,
            "events.lodging_short",
            number=booking.number,
            title=booking.title,
            granted=sum(r.granted for r in rows),
            asked=sum(r.rooms for r in rows),
        )


def on_cancelled(event) -> None:
    """L'événement annulé rend toutes ses chambres à venir ; sa pénalité est celle du contrat."""
    booking = Booking.objects.filter(pk=event.payload["booking_id"]).first()
    if (
        booking is None
        or not LodgingLine.objects.filter(lodging__booking=booking, granted__gt=0).exists()
    ):
        return
    from apps.pms.services import allotments

    allotments.release(
        holder(booking.pk), reason=f"Événement {booking.number} annulé", everything=True
    )


def on_released(event) -> None:
    """L'hôtel a remis des chambres en vente : le dossier et sa fiche en tiennent compte."""
    from . import sheets

    data = event.payload
    module, _, booking_id = data["holder"].partition(":")
    if module != "events":
        return
    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(pk=booking_id).first()
        if booking is None or str(booking.establishment_id) != data["establishment_id"]:
            return
        for freed in data["lines"]:
            row = (
                LodgingLine.objects.select_for_update()
                .filter(
                    lodging__booking=booking,
                    room_type_ref=freed["room_type_id"],
                    arrival=freed["arrival"],
                    departure=freed["departure"],
                )
                .first()
            )
            if row is not None:  # Sinon, la réception avait changé ses dates ou son type.
                row.released = min(row.granted, row.released + freed["rooms"])
                row.save(update_fields=["released", "updated_at"])
        if booking.status in ASKABLE:
            sheets.follow_booking(booking)
        if data["automatic"]:
            common.tell(
                booking.owner_id,
                "events.lodging_released",
                number=booking.number,
                title=booking.title,
                rooms=data["rooms"],
            )
        common.changed()

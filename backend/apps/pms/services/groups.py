"""Réservations de groupe (spécifications du PMS, 6.8 ; écran E69 ; lot P-L9).

Un groupe se crée d'un bloc : toutes les chambres sont réservées, ou aucune. Chaque chambre
reste une réservation ordinaire : l'annuler ne touche ni les autres ni le responsable
(RG-RES-07), et la pénalité suit la règle de son plan.
"""

import hashlib

from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, sequences
from apps.socle.services import customers

from ..models import Reservation, ReservationGroup, Room
from . import availability, credit, reservations, rooms

MAX_ROOMS = 100
Status = Reservation.Status


def _book(group, lines, *, key, **options) -> list[Reservation]:
    """Une réservation par chambre, au nom du responsable ; à appeler dans une transaction."""
    made = []
    # Toujours dans le même ordre de types : deux groupes ne se bloquent pas l'un l'autre.
    for line in sorted(lines, key=lambda row: str(row["room_type_id"])):
        for _ in range(int(line["rooms"])):
            reservation, _new = reservations.create(
                establishment_id=group.establishment_id,
                customer_id=group.leader_id,
                room_type_id=line["room_type_id"],
                plan_id=line["plan_id"],
                adults=line["adults"],
                children_ages=line.get("children_ages") or (),
                idempotency_key=f"{key}:{len(made) + 1}",
                group=group,
                **options,
            )
            made.append(reservation)
    return made


def create(
    *,
    establishment_id,
    name,
    leader_id,
    source_id,
    arrival,
    departure,
    lines,
    idempotency_key,
    billing=ReservationGroup.Billing.LEADER,
    agent_id=None,
    external_reference="",
    option_expires_at=None,
    notes="",
    override_reason="",
    may_override=False,
    may_overbook=False,
    accept_over_limit=False,
    may_exceed=False,
) -> tuple[ReservationGroup, bool]:
    """`lines` : [{room_type_id, plan_id, rooms, adults, children_ages}], mêmes dates."""
    key = reservations.require_key(idempotency_key)
    existing = ReservationGroup.objects.filter(idempotency_key=key).first()
    if existing:
        return existing, False
    name = (name or "").strip()
    if not name:
        raise Refused("Donnez un nom au groupe.")
    count = sum(int(line["rooms"]) for line in lines)
    if not 1 <= count <= MAX_ROOMS:
        raise Refused(f"Un groupe compte de 1 à {MAX_ROOMS} chambres.", code="GROUPE_INVALIDE")
    leader = reservations.active_customer(leader_id)
    try:
        with transaction.atomic():
            number, _value, _period = sequences.take(establishment_id, "reservation_group")
            group = ReservationGroup.objects.create(
                establishment_id=establishment_id,
                number=number,
                name=name[:150],
                leader=leader,
                billing=billing,
                notes=notes,
                idempotency_key=key,
            )
            made = _book(
                group,
                lines,
                key=f"groupe:{group.pk}",
                source_id=source_id,
                agent_id=agent_id,
                external_reference=external_reference,
                arrival=arrival,
                departure=departure,
                option_expires_at=option_expires_at,
                override_reason=override_reason,
                may_override=may_override,
                may_overbook=may_overbook,
            )
            # Le plafond se contrôle une fois, sur le total du groupe.
            credit.check(
                credit.debtor(made[0]),
                target=group,
                extra=sum(r.total for r in made),
                currency=made[0].currency,
                accept=accept_over_limit,
                may_exceed=may_exceed,
                reason=override_reason,
            )
            audit.record(
                "group.create",
                group,
                after={"number": number, "name": name, "rooms": count, "billing": billing},
            )
    except IntegrityError:
        existing = ReservationGroup.objects.filter(idempotency_key=key).first()
        if existing is None:
            raise
        return existing, False
    return group, True


def awaits(group) -> bool:
    """Une chambre ajoutée avant la date de libération attend son nom, comme les autres."""
    if group.release_on is None:
        return False
    return rooms.clock_day(group.establishment_id) < group.release_on


def _shared_option(members):
    """Un groupe encore en option le reste : ses nouvelles chambres suivent son échéance."""
    if any(r.status != Status.OPTION for r in members):
        return None
    return min(r.option_expires_at for r in members)


def _current(group) -> list[Reservation]:
    """Chambres en cours du groupe ; sans elles, il est terminé."""
    members = list(
        group.reservations.filter(
            status__in=[Status.OPTION, Status.CONFIRMED, Status.CHECKED_IN]
        ).order_by("created_at", "number")
    )
    if not members:
        raise Refused(
            "Ce groupe n'a plus de chambre en cours : créez un nouveau groupe.",
            code="GROUPE_TERMINE",
        )
    return members


def _check_credit(group, members, added, *, accept, may_exceed, reason) -> None:
    """L'encours ignore les réservations à venir : on compte aussi celles du groupe, sinon
    des ajouts successifs passeraient sous le plafond."""
    payer = credit.debtor(added)
    expected = [r for r in members if r.status != Status.CHECKED_IN]
    credit.check(
        payer,
        target=group,
        extra=sum(r.total for r in expected if credit.debtor(r).pk == payer.pk),
        currency=added.currency,
        accept=accept,
        may_exceed=may_exceed,
        reason=reason,
    )


def add_rooms(
    group_id,
    *,
    arrival,
    departure,
    lines,
    idempotency_key,
    override_reason="",
    may_override=False,
    may_overbook=False,
    accept_over_limit=False,
    may_exceed=False,
) -> tuple[ReservationGroup, bool]:
    """Ajoute des chambres, toutes ou aucune, avec la source et l'apporteur du groupe."""
    digest = hashlib.sha256(reservations.require_key(idempotency_key).encode()).hexdigest()[:32]
    key = f"ajout:{group_id}:{digest}"
    with transaction.atomic():
        # Deux ajouts au même groupe passent l'un après l'autre.
        group = ReservationGroup.objects.select_for_update().get(pk=group_id)
        if Reservation.objects.filter(idempotency_key=f"{key}:1").exists():
            return group, False
        members = _current(group)
        count = sum(int(line["rooms"]) for line in lines)
        if count < 1 or len(members) + count > MAX_ROOMS:
            raise Refused(f"Un groupe compte de 1 à {MAX_ROOMS} chambres.", code="GROUPE_INVALIDE")
        first = members[0]
        made = _book(
            group,
            lines,
            key=key,
            source_id=first.source_id,
            agent_id=first.agent_id,
            external_reference=first.external_reference,
            arrival=arrival,
            departure=departure,
            option_expires_at=_shared_option(members),
            awaiting_name=awaits(group),
            override_reason=override_reason,
            may_override=may_override,
            may_overbook=may_overbook,
        )
        _check_credit(
            group,
            members + made,
            made[0],
            accept=accept_over_limit,
            may_exceed=may_exceed,
            reason=override_reason,
        )
        audit.record(
            "group.add_rooms",
            group,
            before={"rooms": len(members)},
            after={
                "rooms": len(members) + count,
                "arrival": str(arrival),
                "departure": str(departure),
            },
        )
    return group, True


def attach(
    group_id, reservation_id, *, accept_over_limit=False, may_exceed=False, override_reason=""
) -> ReservationGroup:
    """Rattache une réservation déjà faite : son prix, son occupant et sa source restent ; la
    facturation devient celle du groupe."""
    with transaction.atomic():
        group = ReservationGroup.objects.select_for_update().get(pk=group_id)
        reservation = Reservation.objects.select_for_update(of=("self",)).get(
            pk=reservation_id, establishment_id=group.establishment_id
        )
        if reservation.group_id == group.pk:
            return group  # Double envoi.
        if reservation.group_id:
            raise Refused(
                f"{reservation.number} est déjà dans le groupe {reservation.group.number} : "
                "retirez-la d'abord de ce groupe.",
                code="DEJA_EN_GROUPE",
            )
        members = _current(group)
        if len(members) >= MAX_ROOMS:
            raise Refused(f"Un groupe compte de 1 à {MAX_ROOMS} chambres.", code="GROUPE_INVALIDE")
        if reservation.currency != members[0].currency:
            raise Refused(
                f"Cette réservation est en {reservation.currency}, le groupe en "
                f"{members[0].currency}.",
                code="DEVISE_DIFFERENTE",
            )
        reservation = reservations.set_group(reservation.pk, group)
        if group.billing != ReservationGroup.Billing.OCCUPANT:  # Sinon, le payeur ne change pas.
            _check_credit(
                group,
                [*members, reservation],
                reservation,
                accept=accept_over_limit,
                may_exceed=may_exceed,
                reason=override_reason,
            )
        audit.record("group.attach", group, after={"reservation": reservation.number})
    return group


def detach(
    group_id, ids, *, accept_over_limit=False, may_exceed=False, override_reason=""
) -> ReservationGroup:
    """Retire des chambres du groupe sans les annuler : elles redeviennent individuelles."""
    with transaction.atomic():
        group = ReservationGroup.objects.select_for_update().get(pk=group_id)
        leaving = _members(group_id, ids)
        if all(str(r.pk) in leaving for r in _current(group)):
            raise Refused("Un groupe garde au moins une chambre en cours.", code="DERNIERE_CHAMBRE")
        # Chacun paie de nouveau pour soi : une société retrouve ses chambres sous son plafond.
        payers = {}
        for pk in sorted(leaving):
            reservation = reservations.set_group(pk, None)
            payer = credit.debtor(reservation)
            payers.setdefault(payer.pk, (payer, []))[1].append(reservation)
        if group.billing != ReservationGroup.Billing.OCCUPANT:
            for payer, rows in payers.values():
                if payer.pk == group.leader_id:
                    continue
                credit.check(
                    payer,
                    target=group,
                    extra=sum(r.total for r in rows),
                    currency=rows[0].currency,
                    accept=accept_over_limit,
                    may_exceed=may_exceed,
                    reason=override_reason,
                )
        audit.record(
            "group.detach",
            group,
            after={"reservations": sorted(r.number for r in leaving.values())},
        )
    return group


def _members(group_id, ids) -> dict:
    found = {str(r.pk): r for r in Reservation.objects.filter(group_id=group_id, pk__in=list(ids))}
    if not ids or len(found) != len({str(i) for i in ids}):
        raise Refused("Choisissez des chambres de ce groupe.", code="HORS_GROUPE")
    return found


def set_rooming(group_id, entries) -> int:
    """Liste des occupants : un client existant, ou un nom qui crée sa fiche."""
    with transaction.atomic():
        members = _members(group_id, [e["reservation_id"] for e in entries])
        for entry in entries:
            reservation = members[str(entry["reservation_id"])]
            if entry.get("customer_id"):
                customer = reservations.active_customer(entry["customer_id"])
            else:
                first = (entry.get("first_name") or "").strip()
                last = (entry.get("last_name") or "").strip()
                if not last:
                    raise Refused(f"{reservation.number} : indiquez le nom de l'occupant.")
                current = reservation.customer
                if (current.first_name, current.last_name) == (first, last):
                    # Même liste renvoyée : pas de seconde fiche. Le responsable peut aussi
                    # prendre lui-même une chambre du contingent.
                    if reservation.awaiting_name:
                        reservations.set_guest(reservation.pk, current)
                    continue
                customer = customers.create(
                    kind="personne",
                    first_name=first,
                    last_name=last,
                    force=True,
                    origin_module="pms",
                )
            reservations.set_guest(reservation.pk, customer)
    return len(entries)


def cancel_rooms(group_id, ids, *, reason, held, waive=False, may_waive=False) -> int:
    """Annulation partielle : seules les chambres retirées sont pénalisées (RG-RES-07)."""
    with transaction.atomic():
        for reservation in _members(group_id, ids).values():
            reservations.cancel(
                reservation.pk, reason=reason, held=held, waive=waive, may_waive=may_waive
            )
    return len(ids)


def _propose_room(reservation) -> Room | None:
    """Première chambre prête : libre tout le séjour, sans client, jamais sale."""
    busy = set(
        Reservation.objects.filter(status=Reservation.Status.CHECKED_IN).values_list(
            "room_id", flat=True
        )
    )
    for room in availability.free_rooms(
        reservation.room_type, reservation.arrival, reservation.departure, exclude=reservation.pk
    ):
        if room.pk not in busy and room.cleanliness != Room.Cleanliness.DIRTY:
            return room
    return None


def check_in_batch(group_id, items, *, user_id=None, **credit_options) -> list[dict]:
    """Arrivée par lot : chaque chambre réussit ou échoue seule, avec son motif."""
    from . import stays

    members = _members(group_id, [i["reservation_id"] for i in items])
    results = []
    for item in items:
        reservation = members[str(item["reservation_id"])]
        room_id = item.get("room_id") or reservation.room_id
        if not room_id:
            proposed = _propose_room(reservation)
            room_id = proposed.pk if proposed else None
        outcome = {"reservation_id": reservation.pk, "number": reservation.number}
        try:
            arrived = stays.check_in(
                reservation.pk, room_id=room_id, user_id=user_id, **credit_options
            )
            outcome.update(done=True, room=arrived.room.number, code="", message="")
        except Refused as error:
            outcome.update(done=False, room="", code=error.detail.code, message=str(error.detail))
        results.append(outcome)
    return results

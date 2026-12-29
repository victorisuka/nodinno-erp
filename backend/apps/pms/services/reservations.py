"""Réservations : création, modification, confirmation, annulation, non-présentation.

Spécifications du PMS, sections 5 et 6 (lot P-L3). Deux protections contre la
sur-réservation, aucune ne dépend de l'interface (section 5.4) :
- au niveau du type : la ligne du type est verrouillée, la disponibilité est recomptée nuit
  par nuit dans la même transaction (RG-DIS-03) ;
- au niveau de la chambre : la base refuse deux réservations actives qui se chevauchent sur
  une même chambre (contrainte d'exclusion, RG-PMS-07).
"""

import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, domain_events, events, parameters, sequences
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import Customer
from apps.socle.services import customers, invoices, languages, money, payments

from ..models import BookingSource, RatePlan, Reservation, ReservationNight, Room, RoomType
from . import agencies, availability, credit, pricing, rooms, tariffs, vigilance

Status = Reservation.Status
OPEN = (Status.OPTION, Status.CONFIRMED)
DEPOSIT_ORIGIN = "reservation"
PENALTY_ORIGIN = "reservation_penalty"
HUNDRED = Decimal(100)


def _publish(kind, reservation, **extra):
    domain_events.publish(
        kind,
        {
            "reservation_id": str(reservation.pk),
            "number": reservation.number,
            "establishment_id": str(reservation.establishment_id),
            "customer_id": str(reservation.customer_id),
            "room_type": reservation.room_type.code,
            "arrival": reservation.arrival.isoformat(),
            "departure": reservation.departure.isoformat(),
            "status": reservation.status,
            "total": str(reservation.total),
            "currency": reservation.currency,
            "source": reservation.source.code,
            **extra,
        },
        producer="pms",
    )
    events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})
    from . import waitlist  # Une nuit libérée peut servir la liste d'attente (6.9).

    waitlist.scan(reservation.establishment_id)


def _key(idempotency_key) -> str:
    key = (idempotency_key or "").strip()
    if not key:
        raise Refused("Clé d'idempotence obligatoire.", code="CLE_IDEMPOTENCE_OBLIGATOIRE")
    return key


def _customer(customer_id) -> Customer:
    customer = customers.resolve(customer_id)
    if customer.status == Customer.Status.ANONYMISED:
        raise Refused("Ce client est anonymisé.", code="CLIENT_INACTIF")
    return customer


def _source(establishment_id, source_id, agent_id, external_reference):
    """Source obligatoire ; agence ou société selon sa catégorie (RG-TAR-06, 4.6)."""
    source = BookingSource.objects.filter(pk=source_id, active=True).first()
    if source is None:
        raise Refused("Choisissez la source de la réservation.", code="SOURCE_OBLIGATOIRE")
    agent = None
    if source.category in (BookingSource.Category.AGENCY, BookingSource.Category.COMPANY):
        if not agent_id:
            raise Refused(
                "Indiquez l'agence ou la société qui apporte la réservation.",
                code="APPORTEUR_OBLIGATOIRE",
            )
        agent = customers.resolve(agent_id)
        if (
            source.category == BookingSource.Category.COMPANY
            and agent.kind != Customer.Kind.COMPANY
        ):
            raise Refused("Choisissez une société.", code="APPORTEUR_OBLIGATOIRE")
    if source.category == BookingSource.Category.PLATFORM and not external_reference.strip():
        raise Refused("Indiquez la référence de la plateforme.", code="REFERENCE_OBLIGATOIRE")
    return source, agent


def _policy(plan) -> dict:
    """Règles du plan copiées à la confirmation : elles servent à l'annulation (RG-RES-05)."""
    return {
        "plan": plan.code,
        "cancellation_hours": plan.cancellation_hours,
        "penalty_kind": plan.penalty_kind,
        "penalty_value": str(plan.penalty_value),
        "deposit_kind": plan.deposit_kind,
        "deposit_value": str(plan.deposit_value),
        "deposit_due_days": plan.deposit_due_days,
        "meals": plan.meals,
    }


def _deposit(reservation) -> None:
    policy = reservation.policy
    kind, value = policy.get("deposit_kind"), Decimal(policy.get("deposit_value") or 0)
    if kind == RatePlan.Deposit.AMOUNT:
        due = value
    elif kind == RatePlan.Deposit.PERCENT:
        due = reservation.total * value / HUNDRED
    else:
        due = Decimal(0)
    reservation.deposit_due = money.quantize(min(due, reservation.total), reservation.currency)
    days = int(policy.get("deposit_due_days") or 0)
    today = rooms.today(reservation.establishment_id)
    reservation.deposit_due_date = (
        max(reservation.arrival - datetime.timedelta(days=days), today) if due else None
    )


def _quote(reservation, establishment_id):
    return pricing.quote(
        establishment_id=establishment_id,
        room_type_id=reservation.room_type_id,
        plan_id=reservation.plan_id,
        arrival=reservation.arrival,
        departure=reservation.departure,
        adults=reservation.adults,
        children_ages=reservation.children_ages,
        extra_beds=reservation.extra_beds,
        customer_id=reservation.customer_id,
        agreed_price=reservation.agreed_price,
    )


def _restrictions(quote, may_override, override_reason) -> str:
    if not quote.violations:
        return ""
    reason = (override_reason or "").strip()
    if not (may_override and reason):
        raise Refused(
            "Restriction : "
            + "; ".join(quote.violations)
            + ". Un responsable peut déroger avec un motif.",
            code="RESTRICTION_VIOLEE",
        )
    return reason


def _check_availability(reservation, *, may_overbook, since=None) -> bool:
    """Recompte sous verrou du type ; renvoie vrai si la réservation est en sur-réservation.

    `since` limite le recompte aux nuits à venir d'un séjour (le passé ne se revend pas).
    """
    RoomType.objects.select_for_update().get(pk=reservation.room_type_id)
    start = max(reservation.arrival, since) if since else reservation.arrival
    per_night = availability.nightly(
        reservation.room_type, start, reservation.departure, exclude=reservation.pk
    )
    short = [row for row in per_night if row["free"] < 1]
    if not short:
        return False
    allowance = int(
        parameters.get("pms.overbooking_rooms", establishment_id=reservation.establishment_id) or 0
    )
    if may_overbook and allowance and all(row["free"] > -allowance for row in short):
        return True
    listed = ", ".join(f"{row['date']:%d/%m/%Y}" for row in short[:5])
    raise Refused(f"Complet pour {reservation.room_type.code} : {listed}.", code="COMPLET")


def _check_room(reservation) -> None:
    if not reservation.room_id:
        return
    free = availability.free_rooms(
        reservation.room_type, reservation.arrival, reservation.departure, exclude=reservation.pk
    )
    if reservation.room_id not in {room.pk for room in free}:
        raise Refused(
            "Cette chambre n'est pas libre (ou pas de ce type) sur tout le séjour.",
            code="CHAMBRE_INDISPONIBLE",
        )


def _write_nights(reservation, quote, keep=None) -> None:
    """Prix par nuit copiés (P6) ; `keep` garde le prix déjà copié de certaines nuits."""
    keep = keep or {}
    ReservationNight.objects.filter(reservation=reservation).delete()
    total_ht = total = Decimal(0)
    for night in quote.nights:
        old = keep.get(night.date)
        values = (
            {
                k: old[k]
                for k in ("base", "supplements", "discount", "price", "total_ht", "total", "taxes")
            }
            if old
            else {
                "base": night.base,
                "supplements": night.supplements,
                "discount": night.discount,
                "price": night.price,
                "total_ht": night.total_ht,
                "total": night.total,
                "taxes": _taxes(night),
            }
        )
        ReservationNight.objects.create(reservation=reservation, date=night.date, **values)
        total_ht += Decimal(values["total_ht"])
        total += Decimal(values["total"])
    reservation.total_ht, reservation.total = total_ht, total


def _taxes(night) -> list[dict]:
    """Taxes figées avec la nuit, type et mode compris : la facture les reprend telles quelles."""
    return [
        {key: t[key] for key in ("code", "name", "kind", "mode")}
        | {"rate": str(t["rate"]), "amount": str(t["amount"])}
        for t in night.taxes
    ]


def add_nights(reservation, quote) -> None:
    """Ajoute les nuits d'un calcul (prolongation, surclassement) sans toucher aux autres."""
    for night in quote.nights:
        ReservationNight.objects.create(
            reservation=reservation,
            date=night.date,
            base=night.base,
            supplements=night.supplements,
            discount=night.discount,
            price=night.price,
            total_ht=night.total_ht,
            total=night.total,
            taxes=_taxes(night),
        )
    retotal(reservation)


def drop_nights(reservation, since) -> None:
    """Retire les nuits à partir d'une date (départ anticipé, surclassement)."""
    ReservationNight.objects.filter(reservation=reservation, date__gte=since).delete()
    retotal(reservation)


def retotal(reservation) -> None:
    totals = ReservationNight.objects.filter(reservation=reservation).aggregate(
        ht=Sum("total_ht"), ttc=Sum("total")
    )
    reservation.total_ht = totals["ht"] or Decimal(0)
    reservation.total = totals["ttc"] or Decimal(0)


def quote_nights(reservation, start, end):
    """Prix des nuits [start, end) au tarif en vigueur, pour le type et le plan actuels."""
    return pricing.quote(
        establishment_id=reservation.establishment_id,
        room_type_id=reservation.room_type_id,
        plan_id=reservation.plan_id,
        arrival=start,
        departure=end,
        adults=reservation.adults,
        children_ages=reservation.children_ages,
        extra_beds=reservation.extra_beds,
        customer_id=reservation.customer_id,
        agreed_price=reservation.agreed_price,
    )


def _save(reservation) -> None:
    try:
        with transaction.atomic():
            reservation.save()
    except IntegrityError as error:
        if "reservation_room_no_overlap" in str(error):
            raise Refused(
                "Cette chambre vient d'être prise sur ces nuits : choisissez-en une autre.",
                code="CHAMBRE_INDISPONIBLE",
            ) from None
        raise


def create(
    *,
    establishment_id,
    customer_id,
    room_type_id,
    plan_id,
    source_id,
    arrival,
    departure,
    adults,
    idempotency_key,
    children_ages=(),
    extra_beds=0,
    room_id=None,
    option_expires_at=None,
    agent_id=None,
    external_reference="",
    campaign_code="",
    notes="",
    guest_requests="",
    expected_arrival_time=None,
    override_reason="",
    may_override=False,
    may_overbook=False,
    accept_over_limit=False,
    may_exceed=False,
    group=None,
    agreed_price=None,
    awaiting_name=False,
) -> tuple[Reservation, bool]:
    """Workflow 12.1 ; une option si une échéance est donnée, sinon une réservation confirmée.

    Une réservation de groupe (`group`) laisse le groupe contrôler le plafond sur son total.
    """
    key = _key(idempotency_key)
    existing = Reservation.objects.filter(idempotency_key=key).first()
    if existing:
        return existing, False
    tariffs.defaults(establishment_id)
    customer = _customer(customer_id)
    source, agent = _source(establishment_id, source_id, agent_id, external_reference)
    if arrival < rooms.today(establishment_id):
        raise Refused("L'arrivée n'est pas dans le passé.", code="DATES_INVALIDES")
    if option_expires_at is not None and option_expires_at <= timezone.now():
        raise Refused("L'échéance d'une option est dans le futur.", code="ECHEANCE_INVALIDE")
    plan = RatePlan.objects.get(pk=plan_id, establishment_id=establishment_id)
    establishment = Establishment.objects.get(pk=establishment_id)
    reservation = Reservation(
        establishment=establishment,
        customer=customer,
        room_type=RoomType.objects.get(pk=room_type_id, establishment_id=establishment_id),
        room_id=room_id,
        plan=plan,
        source=source,
        agent=agent,
        group=group,
        agreed_price=agreed_price,
        awaiting_name=awaiting_name,
        external_reference=external_reference.strip(),
        campaign_code=campaign_code.strip().upper(),
        arrival=arrival,
        departure=departure,
        adults=adults,
        children_ages=[int(a) for a in children_ages],
        extra_beds=extra_beds,
        status=Status.OPTION if option_expires_at else Status.CONFIRMED,
        option_expires_at=option_expires_at,
        currency=establishment.main_currency or "USD",
        total_ht=Decimal(0),
        total=Decimal(0),
        notes=notes,
        guest_requests=guest_requests,
        expected_arrival_time=expected_arrival_time,
        idempotency_key=key,
    )
    quote = _quote(reservation, establishment_id)
    reservation.override_reason = _restrictions(quote, may_override, override_reason)
    try:
        with transaction.atomic():
            reservation.overbooked = _check_availability(reservation, may_overbook=may_overbook)
            _check_room(reservation)
            number, _value, _period = sequences.take(establishment_id, "reservation")
            reservation.number = number
            reservation.policy = _policy(plan) if reservation.status == Status.CONFIRMED else {}
            _save(reservation)
            _write_nights(reservation, quote)
            if reservation.policy:
                _deposit(reservation)
            reservation.save()
            audit.record(
                "reservation.create",
                reservation,
                after={
                    "number": number,
                    "status": reservation.status,
                    "arrival": str(arrival),
                    "departure": str(departure),
                    "total": str(reservation.total),
                    "override": reservation.override_reason,
                    "overbooked": reservation.overbooked,
                },
            )
            if group is None:
                credit.check(
                    credit.debtor(reservation),
                    target=reservation,
                    extra=reservation.total,
                    currency=reservation.currency,
                    accept=accept_over_limit,
                    may_exceed=may_exceed,
                    reason=override_reason,
                )
            _publish("reservation.created", reservation)
            vigilance.alert(reservation)
    except IntegrityError:
        existing = Reservation.objects.filter(idempotency_key=key).first()
        if existing is None:
            raise
        return existing, False
    return reservation, True


def _open(reservation_id, expected_version=None) -> Reservation:
    reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
    if expected_version is not None and reservation.version != expected_version:
        raise VersionConflict
    if reservation.status not in OPEN:
        raise Refused(
            "Cette réservation n'est plus modifiable (arrivée, annulée ou terminée).",
            code="RESERVATION_FERMEE",
        )
    return reservation


def modify(
    reservation_id,
    *,
    expected_version,
    may_override=False,
    may_overbook=False,
    override_reason="",
    preview=False,
    **changes,
) -> dict:
    """Section 6.3 : relance disponibilité, restrictions et prix ; affiche ancien et nouveau total.

    Changer de dates seulement garde le prix des nuits conservées ; changer de type, de plan
    ou de personnes recalcule toutes les nuits. `preview` calcule sans rien enregistrer.
    """
    allowed = {
        "arrival",
        "departure",
        "adults",
        "children_ages",
        "extra_beds",
        "room_type_id",
        "plan_id",
        "room_id",
        "notes",
        "guest_requests",
        "expected_arrival_time",
        "campaign_code",
    }
    unknown = set(changes) - allowed
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    if "campaign_code" in changes:
        changes["campaign_code"] = changes["campaign_code"].strip().upper()
    with transaction.atomic():
        reservation = _open(reservation_id, expected_version)
        old_total = reservation.total
        before = {k: str(getattr(reservation, k)) for k in changes}
        repriced = any(
            k in changes and str(changes[k]) != str(getattr(reservation, k))
            for k in ("adults", "children_ages", "extra_beds", "room_type_id", "plan_id")
        )
        if "room_type_id" in changes and str(changes["room_type_id"]) != str(
            reservation.room_type_id
        ):
            reservation.room_id = None  # La chambre suit le type.
        if any(
            k in changes and str(changes[k]) != str(getattr(reservation, k))
            for k in ("room_type_id", "plan_id")
        ):
            reservation.agreed_price = None  # Négocié pour ce type et ce plan seulement.
        for field, value in changes.items():
            setattr(reservation, field, value)
        if reservation.arrival < rooms.today(reservation.establishment_id) and "arrival" in changes:
            raise Refused("L'arrivée n'est pas dans le passé.", code="DATES_INVALIDES")
        quote = _quote(reservation, reservation.establishment_id)
        reason = _restrictions(quote, may_override, override_reason)
        keep = {}
        if not repriced:
            keep = {
                n.date: {
                    "base": n.base,
                    "supplements": n.supplements,
                    "discount": n.discount,
                    "price": n.price,
                    "total_ht": n.total_ht,
                    "total": n.total,
                    "taxes": n.taxes,
                }
                for n in reservation.nights.all()
            }
        new_total = sum(
            (Decimal(keep[n.date]["total"]) if n.date in keep else n.total for n in quote.nights),
            Decimal(0),
        )
        result = {"old_total": old_total, "new_total": new_total, "currency": reservation.currency}
        if preview:
            transaction.set_rollback(True)
            return result
        reservation.overbooked = _check_availability(reservation, may_overbook=may_overbook)
        _check_room(reservation)
        if reason:
            reservation.override_reason = reason
        reservation.version += 1
        _save(reservation)
        _write_nights(reservation, quote, keep)
        if reservation.policy:
            _deposit(reservation)
        reservation.save()
        audit.record(
            "reservation.edit",
            reservation,
            before={**before, "total": str(old_total)},
            after={**{k: str(v) for k, v in changes.items()}, "total": str(reservation.total)},
        )
        _publish("reservation.modified", reservation)
        result["reservation"] = reservation
    return result


def move(
    reservation_id,
    *,
    expected_version,
    room_id,
    arrival,
    may_override=False,
    may_overbook=False,
    override_reason="",
    preview=False,
) -> dict:
    """Glisser sur le planning (5.3) : autre chambre ou autres dates, même durée.

    Mêmes contrôles qu'une modification : chambre libre, type de la chambre, restrictions,
    prix recalculé. Vers une chambre d'un autre type, la réservation change de type.
    """
    reservation = Reservation.objects.get(pk=reservation_id)
    length = reservation.departure - reservation.arrival
    changes = {}
    if arrival != reservation.arrival:
        changes.update(arrival=arrival, departure=arrival + length)
    if room_id is not None:
        room = Room.objects.get(pk=room_id, establishment_id=reservation.establishment_id)
        room_type = rooms.type_on(room, arrival) or room.room_type
        if room_type.pk != reservation.room_type_id:
            changes["room_type_id"] = room_type.pk
        if room.pk != reservation.room_id:
            changes["room_id"] = room.pk
    elif reservation.room_id is not None:
        changes["room_id"] = None
    if not changes:
        return {
            "old_total": reservation.total,
            "new_total": reservation.total,
            "currency": reservation.currency,
            "reservation": reservation,
        }
    return modify(
        reservation_id,
        expected_version=expected_version,
        may_override=may_override,
        may_overbook=may_overbook,
        override_reason=override_reason,
        preview=preview,
        **changes,
    )


def set_guest(reservation_id, customer) -> Reservation:
    """Nomme l'occupant d'une chambre de groupe, jusqu'à l'arrivée ; le prix ne change pas."""
    with transaction.atomic():
        reservation = _open(reservation_id)
        if reservation.customer_id == customer.pk and not reservation.awaiting_name:
            return reservation
        before = reservation.customer.number
        reservation.customer = customer
        reservation.awaiting_name = False
        reservation.version += 1
        reservation.save()
        audit.record(
            "reservation.guest",
            reservation,
            before={"customer": before},
            after={"customer": customer.number},
        )
        vigilance.alert(reservation)
        events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})
    return reservation


def set_group(reservation_id, group) -> Reservation:
    """Rattache à un groupe, ou détache (`None`), jusqu'à l'arrivée ; rien d'autre ne change."""
    with transaction.atomic():
        reservation = _open(reservation_id)
        before = reservation.group.number if reservation.group_id else None
        reservation.group = group
        reservation.awaiting_name = False  # Elle ne dépend plus de la date de libération.
        reservation.version += 1
        reservation.save()
        audit.record(
            "reservation.group",
            reservation,
            before={"group": before},
            after={"group": group.number if group else None},
        )
        events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})
    return reservation


def confirm(reservation_id) -> Reservation:
    """Une option devient ferme ; échue, elle doit retrouver de la place."""
    with transaction.atomic():
        reservation = _open(reservation_id)
        if reservation.status != Status.OPTION:
            raise Refused("Cette réservation est déjà confirmée.", code="DEJA_CONFIRMEE")
        if reservation.option_expires_at <= timezone.now():
            _check_availability(reservation, may_overbook=False)
            _check_room(reservation)
        reservation.status = Status.CONFIRMED
        reservation.option_expires_at = None
        reservation.policy = _policy(reservation.plan)
        _deposit(reservation)
        reservation.version += 1
        _save(reservation)
        audit.record("reservation.confirm", reservation, after={"status": Status.CONFIRMED})
        _publish("reservation.modified", reservation)
    return reservation


def assign_room(reservation_id, room_id) -> Reservation:
    """Attribution d'une chambre libre du type ; vide pour la retirer (décision P2)."""
    with transaction.atomic():
        reservation = _open(reservation_id)
        reservation.room_id = room_id
        _check_room(reservation)
        reservation.version += 1
        _save(reservation)
        audit.record("reservation.assign_room", reservation, after={"room": str(room_id)})
        events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})
    return reservation


# Annulation et non-présentation (6.6, 6.7).


def deadline(reservation) -> datetime.datetime:
    """Limite d'annulation sans frais : heure d'arrivée usuelle moins le délai du plan."""
    establishment = reservation.establishment
    hour = parameters.get("pms.check_in_time", establishment_id=establishment.pk) or "14:00"
    zone = ZoneInfo(establishment.timezone or "UTC")
    arrival = datetime.datetime.combine(
        reservation.arrival, datetime.time.fromisoformat(hour), tzinfo=zone
    )
    hours = int(reservation.policy.get("cancellation_hours") or 0)
    return arrival - datetime.timedelta(hours=hours)


def penalty(reservation, at=None) -> Decimal:
    """Pénalité hors taxe selon la règle copiée à la confirmation (RG-RES-05)."""
    policy = reservation.policy
    if reservation.status == Status.OPTION or not policy:
        return Decimal(0)
    if reservation.awaiting_name:  # Convenu avec le groupe : libre jusqu'à la date de libération.
        return Decimal(0)
    if (at or timezone.now()) < deadline(reservation):
        return Decimal(0)
    kind, value = policy.get("penalty_kind"), Decimal(policy.get("penalty_value") or 0)
    nights = list(reservation.nights.order_by("date"))
    if kind == RatePlan.Penalty.NIGHTS:
        amount = sum((n.total_ht for n in nights[: int(value)]), Decimal(0))
    elif kind == RatePlan.Penalty.PERCENT:
        amount = reservation.total_ht * value / HUNDRED
    else:
        amount = Decimal(0)
    return money.quantize(amount, reservation.currency)


def deposits(reservation) -> list:
    return payments.by_origin(DEPOSIT_ORIGIN, reservation.pk)


def deposit_paid(reservation) -> Decimal:
    return sum((payments.received(p) for p in deposits(reservation)), Decimal(0))


def _penalty_payer(reservation):
    """Le responsable paie les pénalités de son groupe, sauf facturation par occupant."""
    group = reservation.group
    if group is not None and group.billing != group.Billing.OCCUPANT:
        return group.leader_id
    return reservation.customer_id


CANCELLATION_FEE, NO_SHOW_FEE = "Pénalité d'annulation", "Non-présentation"
PENALTY_ENGLISH = {CANCELLATION_FEE: "Cancellation fee", NO_SHOW_FEE: "No-show"}


def _charge_penalty(reservation, amount, held, label) -> None:
    """Facture la pénalité par le Socle, puis y affecte les acomptes (6.6)."""
    payer_id = _penalty_payer(reservation)
    payer = Customer.objects.get(pk=payer_id)
    english = PENALTY_ENGLISH[label]
    label = f"{label} {reservation.number}"
    if languages.of(payer, reservation.establishment) == languages.ENGLISH:
        label = f"{label} / {english}"  # Le français reste (décision 0036).
    draft = invoices.create_draft(
        establishment_id=reservation.establishment_id,
        customer_id=payer_id,
        currency=reservation.currency,
        origin_type=PENALTY_ORIGIN,
        origin_id=str(reservation.pk),
        lines=[
            {
                "label": label,
                "quantity": 1,
                "unit_price": amount,
                "family": pricing.ROOM_FAMILY,
            }
        ],
    )
    issued = invoices.issue(draft.pk, held=held)
    reservation.penalty_invoice = issued
    for payment in deposits(reservation):
        if not payments.can_settle(payment, payer_id):
            continue  # Acompte d'un autre client : il reste un crédit sur son compte.
        if payments.available(payment) > 0 and payments.balance_due(issued) > 0:
            payments.allocate(payment.pk, [{"invoice_id": issued.pk}])
            issued.refresh_from_db()


def _close(reservation_id, *, status, reason, held, waive, may_waive, label, check=None):
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        reservation = _open(reservation_id)
        if check:
            check(reservation)
        amount = penalty(reservation)
        if waive and amount:
            if not may_waive:
                raise Refused(
                    "Seul un responsable peut lever la pénalité.", code="DEROGATION_REFUSEE"
                )
            audit.record(
                "reservation.penalty_waived",
                reservation,
                after={"penalty": str(amount), "reason": reason},
            )
            amount = Decimal(0)
        before = reservation.status
        reservation.status = status
        reservation.cancel_reason = reason[:200]
        reservation.cancelled_at = timezone.now()
        reservation.penalty = amount
        if amount:
            _charge_penalty(reservation, amount, held, label)
        reservation.version += 1
        reservation.save()
        audit.record(
            "reservation.cancel" if status == Status.CANCELLED else "reservation.no_show",
            reservation,
            before={"status": before},
            after={"status": status, "reason": reason, "penalty": str(amount)},
        )
        _publish(
            "reservation.cancelled" if status == Status.CANCELLED else "reservation.no_show",
            reservation,
            penalty=str(amount),
        )
        agencies.sync(reservation)
    return reservation


def cancel(reservation_id, *, reason, held, waive=False, may_waive=False) -> Reservation:
    """Workflow 12.5 : nuits libérées aussitôt ; la réservation reste, annulée (RG-PMS-02)."""
    return _close(
        reservation_id,
        status=Status.CANCELLED,
        reason=reason,
        held=held,
        waive=waive,
        may_waive=may_waive,
        label=CANCELLATION_FEE,
    )


def no_show(reservation_id, *, held, reason="Client non présenté", waive=False, may_waive=False):
    """Client absent le jour de l'arrivée : pénalité selon le plan (6.7)."""

    def check(reservation):
        if reservation.status != Status.CONFIRMED:
            raise Refused(
                "Seule une réservation confirmée peut être non présentée.",
                code="NON_PRESENTEE_IMPOSSIBLE",
            )
        if reservation.arrival > rooms.today(reservation.establishment_id):
            raise Refused(
                "Le jour d'arrivée n'est pas encore venu.", code="NON_PRESENTEE_IMPOSSIBLE"
            )

    return _close(
        reservation_id,
        status=Status.NO_SHOW,
        reason=reason,
        held=held,
        waive=waive,
        may_waive=may_waive,
        label=NO_SHOW_FEE,
        check=check,
    )


def delete_option(reservation_id) -> None:
    """Seule une option jamais confirmée se supprime (décision B2)."""
    with transaction.atomic():
        reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
        if reservation.status != Status.OPTION or reservation.policy:
            raise Refused(
                "Une réservation confirmée ne se supprime pas : annulez-la.",
                code="SUPPRESSION_IMPOSSIBLE",
            )
        if deposits(reservation):
            raise Refused(
                "Un acompte est lié : annulez la réservation.", code="SUPPRESSION_IMPOSSIBLE"
            )
        audit.record("reservation.delete", reservation, before={"number": reservation.number})
        establishment_id = reservation.establishment_id
        reservation.delete()
        from . import waitlist

        waitlist.scan(establishment_id)


def expire_options(now=None) -> int:
    """Options échues : annulées d'office, nuits déjà libérées par le calcul (RG-DIS-05)."""
    now = now or timezone.now()
    count = 0
    for reservation in Reservation.objects.filter(status=Status.OPTION, option_expires_at__lte=now):
        with transaction.atomic():
            reservation.status = Status.CANCELLED
            reservation.cancel_reason = "Option échue"
            reservation.cancelled_at = now
            reservation.version += 1
            reservation.save()
            audit.record("reservation.expire", reservation, after={"status": Status.CANCELLED})
            _publish("reservation.cancelled", reservation, penalty="0")
        count += 1
    return count


# Branchements dans les lots précédents.


def pending(establishment_id) -> list[str]:
    """Séjours en cours et réservations à venir : le module ne se désactive pas."""
    today = rooms.today(establishment_id)
    rows = availability.occupying().filter(establishment_id=establishment_id, departure__gt=today)
    return [f"réservation {r.number}" for r in rows.order_by("arrival")[:10]]


def block_conflicts(room, start, end) -> list[str]:
    """Réservations attribuées à la chambre sur la période d'une mise hors service (RG-PAR-05)."""
    rows = availability.room_claims().filter(room=room, departure__gt=start)
    if end is not None:
        rows = rows.filter(claim__lt=end)
    return [f"{r.number} du {r.arrival:%d/%m} au {r.departure:%d/%m}" for r in rows]


def archive_blockers(room) -> list[str]:
    today = rooms.today(room.establishment_id)
    rows = availability.occupying().filter(room=room, departure__gt=today)
    return [f"réservation {r.number}" for r in rows]


def rate_impact(rate) -> list[str]:
    """Réservations qui gardent l'ancien prix (RG-TAR-02) : listées, jamais modifiées."""
    rows = availability.occupying().filter(
        plan_id=rate.plan_id, room_type_id=rate.room_type_id, departure__gt=rate.valid_from
    )
    if rate.valid_to:
        rows = rows.filter(arrival__lt=rate.valid_to)
    return [r.number for r in rows]


# Interface pour le service des séjours (même module, mêmes contrôles).
check_availability = _check_availability
save = _save
publish = _publish
require_key = _key
active_customer = _customer


def expected_income(establishment_id, start, end) -> list[tuple]:
    """[(arrivée, devise, reste à encaisser)] des réservations confirmées à venir, acomptes déduits.
    Elles peuvent s'annuler : une recette possible, pas une créance."""
    rows = Reservation.objects.filter(
        establishment_id=establishment_id,
        status=Reservation.Status.CONFIRMED,
        arrival__range=(start, end),
    )
    found = []
    for row in rows.order_by("arrival", "number"):
        left = row.total - deposit_paid(row)
        if left > 0:
            found.append((row.arrival, row.currency, left))
    return found

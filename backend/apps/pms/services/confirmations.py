"""Confirmation de réservation : document et envoi suivi (spécifications du PMS, 6.2).

Le contenu est figé au moment où le document est produit ; comparé à la réservation, il dit
si le client a reçu des informations à jour. L'envoi se rejoue seul en cas d'échec, de plus en
plus tard, puis attend une personne.

Un groupe a aussi la sienne (6.8, décision 0035) : un seul document pour toutes ses chambres,
envoyé au responsable.
"""

import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, events, files, outgoing, parameters
from apps.socle.services import customers, documents, money

from .. import pdf
from ..models import Confirmation, RatePlan, Reservation, ReservationGroup
from . import reservations

Status = Confirmation.Status


def _day(value) -> str:
    return f"{value:%d/%m/%Y}"


def _nights(rows, code) -> list[dict]:
    """Nuits consécutives de même prix sur une seule ligne."""
    groups = []
    for night in rows:
        if groups and groups[-1][0].total_ht == night.total_ht:
            groups[-1].append(night)
        else:
            groups.append([night])
    lines = []
    for nights in groups:
        first, last, count = nights[0].date, nights[-1].date, len(nights)
        lines.append(
            {
                "label": _day(first)
                if count == 1
                else f"{_day(first)} au {_day(last)} ({count} nuits)",
                "price": str(money.quantize(nights[0].total_ht, code)),
                "total": str(money.quantize(nights[0].total_ht * count, code)),
            }
        )
    return lines


def _deposit(reservation, code) -> list:
    if reservation.deposit_due <= 0:
        return []
    paid = reservations.deposit_paid(reservation)
    lines = []
    if paid > 0:
        lines.append(["Acompte reçu", str(money.quantize(paid, code))])
    left = reservation.deposit_due - paid
    if left > 0:
        until = reservation.deposit_due_date
        label = f"Acompte à verser avant le {_day(until)}" if until else "Acompte à verser"
        lines.append([label, str(money.quantize(left, code))])
    return lines


def _terms(reservation) -> list[str]:
    """Conditions d'annulation copiées à la confirmation (RG-RES-05)."""
    policy = reservation.policy
    kind, value = policy.get("penalty_kind"), Decimal(policy.get("penalty_value") or 0)
    if kind == RatePlan.Penalty.NIGHTS and value:
        count = int(value)
        cost = "le prix d'une nuit" if count == 1 else f"le prix de {count} nuits"
    elif kind == RatePlan.Penalty.PERCENT and value:
        cost = f"{value.normalize():f} % du prix du séjour"
    else:
        return ["Annulation sans frais."]
    zone = ZoneInfo(reservation.establishment.timezone or "UTC")
    limit = reservations.deadline(reservation).astimezone(zone)
    return [
        f"Annulation sans frais jusqu'au {limit:%d/%m/%Y à %H:%M}, heure de l'hôtel. "
        f"Ensuite, ou sans présentation à l'hôtel : {cost}, hors taxe."
    ]


def hides_prices(reservation) -> bool:
    """L'occupant d'un groupe payé par le responsable ne reçoit pas les prix."""
    group = reservation.group
    return (
        group is not None
        and group.billing != ReservationGroup.Billing.OCCUPANT
        and group.leader_id != reservation.customer_id
    )


def _taxes(nights, code) -> list[dict]:
    totals = {}
    for night in nights:
        for tax in night.taxes:
            totals[tax["name"]] = totals.get(tax["name"], Decimal(0)) + Decimal(tax["amount"])
    return [
        {"name": name, "amount": str(money.quantize(amount, code))}
        for name, amount in totals.items()
    ]


def _hotel(hotel) -> dict:
    return {key: getattr(hotel, key) for key in ("name", "address", "phone", "email")}


def _hours(hotel) -> dict:
    return {
        key: parameters.get(f"pms.{key}", establishment_id=hotel.pk)
        for key in ("check_in_time", "check_out_time")
    }


def _formula(plan) -> str:
    return ", ".join([plan.name, *map(str, plan.inclusions)])


def _people(adults, children_ages) -> str:
    people = [f"{adults} adulte{'s' if adults > 1 else ''}"]
    if children_ages:
        people.append(f"enfant(s) de {', '.join(str(a) for a in children_ages)} ans")
    return ", ".join(people)


def content_of(reservation, *, show_prices: bool) -> dict:
    """Ce que dit la confirmation. La chambre n'est pas promise : seul le type l'est (P2)."""
    hotel, code = reservation.establishment, reservation.currency
    nights = list(reservation.nights.order_by("date"))
    hours = _hours(hotel)
    facts = [
        ["Arrivée", f"{_day(reservation.arrival)}, à partir de {hours['check_in_time']}"],
        ["Départ", f"{_day(reservation.departure)}, avant {hours['check_out_time']}"],
        ["Durée", f"{len(nights)} nuit{'s' if len(nights) > 1 else ''}"],
        ["Hébergement", reservation.room_type.name],
        ["Formule", _formula(reservation.plan)],
        ["Personnes", _people(reservation.adults, reservation.children_ages)],
    ]
    if reservation.expected_arrival_time:
        facts.append(["Heure d'arrivée prévue", f"{reservation.expected_arrival_time:%H:%M}"])
    if reservation.external_reference:
        facts.append(["Votre référence", reservation.external_reference])
    if reservation.guest_requests:
        facts.append(["Vos demandes", reservation.guest_requests])
    prices = None
    if show_prices:
        prices = {
            "currency": code,
            "nights": _nights(nights, code),
            "total_ht": str(money.quantize(reservation.total_ht, code)),
            "taxes": _taxes(nights, code),
            "total": str(money.quantize(reservation.total, code)),
            "deposit": _deposit(reservation, code),
        }
    return {
        "number": reservation.number,
        "hotel": _hotel(hotel),
        "guest": reservation.customer.display_name,
        "facts": facts,
        "prices": prices,
        "terms": _terms(reservation) if show_prices else [],
    }


# Le groupe entier (6.8).


def group_hides_prices(group) -> bool:
    """Chaque occupant paie sa chambre : le responsable ne reçoit pas les prix d'office."""
    return group.billing == ReservationGroup.Billing.OCCUPANT


def _group_rooms(group) -> list[Reservation]:
    """Chambres confirmées, arrivées ou non ; ni option, ni chambre annulée ou repartie."""
    return list(
        group.reservations.filter(
            status__in=[Reservation.Status.CONFIRMED, Reservation.Status.CHECKED_IN]
        )
        .select_related("establishment", "room_type", "plan")
        .prefetch_related("nights")
        .order_by("arrival", "departure", "room_type__name", "number")
    )


def _group_lines(rooms, code, show_prices) -> list[dict]:
    """Chambres identiques sur une seule ligne. Aucun occupant n'est nommé : la liste change
    souvent, et le document partirait avec des noms qu'il faudrait ensuite effacer."""
    lines = {}
    for r in rooms:
        price = str(money.quantize(r.total_ht, code)) if show_prices else ""
        about = (
            r.room_type.name,
            _formula(r.plan),
            _people(r.adults, r.children_ages),
            _day(r.arrival),
            _day(r.departure),
            price,
        )
        lines[about] = lines.get(about, 0) + 1
    return [
        {
            "count": count,
            "type": about[0],
            "formula": about[1],
            "people": about[2],
            "arrival": about[3],
            "departure": about[4],
            "price": about[5],
            "total": str(money.quantize(Decimal(about[5]) * count, code)) if show_prices else "",
        }
        for about, count in lines.items()
    ]


def _group_deposit(rooms, code) -> list:
    """Acomptes de toutes les chambres ; un trop-perçu sur l'une ne couvre pas les autres."""
    received, left = Decimal(0), {}
    for r in rooms:
        if r.deposit_due <= 0:
            continue
        paid = reservations.deposit_paid(r)
        received += paid
        if r.deposit_due > paid:
            until = r.deposit_due_date
            left[until] = left.get(until, Decimal(0)) + r.deposit_due - paid
    lines = [["Acomptes reçus", str(money.quantize(received, code))]] if received > 0 else []
    for until in sorted(left, key=lambda day: day or datetime.date.max):
        label = f"Acomptes à verser avant le {_day(until)}" if until else "Acomptes à verser"
        lines.append([label, str(money.quantize(left[until], code))])
    return lines


def _group_terms(rooms) -> list[str]:
    """Conditions de chaque chambre (RG-RES-05), écrites une fois quand elles sont les mêmes."""
    found = {}
    for r in rooms:
        about = f"{r.room_type.name}, {r.plan.name}, arrivée le {_day(r.arrival)}"
        for term in _terms(r):
            found.setdefault(term, {})[about] = True
    terms = list(found)
    if len(found) > 1:
        terms = [f"{' ; '.join(abouts)} : {term}" for term, abouts in found.items()]
    # RG-RES-07.
    return [*terms, "Ces conditions valent pour chaque chambre : en annuler une garde les autres."]


def group_content(group, *, show_prices: bool) -> dict:
    """Ce que dit la confirmation d'un groupe ; seuls les types de chambre sont promis (P2)."""
    hotel, rooms = group.establishment, _group_rooms(group)
    code = rooms[0].currency if rooms else ""
    hours = _hours(hotel)

    def span(days):
        first, last = min(days), max(days)
        return _day(first) if first == last else f"du {_day(first)} au {_day(last)}"

    facts = []
    if rooms:
        adults = sum(r.adults for r in rooms)
        children = sum(len(r.children_ages or ()) for r in rooms)
        people = f"{adults} adulte{'s' if adults > 1 else ''}"
        if children:
            people += f", {children} enfant{'s' if children > 1 else ''}"
        facts = [
            [
                "Arrivée",
                f"{span([r.arrival for r in rooms])}, à partir de {hours['check_in_time']}",
            ],
            ["Départ", f"{span([r.departure for r in rooms])}, avant {hours['check_out_time']}"],
            ["Groupe", group.name],
            ["Chambres", str(len(rooms))],
            ["Personnes", people],
        ]
        references = sorted({r.external_reference for r in rooms if r.external_reference})
        if references:
            facts.append(["Votre référence", ", ".join(references)])
    prices = None
    if show_prices:
        prices = {
            "currency": code,
            "total_ht": str(money.quantize(sum(r.total_ht for r in rooms), code)),
            "taxes": _taxes([night for r in rooms for night in r.nights.all()], code),
            "total": str(money.quantize(sum(r.total for r in rooms), code)),
            "deposit": _group_deposit(rooms, code),
        }
    return {
        "number": group.number,
        "hotel": _hotel(hotel),
        "guest": group.leader.display_name,
        "facts": facts,
        "rooms": _group_lines(rooms, code, show_prices),
        "prices": prices,
        "terms": _group_terms(rooms) if show_prices else [],
    }


def _group_confirmed(group) -> None:
    rooms = _group_rooms(group)
    if not any(r.status == Reservation.Status.CONFIRMED for r in rooms):
        raise Refused(
            "Aucune chambre de ce groupe n'est confirmée et attendue.",
            code="CONFIRMATION_IMPOSSIBLE",
        )
    if len({r.currency for r in rooms}) > 1:
        raise Refused(
            "Ces chambres sont dans plusieurs devises : confirmez-les une par une.",
            code="DEVISES_DIFFERENTES",
        )


def is_current(row, cache=None) -> bool:
    """Le document dit-il encore la même chose que la réservation ou le groupe ?"""
    cache = {} if cache is None else cache
    shown = row.content["prices"] is not None
    key = (row.group_id, row.reservation_id, shown)
    if key not in cache:
        content = group_content if row.group_id else content_of
        cache[key] = content(row.target, show_prices=shown)
    return row.content == cache[key]


def _confirmed(reservation) -> None:
    if reservation.status != Reservation.Status.CONFIRMED:
        raise Refused(
            "Seule une réservation confirmée, avant l'arrivée, a une confirmation.",
            code="CONFIRMATION_IMPOSSIBLE",
        )


def produce(reservation_id, *, show_prices=None) -> Confirmation:
    """Document à jour : reprend le dernier s'il dit déjà la même chose."""
    with transaction.atomic():
        reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
        _confirmed(reservation)
        if show_prices is None:
            show_prices = not hides_prices(reservation)
        content = content_of(reservation, show_prices=show_prices)
        return _keep(reservation, content, reservation=reservation, customer=reservation.customer)


def produce_group(group_id, *, show_prices=None) -> Confirmation:
    """Un seul document pour toutes les chambres confirmées du groupe."""
    with transaction.atomic():
        group = ReservationGroup.objects.select_for_update().get(pk=group_id)
        _group_confirmed(group)
        if show_prices is None:
            show_prices = not group_hides_prices(group)
        content = group_content(group, show_prices=show_prices)
        return _keep(group, content, group=group, customer=group.leader)


def _keep(target, content, **links) -> Confirmation:
    last = target.confirmations.order_by("-created_at").first()
    if last is not None and last.content == content:
        return last
    letterhead = documents.letterhead(target.establishment, documents.CONFIRMATION)
    stored = files.store(
        pdf.render_confirmation(content, letterhead),
        name=f"{target.number}.pdf",
        content_type="application/pdf",
    )
    row = Confirmation.objects.create(content=content, document=stored, **links)
    audit.record("confirmation.produce", target, after={"prices": content["prices"] is not None})
    return row


def send(reservation_id, *, email="", show_prices=None) -> Confirmation:
    """Met la confirmation à l'envoi ; un document déjà envoyé garde sa trace."""
    with transaction.atomic():
        row = produce(reservation_id, show_prices=show_prices)
        return _send(row, email, row.reservation.customer)


def send_group(group_id, *, email="", show_prices=None) -> Confirmation:
    """Un seul message, au responsable du groupe ou à l'adresse donnée."""
    with transaction.atomic():
        row = produce_group(group_id, show_prices=show_prices)
        return _send(row, email, row.group.leader)


def _send(row, email, customer) -> Confirmation:
    recipient = (email or "").strip() or customers.email_of(customer)
    if not recipient:
        raise Refused("Ce client n'a pas d'e-mail : saisissez-en un.", code="EMAIL_OBLIGATOIRE")
    if row.status == Status.PENDING and row.email == recipient:
        return row  # Double clic : un seul message.
    if row.status != Status.READY:
        row = Confirmation(
            reservation_id=row.reservation_id,
            group_id=row.group_id,
            customer_id=row.customer_id,
            content=row.content,
            document_id=row.document_id,
        )
    outgoing.queue(row, recipient)
    row.save()
    audit.record("confirmation.send", row.target, after={"by_email": True})
    _queue()
    return row


def retry(row_id) -> Confirmation:
    """Nouvel essai demandé par une personne, après l'abandon des essais automatiques."""
    with transaction.atomic():
        row = Confirmation.objects.select_for_update().get(pk=row_id)
        if row.status != Status.FAILED:
            raise Refused("Cet envoi n'est pas en échec.", code="ENVOI_NON_ECHOUE")
        outgoing.queue(row, row.email)
        row.save()
        audit.record("confirmation.retry", row.target, after={"by_email": True})
        _queue()
    return row


def _queue() -> None:
    organisation_id = str(current().organisation_id)

    def later():
        from ..tasks import deliver_confirmations

        deliver_confirmations.delay(organisation_id=organisation_id)

    transaction.on_commit(later)


def _message(row):
    content = row.content
    hotel = content["hotel"]
    signature = "\n".join(v for v in (hotel["name"], hotel["phone"], hotel["email"]) if v)
    subject, opening = "votre réservation", "Votre réservation est confirmée."
    if row.group_id:
        subject, opening = "votre groupe", "La réservation de votre groupe est confirmée."
    return (
        f"{hotel['name']} : confirmation de {subject} {content['number']}",
        f"Bonjour {content['guest']},\n\n"
        f"{opening} Vous trouverez le détail dans le document joint.\n\n"
        + "\n".join(f"{label} : {value}" for label, value in content["facts"][:2])
        + f"\n\nAu plaisir de vous accueillir,\n{signature}\n",
        [(row.document.name, files.read(row.document), "application/pdf")],
    )


def _finished(row) -> None:
    audit.record("confirmation.result", row.target, after={"status": row.status})
    key = "group_id" if row.group_id else "reservation_id"
    events.emit("reservation.changed", payload={key: str(getattr(row, key))})


def deliver() -> int:
    """Envoie ce qui est dû dans l'organisation du contexte."""
    return outgoing.deliver(Confirmation, _message, _finished)


def forget(customer) -> None:
    """Efface les confirmations au nom d'un client anonymisé, documents compris."""
    rows = Confirmation.objects.filter(
        Q(customer=customer) | Q(customer=None, reservation__customer=customer)
    )
    stored = {row.document for row in rows.select_related("document")}
    rows.delete()
    for document in stored:
        files.remove(document)

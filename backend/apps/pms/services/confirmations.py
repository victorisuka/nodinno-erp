"""Confirmation de réservation : document et envoi suivi (spécifications du PMS, 6.2).

Le contenu est figé au moment où le document est produit ; comparé à la réservation, il dit
si le client a reçu des informations à jour. L'envoi se rejoue seul en cas d'échec, de plus en
plus tard, puis attend une personne.
"""

import datetime
import logging
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, events, files, mail, parameters
from apps.socle.services import customers, documents, money

from .. import pdf
from ..models import Confirmation, RatePlan, Reservation, ReservationGroup
from . import reservations

logger = logging.getLogger(__name__)
Status = Confirmation.Status
# Délais entre deux essais : près d'une journée, le temps d'une panne de réseau.
DELAYS = [datetime.timedelta(minutes=m) for m in (1, 5, 15, 60, 240, 960)]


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


def content_of(reservation, *, show_prices: bool) -> dict:
    """Ce que dit la confirmation. La chambre n'est pas promise : seul le type l'est (P2)."""
    hotel, code = reservation.establishment, reservation.currency
    nights = list(reservation.nights.order_by("date"))
    people = [f"{reservation.adults} adulte{'s' if reservation.adults > 1 else ''}"]
    if reservation.children_ages:
        ages = ", ".join(str(a) for a in reservation.children_ages)
        people.append(f"enfant(s) de {ages} ans")
    hours = {
        key: parameters.get(f"pms.{key}", establishment_id=hotel.pk)
        for key in ("check_in_time", "check_out_time")
    }
    facts = [
        ["Arrivée", f"{_day(reservation.arrival)}, à partir de {hours['check_in_time']}"],
        ["Départ", f"{_day(reservation.departure)}, avant {hours['check_out_time']}"],
        ["Durée", f"{len(nights)} nuit{'s' if len(nights) > 1 else ''}"],
        ["Hébergement", reservation.room_type.name],
        ["Formule", ", ".join([reservation.plan.name, *map(str, reservation.plan.inclusions)])],
        ["Personnes", ", ".join(people)],
    ]
    if reservation.expected_arrival_time:
        facts.append(["Heure d'arrivée prévue", f"{reservation.expected_arrival_time:%H:%M}"])
    if reservation.external_reference:
        facts.append(["Votre référence", reservation.external_reference])
    if reservation.guest_requests:
        facts.append(["Vos demandes", reservation.guest_requests])
    prices = None
    if show_prices:
        totals = {}
        for night in nights:
            for tax in night.taxes:
                totals[tax["name"]] = totals.get(tax["name"], Decimal(0)) + Decimal(tax["amount"])
        prices = {
            "currency": code,
            "nights": _nights(nights, code),
            "total_ht": str(money.quantize(reservation.total_ht, code)),
            "taxes": [
                {"name": name, "amount": str(money.quantize(amount, code))}
                for name, amount in totals.items()
            ],
            "total": str(money.quantize(reservation.total, code)),
            "deposit": _deposit(reservation, code),
        }
    return {
        "number": reservation.number,
        "hotel": {
            "name": hotel.name,
            "address": hotel.address,
            "phone": hotel.phone,
            "email": hotel.email,
        },
        "guest": reservation.customer.display_name,
        "facts": facts,
        "prices": prices,
        "terms": _terms(reservation) if show_prices else [],
    }


def is_current(row) -> bool:
    """Le document dit-il encore la même chose que la réservation ?"""
    shown = row.content["prices"] is not None
    return row.content == content_of(row.reservation, show_prices=shown)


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
        last = reservation.confirmations.order_by("-created_at").first()
        if last is not None and last.content == content:
            return last
        letterhead = documents.letterhead(reservation.establishment, documents.CONFIRMATION)
        stored = files.store(
            pdf.render_confirmation(content, letterhead),
            name=f"{reservation.number}.pdf",
            content_type="application/pdf",
        )
        row = Confirmation.objects.create(reservation=reservation, content=content, document=stored)
        audit.record("confirmation.produce", reservation, after={"prices": show_prices})
    return row


def send(reservation_id, *, email="", show_prices=None) -> Confirmation:
    """Met la confirmation à l'envoi ; un document déjà envoyé garde sa trace."""
    with transaction.atomic():
        row = produce(reservation_id, show_prices=show_prices)
        reservation = row.reservation
        recipient = (email or "").strip() or customers.email_of(reservation.customer)
        if not recipient:
            raise Refused("Ce client n'a pas d'e-mail : saisissez-en un.", code="EMAIL_OBLIGATOIRE")
        if row.status == Status.PENDING and row.email == recipient:
            return row  # Double clic : un seul message.
        if row.status != Status.READY:
            row = Confirmation(
                reservation=reservation, content=row.content, document_id=row.document_id
            )
        row.email, row.status, row.next_attempt_at = recipient, Status.PENDING, timezone.now()
        row.save()
        audit.record("confirmation.send", reservation, after={"to": recipient})
        _queue()
    return row


def retry(row_id) -> Confirmation:
    """Nouvel essai demandé par une personne, après l'abandon des essais automatiques."""
    with transaction.atomic():
        row = Confirmation.objects.select_for_update().get(pk=row_id)
        if row.status != Status.FAILED:
            raise Refused("Cet envoi n'est pas en échec.", code="ENVOI_NON_ECHOUE")
        row.status, row.attempts, row.next_attempt_at = Status.PENDING, 0, timezone.now()
        row.save()
        audit.record("confirmation.retry", row.reservation, after={"to": row.email})
        _queue()
    return row


def _queue() -> None:
    organisation_id = str(current().organisation_id)

    def later():
        from ..tasks import deliver_confirmations

        deliver_confirmations.delay(organisation_id=organisation_id)

    transaction.on_commit(later)


def _message(row) -> tuple[str, str]:
    content = row.content
    hotel = content["hotel"]
    signature = "\n".join(v for v in (hotel["name"], hotel["phone"], hotel["email"]) if v)
    return (
        f"{hotel['name']} : confirmation de votre réservation {content['number']}",
        f"Bonjour {content['guest']},\n\n"
        "Votre réservation est confirmée. Vous trouverez le détail dans le document joint.\n\n"
        + "\n".join(f"{label} : {value}" for label, value in content["facts"][:2])
        + f"\n\nAu plaisir de vous accueillir,\n{signature}\n",
    )


def deliver() -> int:
    """Envoie ce qui est dû dans l'organisation du contexte ; un échec n'arrête pas les autres."""
    sent = 0
    now = timezone.now()
    for pk in list(
        Confirmation.objects.filter(status=Status.PENDING, next_attempt_at__lte=now).values_list(
            "pk", flat=True
        )[:50]
    ):
        with transaction.atomic():
            # Une autre tâche l'envoie déjà : on passe.
            row = (
                Confirmation.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("document", "reservation")
                .filter(pk=pk, status=Status.PENDING)
                .first()
            )
            if row is None:
                continue
            subject, body = _message(row)
            attachment = (row.document.name, files.read(row.document), "application/pdf")
            row.attempts += 1
            try:
                mail.deliver(row.email, subject, body, attachments=[attachment])
            except Exception:  # noqa: BLE001 (réseau, serveur, adresse refusée : tout se rejoue)
                logger.warning("Confirmation %s non envoyée (essai %s)", row.pk, row.attempts)
                if row.attempts <= len(DELAYS):
                    row.next_attempt_at = timezone.now() + DELAYS[row.attempts - 1]
                else:
                    row.status, row.next_attempt_at = Status.FAILED, None
            else:
                row.status, row.sent_at, row.next_attempt_at = Status.SENT, timezone.now(), None
                sent += 1
            row.save()
            if row.status != Status.PENDING:
                audit.record("confirmation.result", row.reservation, after={"status": row.status})
                events.emit(
                    "reservation.changed", payload={"reservation_id": str(row.reservation_id)}
                )
    return sent

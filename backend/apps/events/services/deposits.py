"""Échéancier et acomptes d'un dossier (9.4).

Un acompte est un encaissement du Socle rattaché au dossier : jamais un produit (RG-DVS-05).
Ce qui est reçu couvre les échéances dans l'ordre ; rien n'est copié ici, donc un chèque impayé
ou un remboursement rouvre l'échéance de lui-même.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, outgoing
from apps.socle.pdf import _amount
from apps.socle.services import customers, languages, money, payments

from ..models import Booking, DepositReminder, Instalment, Quote
from . import common, quote_documents

ORIGIN = "event_booking"
Status, Kind = Booking.Status, Instalment.Kind
# Tant que l'argent est attendu sous forme d'acompte.
AWAITED = (Status.REQUEST, Status.OPTION, Status.CONFIRMED, Status.RUNNING)
RECEIVED, PARTIAL, LATE, COMING, FINAL = "recue", "partielle", "depassee", "a_venir", "solde"


def contract(booking) -> Quote | None:
    """Version acceptée : le contrat signé."""
    return booking.quotes.filter(status=Quote.Status.ACCEPTED).first()


def plan(booking, quote, today) -> None:
    """Échéancier du contrat signé ; il remplace celui de la version précédente."""
    booking.instalments.all().delete()
    for position, step in enumerate(quote_documents.schedule(quote, quote.terms_copy), start=1):
        due = step["due_on"] and datetime.date.fromisoformat(step["due_on"])
        if step["moment"] != Kind.BALANCE:  # Une date déjà passée vaut le jour de la signature.
            due = max(due or today, today)
        elif Decimal(step["amount"]) == 0:
            continue
        Instalment.objects.create(
            booking=booking,
            position=position,
            kind=step["moment"],
            percent=step["percent"],
            due_on=due,
            amount=step["amount"],
            currency=quote.currency,
        )


# Ce qui est reçu.


def of(booking) -> list:
    return payments.by_origin(ORIGIN, booking.pk)


def _in(payment, amount, currency) -> Decimal:
    """Au taux du jour de l'encaissement, comme le fera son affectation."""
    if payment.currency == currency:
        return amount
    return money.quantize(
        amount * money.rate(payment.currency, currency, payment.received_at), currency
    )


def value(payment, currency) -> Decimal:
    return _in(payment, payments.received(payment), currency)


def total(booking, currency) -> Decimal:
    return sum((value(p, currency) for p in of(booking)), Decimal(0))


def held(booking) -> bool:
    """De l'argent du client n'est ni rendu ni affecté à une facture."""
    return any(payments.available(p) > 0 for p in of(booking))


def states(booking, today, received=None) -> list[dict]:
    """Échéances, chacune avec ce qui la couvre."""
    rows = list(booking.instalments.order_by("position"))
    if not rows:
        return []
    left = total(booking, rows[0].currency) if received is None else received
    found = []
    for row in rows:
        covered = min(max(left, Decimal(0)), row.amount)
        left -= covered
        if covered >= row.amount:
            state = RECEIVED
        elif row.kind == Kind.BALANCE:
            state = FINAL
        elif row.due_on < today:
            state = LATE
        else:
            state = PARTIAL if covered else COMING
        found.append({"row": row, "covered": covered, "left": row.amount - covered, "state": state})
    return found


def missing(booking, today) -> Decimal:
    """Acompte demandé à ce jour et pas encore reçu : il empêche de confirmer (9.3)."""
    return sum(
        (s["left"] for s in states(booking, today) if s["row"].due_on and s["row"].due_on <= today),
        Decimal(0),
    )


def upcoming(establishment_id, today) -> list[dict]:
    """Échéances attendues, les plus anciennes d'abord (E208)."""
    found = []
    rows = Booking.objects.filter(
        establishment_id=establishment_id, status__in=AWAITED, instalments__isnull=False
    )
    for booking in rows.select_related("customer").distinct():
        found += [
            {"booking": booking, **state}
            for state in states(booking, today)
            if state["row"].due_on and state["left"] > 0
        ]
    return sorted(found, key=lambda s: (s["row"].due_on, s["booking"].number))


# Messages du Socle : l'argent arrive, ou repart.


def on_payment(event) -> None:
    data = event.payload
    if data.get("origin_type") != ORIGIN:
        return
    booking = Booking.objects.filter(pk=data["origin_id"]).first()
    if booking is None or str(booking.establishment_id) != data["establishment_id"]:
        return
    common.tell(
        booking.owner_id,
        "events.deposit_reversed" if event.kind == "payment.reversed" else "events.deposit_paid",
        number=booking.number,
        title=booking.title,
        amount=data["amount"],
        currency=data["currency"],
    )
    # Rouverte par un impayé, une échéance passée se signale à nouveau.
    if event.kind == "payment.reversed":
        booking.instalments.update(warned=False)
    common.changed()


def warn() -> int:
    """Le lendemain d'une échéance non reçue, une seule fois (9.4)."""
    from .quotes import today

    latest = timezone.now().date() + datetime.timedelta(days=1)
    late = Instalment.objects.filter(warned=False, due_on__lt=latest, booking__status__in=AWAITED)
    days, count = {}, 0
    for booking_id in list(late.order_by().values_list("booking_id", flat=True).distinct()):
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update(skip_locked=True)
                .filter(pk=booking_id, status__in=AWAITED)
                .first()
            )
            if booking is None:
                continue
            place = booking.establishment_id
            day = days.setdefault(place, today(place))
            for state in states(booking, day):
                row = state["row"]
                if row.warned or state["state"] != LATE:
                    continue
                row.warned = True
                row.save(update_fields=["warned", "updated_at"])
                common.tell(
                    booking.owner_id,
                    "events.deposit_late",
                    number=booking.number,
                    title=booking.title,
                    amount=str(money.quantize(state["left"], row.currency)),
                    currency=row.currency,
                    due=row.due_on.isoformat(),
                )
                count += 1
    return count


# Relance du client.


def remind(instalment_id, *, email="", message="", user_id=None) -> DepositReminder:
    from .quotes import today

    with transaction.atomic():
        booking_id = Instalment.objects.values_list("booking_id", flat=True).get(pk=instalment_id)
        booking = common.locked(Booking, booking_id)
        day = today(booking.establishment_id)
        state = next(
            (s for s in states(booking, day) if s["row"].pk == instalment_id and s["row"].due_on),
            None,
        )
        if state is None or not state["left"] or booking.status not in AWAITED:
            raise Refused("Rien n'est attendu sur cette échéance.", code="ECHEANCE_RECUE")
        recipient = common.text(email) or customers.email_of(booking.customer)
        if not recipient:
            raise Refused("Ce client n'a pas d'e-mail : saisissez-en un.", code="EMAIL_OBLIGATOIRE")
        reminder = DepositReminder(
            booking=booking,
            due_on=state["row"].due_on,
            amount=state["left"],
            currency=state["row"].currency,
            message=common.text(message),
            sent_by_id=user_id,
        )
        outgoing.queue(reminder, recipient)
        reminder.save()
        audit.record(
            "event.deposit_reminded",
            booking,
            after={"due_on": str(reminder.due_on), "amount": str(reminder.amount)},
        )
        _deliver_soon()
        common.changed()
    return reminder


def _deliver_soon() -> None:
    organisation_id = str(current().organisation_id)

    def later():
        from ..tasks import deliver_reminders

        deliver_reminders.delay(organisation_id=organisation_id)

    transaction.on_commit(later)


def _compose(reminder):
    booking = reminder.booking
    if booking.status not in AWAITED:  # Annulé pendant une panne de réseau.
        return None
    say, hotel = languages.say, booking.establishment
    lang = languages.of(booking.customer, hotel)
    due = languages.day(reminder.due_on, lang)
    amount = _amount(reminder.amount, reminder.currency, lang)
    parts = [
        say(lang, "Bonjour,", "Dear guest,"),
        reminder.message,
        say(
            lang,
            f"Pour votre événement {booking.number}, l'acompte de {amount} attendu le {due} ne"
            " nous est pas encore parvenu.",
            f"For your event {booking.number}, the deposit of {amount} due on {due} has not"
            " reached us yet.",
        ),
        say(
            lang,
            "Si vous venez de le régler, ne tenez pas compte de ce message.",
            "If you have just paid it, please disregard this message.",
        ),
        "\n".join(v for v in (hotel.name, hotel.phone, hotel.email) if v),
    ]
    return (
        f"{hotel.name}{say(lang, ' :', ':')} {say(lang, 'acompte', 'deposit')} {booking.number}",
        "\n\n".join(p for p in parts if p) + "\n",
        [],
    )


def _finished(reminder) -> None:
    booking = reminder.booking
    if reminder.status == outgoing.FAILED and booking.status in AWAITED:
        common.tell(
            booking.owner_id,
            "events.reminder_not_sent",
            number=booking.number,
            title=booking.title,
        )
    common.changed()


def deliver() -> int:
    return outgoing.deliver(DepositReminder, _compose, _finished)

"""Confirmer, annuler, terminer un événement (9.3, 9.5 et 12.5).

L'annulation suit le contrat signé, pas les réglages du jour (RG-DVS-06). Sa pénalité est
facturée par le Socle, l'acompte s'y impute, le surplus reste au crédit du client.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, parameters
from apps.socle.models import SalesFamily
from apps.socle.services import invoices, languages, money, payments, taxes

from ..models import Booking, LineFamily, Quote
from . import common, deposits, occupancy, options, quotes, slots

Status = Booking.Status
PENALTY_ORIGIN = "event_penalty"
GUARANTEED_DAYS = "events.guaranteed_days"
# Un contrat signé s'annule avec son barème, même si l'événement n'est pas encore confirmé.
SIGNED = (Status.REQUEST, Status.OPTION, Status.CONFIRMED)


def publish(kind, booking, **more) -> None:
    domain_events.publish(
        f"events.{kind}",
        {
            "booking_id": str(booking.pk),
            "establishment_id": str(booking.establishment_id),
            "number": booking.number,
            "title": booking.title,
            "type": booking.type,
            "customer_id": str(booking.customer_id),
            "starts_on": booking.starts_on.isoformat(),
            "ends_on": booking.ends_on.isoformat(),
            "guests": booking.guaranteed,
            **more,
        },
        producer="events",
    )


# Confirmation.


def confirm(booking_id, *, expected_version, reason="", may_override=False, user_id=None):
    """Contrôle à nouveau l'espace, puis vend : contrat signé et acompte demandé reçus."""
    options.release_due()
    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status not in slots.OPEN:
            raise Refused("Ce dossier ne se confirme pas.", code="CONFIRMATION_IMPOSSIBLE")
        quote = deposits.contract(booking)
        if quote is None:
            raise Refused(
                "Aucun devis accepté : le client doit d'abord donner son accord.",
                code="DEVIS_NON_ACCEPTE",
            )
        if quotes.outdated(quote):
            raise Refused(
                "Les créneaux ont changé depuis l'accord du client : faites-lui accepter une"
                " nouvelle version.",
                code="DEVIS_DEPASSE",
            )
        reason = _unpaid(booking, quote, common.text(reason), may_override)
        lines = list(booking.slots.select_related("space").order_by("starts_at"))
        occupancy.lock(lines)
        for slot in lines:
            occupancy.hold(slot)
        common.apply(
            booking,
            {
                "status": Status.CONFIRMED,
                "option_until": None,
                "option_taken_at": None,
                "option_warned": False,
                "confirmed_at": timezone.now(),
                "confirmed_by_id": user_id,
                "unpaid_reason": reason,
                "guaranteed": quote.guests,
            },
            action="event.confirm",
        )
        publish("booking_confirmed", booking)
    return booking


def _unpaid(booking, quote, reason, may_override) -> str:
    """Motif d'une confirmation sans acompte ; vide quand l'argent demandé est là."""
    left = deposits.missing(booking, quotes.today(booking.establishment_id))
    if not left:
        return ""
    shown = f"{money.quantize(left, quote.currency)} {quote.currency}"
    if not reason:
        raise Refused(
            f"L'acompte demandé n'est pas reçu : il manque {shown}.", code="ACOMPTE_MANQUANT"
        )
    if not may_override:
        raise Refused(
            f"Il manque {shown} : seul un responsable confirme sans acompte.",
            code="ACOMPTE_MANQUANT",
        )
    audit.record("event.confirm_unpaid", booking, after={"missing": shown, "reason": reason[:300]})
    return reason


# Nombre garanti (10.2).


def guaranteed_until(booking) -> datetime.date:
    days = parameters.get(GUARANTEED_DAYS, booking.establishment_id)
    return booking.starts_on - datetime.timedelta(days=days)


def guarantee(booking_id, *, expected_version, guests) -> Booking:
    """Minimum facturé. Passé la date limite, il monte encore dans la capacité, sans baisser."""
    from . import sheets

    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status != Status.CONFIRMED:
            raise Refused("Le nombre garanti se règle sur un événement confirmé.", code="NON_VENDU")
        until = guaranteed_until(booking)
        if guests < booking.guaranteed and quotes.today(booking.establishment_id) > until:
            raise Refused(
                f"Depuis le {until:%d/%m/%Y}, le nombre garanti ne baisse plus.",
                code="GARANTI_FERME",
            )
        # Seuls les créneaux de tout le groupe : une salle d'atelier en reçoit une partie.
        for slot in booking.slots.select_related("space").filter(guests__gte=booking.expected):
            slots.layout_of(slot.space, slot.layout, guests)
        common.apply(booking, {"guaranteed": guests}, action="event.guaranteed")
        sheets.follow_booking(booking)
    return booking


# Annulation.


def penalty(booking, quote, today) -> dict:
    """Tranche du barème signé, à la date de l'événement écrite au contrat."""
    starts_on = datetime.date.fromisoformat(quote.facts["starts_on"])
    days = max((starts_on - today).days, 0)
    step = next(
        (s for s in quote.terms_copy.get("cancellation", ()) if days >= s["from_days"]), None
    )
    if step is None:
        amount, kind, percent = Decimal(0), "", None
    elif step["kind"] == "acompte":
        first = booking.instalments.exclude(kind="apres").order_by("position").first()
        amount, kind, percent = first.amount if first else Decimal(0), step["kind"], None
    else:
        percent = Decimal(step["percent"])
        amount, kind = money.quantize(quote.total * percent / 100, quote.currency), step["kind"]
    return {
        "days": days,
        "kind": kind,
        "percent": percent,
        "amount": min(amount, quote.total),
        "currency": quote.currency,
    }


def _penalty_lines(booking, quote, amount, today) -> list[dict]:
    """La pénalité suit les familles et les taxes du devis, au prorata.

    Le contrat donne un montant taxes comprises, et les taxes ont pu changer depuis : la seconde
    passe retrouve le montant signé, au centime près. Ce centime va au hors taxe.
    """
    shares = defaultdict(Decimal)
    for line in quote.lines.exclude(family=LineFamily.LODGING):
        if line.total_ht > 0:
            shares[line.sales_family] += line.total_ht * amount / quote.total
    found = _priced(booking, quote, shares, today)
    if found["total"] != amount:
        ratio = amount / found["total"]
        shares = {name: share * ratio for name, share in shares.items()}
        found = _priced(booking, quote, shares, today)
    label = f"Pénalité d'annulation {booking.number}"
    if languages.of(booking.customer, booking.establishment) == languages.ENGLISH:
        label += " / Cancellation fee"  # Le français reste (décision 0036).
    names = dict(SalesFamily.objects.filter(code__in=shares).values_list("code", "name"))
    rows = [
        {
            "label": label if len(shares) == 1 else f"{label} ({names[row['family']]})",
            "quantity": 1,
            "unit_price": row["total_ht"],
            "family": row["family"],
            "total_ht": row["total_ht"],
            "total": row["total"],
            "taxes": row["taxes"],
        }
        for row in found["lines"]
    ]
    gap = amount - found["total"]
    largest = max(rows, key=lambda row: row["total_ht"])
    for key in ("unit_price", "total_ht", "total"):
        largest[key] += gap
    return rows


def _priced(booking, quote, shares, today) -> dict:
    return taxes.calculate(
        [
            taxes.Line(quantity=1, unit_price=money.quantize(share, quote.currency), family=name)
            for name, share in sorted(shares.items())
        ],
        establishment_id=booking.establishment_id,
        currency=quote.currency,
        on_date=today,
        customer_id=booking.customer_id,
    )


def settle(booking, invoice) -> None:
    """Déduit les acomptes de la facture ; ce qui dépasse reste au crédit du client."""
    for payment in deposits.of(booking):
        if not payments.can_settle(payment, invoice.customer_id):
            continue  # Versé par un tiers : il reste sur son compte.
        if payments.available(payment) > 0 and payments.balance_due(invoice) > 0:
            payments.allocate(payment.pk, [{"invoice_id": invoice.pk}])
            invoice.refresh_from_db()


def cancel(booking_id, *, expected_version, reason, waive=False, may_override=False) -> Booking:
    """Le client renonce à un contrat signé : l'espace se libère, la pénalité se facture."""
    from . import sheets, tabs

    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        quote = deposits.contract(booking)
        if booking.status not in SIGNED or quote is None:
            raise Refused(
                "Seul un dossier dont le contrat est signé s'annule.", code="ANNULATION_IMPOSSIBLE"
            )
        reason = common.needed(reason, "Dites pourquoi l'événement s'annule.", "MOTIF_OBLIGATOIRE")
        tabs.refuse_used(booking)
        today = quotes.today(booking.establishment_id)
        found = penalty(booking, quote, today)
        amount = found["amount"]
        if waive and amount:
            if not may_override:
                raise Refused("Seul un responsable lève la pénalité.", code="DEROGATION_REFUSEE")
            audit.record(
                "event.penalty_waived", booking, after={"penalty": str(amount), "reason": reason}
            )
            amount = Decimal(0)
        invoice = None
        if amount:
            draft = invoices.create_from_lines(
                establishment_id=booking.establishment_id,
                customer_id=booking.customer_id,
                currency=quote.currency,
                lines=_penalty_lines(booking, quote, amount, today),
                origin_type=PENALTY_ORIGIN,
                origin_id=str(booking.pk),
            )
            invoice = invoices.issue(draft.pk, held=None)
            settle(booking, invoice)
        quotes.booking_lost(booking, reason, keep_contract=True)
        options.drop(
            booking,
            action="event.cancel",
            status=Status.CANCELLED,
            cancelled_at=timezone.now(),
            cancel_reason=reason,
            penalty=amount,
            penalty_invoice_id=invoice and invoice.pk,
        )
        sheets.called_off(booking)
        publish("booking_cancelled", booking, reason=reason, penalty=str(amount))
    return booking


# Fin de l'événement.


def with_return(changes, returned, note) -> dict:
    """Matériel compté au retour ; sans réponse, ce qui était noté reste."""
    if returned is None:
        return changes
    return {
        **changes,
        "returned_at": timezone.now() if returned else None,
        "return_note": common.text(note)[:500],
    }


def finish(booking_id, *, expected_version, present, returned=None, return_note="") -> Booking:
    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status not in (Status.CONFIRMED, Status.RUNNING):
            raise Refused("Seul un événement confirmé se termine.", code="FIN_IMPOSSIBLE")
        if quotes.today(booking.establishment_id) < booking.starts_on:
            raise Refused("L'événement n'a pas encore commencé.", code="FIN_IMPOSSIBLE")
        for quote in booking.quotes.filter(status=Quote.Status.PENDING):
            quotes.unsubmit(quote)
        changes = with_return(
            {"status": Status.FINISHED, "present": present}, returned, return_note
        )
        common.apply(booking, changes, action="event.finish")
    return booking

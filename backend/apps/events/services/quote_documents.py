"""Devis et contrat en PDF, et leur remise par e-mail (9.2 et 9.3).

Le document envoyé est conservé tel quel ; le contrat reprend cette version et l'accord du client.
"""

import datetime
from decimal import Decimal

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, outgoing
from apps.socle.services import documents, languages, money

from .. import pdf
from ..models import LineFamily, Quote, QuoteSending
from . import common, offers

Status = Quote.Status


def language_of(quote) -> str:
    return languages.of(quote.booking.customer, quote.booking.establishment)


def schedule(quote, terms) -> list[dict]:
    """Acomptes en montants : chacun s'arrondit, le reste réel se règle après l'événement."""
    left, rows = quote.total, []
    starts_on = datetime.date.fromisoformat(quote.facts["starts_on"])
    for step in terms["schedule"]:
        amount = min(
            money.quantize(quote.total * Decimal(step["percent"]) / 100, quote.currency), left
        )
        left -= amount
        due = starts_on - datetime.timedelta(days=step["days"]) if step["days"] else None
        rows.append({**step, "amount": str(amount), "due_on": due.isoformat() if due else None})
    rows.append(
        {"percent": None, "moment": "apres", "days": None, "amount": str(left), "due_on": None}
    )
    return rows


def content(quote, lines) -> dict:
    booking = quote.booking
    hotel = booking.establishment
    terms = quote.terms_copy or (offers.copy_of(quote.terms) if quote.terms else {})
    return {
        "language": language_of(quote),
        "hotel": {key: getattr(hotel, key) for key in ("name", "address", "phone", "email")},
        "number": booking.number,
        "version": quote.number,
        "day": _day(quote, quote.sent_at),
        "valid_until": quote.valid_until.isoformat() if quote.valid_until else "",
        "currency": quote.currency,
        "guests": quote.guests,
        "note": quote.note,
        "client": quote.client,
        "facts": quote.facts,
        "lines": [
            {
                "family": line.family,
                "label": line.label,
                "package": line.package,
                "on_date": line.on_date.isoformat() if line.on_date else "",
                "per_person": line.per_person,
                "quantity": str(line.count),
                "unit_price": str(line.unit_price),
                "discount": str(line.discount_percent),
                "total_ht": str(line.total_ht),
                "total": str(line.total),
                "lodging": line.family == LineFamily.LODGING,
            }
            for line in lines
        ],
        "taxes": quote.taxes,
        "total_ht": str(quote.total_ht),
        "total": str(quote.total),
        "total_lodging": str(quote.total_lodging),
        "terms": {**terms, "schedule": schedule(quote, terms)} if terms else {},
    }


def _day(quote, moment) -> str:
    if moment is None:
        return ""
    return moment.astimezone(common.zone(quote.booking.establishment_id)).date().isoformat()


def _render(quote, lines, *, mention="", agreement=None) -> bytes:
    letterhead = documents.letterhead(
        quote.booking.establishment, documents.EVENT_QUOTE, language_of(quote)
    )
    return pdf.render(content(quote, lines), letterhead, mention=mention, agreement=agreement)


def name(quote, kind="devis") -> str:
    return f"{kind}-{quote.booking.number}-v{quote.number}.pdf"


def keep(quote, lines):
    """Le document remis au client, produit une seule fois."""
    return files.store(_render(quote, lines), name=name(quote), content_type="application/pdf")


def document(quote) -> bytes:
    """Celui qui a été envoyé, sinon un projet."""
    from . import quotes

    if quote.document_id:
        return files.read(quote.document)
    if quote.status not in quotes.OPEN:
        raise Refused("Ce document a été effacé avec la fiche du client.", code="DOCUMENT_EFFACE")
    quote.facts, quote.client = quotes._facts(quote.booking), quotes._client(quote.booking)
    return _render(quote, _lines(quote), mention=pdf.DRAFT)


def _lines(quote) -> list:
    lines = list(quote.lines.order_by("position"))
    for line in lines:
        line.quote = quote
    return lines


def contract(quote):
    """Contrat de la version acceptée : devis, échéancier, barème, règles, accord du client."""
    signed = quote.agreement_kind == Quote.Agreement.SIGNATURE
    zone = common.zone(quote.booking.establishment_id)
    agreement = {
        "name": quote.accepted_name,
        "at": quote.accepted_at.astimezone(zone).isoformat(timespec="minutes"),
        "signature": files.read(quote.agreement) if signed else None,
        "sha256": quote.document_sha256,
    }
    made = _render(quote, _lines(quote), agreement=agreement)
    return files.store(made, name=name(quote, "contrat"), content_type="application/pdf")


# Remise par e-mail.


def deliver_soon() -> None:
    organisation_id = str(current().organisation_id)

    def later():
        from ..tasks import deliver_quotes

        deliver_quotes.delay(organisation_id=organisation_id)

    transaction.on_commit(later)


def _compose(sending):
    quote = sending.quote
    # Remplacé, refusé ou expiré pendant une panne de réseau : le message n'a plus lieu d'être.
    if quote.status != Status.SENT or not quote.document_id:
        return None
    lang, say = language_of(quote), languages.say
    hotel, number = quote.booking.establishment, quote.booking.number
    until = languages.day(quote.valid_until, lang)
    text = say(
        lang,
        f"Veuillez trouver ci-joint notre devis {number}, valable jusqu'au {until}.",
        f"Please find attached our quote {number}, valid until {until}.",
    )
    if quote.number > 1:
        text += " " + say(
            lang,
            f"Cette version {quote.number} remplace la précédente.",
            f"This version {quote.number} replaces the previous one.",
        )
    parts = [
        say(lang, "Bonjour,", "Dear guest,"),
        sending.message,
        text,
        "\n".join(v for v in (hotel.name, hotel.phone, hotel.email) if v),
    ]
    return (
        f"{hotel.name}{say(lang, ' :', ':')} {say(lang, 'devis', 'quote')} {number}",
        "\n\n".join(p for p in parts if p) + "\n",
        [(name(quote), files.read(quote.document), "application/pdf")],
    )


def _finished(sending) -> None:
    quote = sending.quote
    booking = quote.booking
    audit.record("event_quote.send_result", quote, after={"status": sending.status})
    if sending.status == outgoing.FAILED and quote.status == Status.SENT:
        common.tell(
            booking.owner_id,
            "events.quote_not_sent",
            number=booking.number,
            title=booking.title,
            version=quote.number,
        )
    common.changed()


def deliver() -> int:
    return outgoing.deliver(QuoteSending, _compose, _finished)

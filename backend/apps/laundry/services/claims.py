"""Perte ou dommage sur le linge d'un client (7.5) : déclaration, décision, réduction.

La réduction passe par le document qui a facturé : une charge négative sur le séjour, ou un avoir
du Socle. Elle ne dépasse ni ce que la ligne a coûté, ni le plafond de l'établissement.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, notifications, parameters
from apps.socle.services import invoices, money

from ..models import Claim, Ticket
from . import common, tickets

Outcome, Status = Claim.Outcome, Ticket.Status
STEP = Decimal("0.0001")


def declare(ticket_id, *, expected_version, line_id, kind, quantity, declaration) -> Claim:
    declaration = common.needed(declaration, "Décrivez ce qui s'est passé.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ticket = tickets._at(
            ticket_id, (Status.PROCESSING, Status.READY, Status.DISPUTED), expected_version
        )
        line = ticket.lines.get(pk=line_id, withdrawn=False)
        done = line.claims.aggregate(n=Sum("quantity"))["n"] or 0
        if quantity > line.quantity - done:
            raise Refused(
                f"{line.name} : {line.quantity - done} pièce(s) au plus sans réclamation.",
                code="QUANTITE_INVALIDE",
            )
        claim = Claim.objects.create(
            ticket=ticket,
            line=line,
            kind=kind,
            quantity=quantity,
            declaration=declaration,
            created_by_id=current().user_id,
        )
        ticket.status = Status.DISPUTED
        tickets._saved(
            ticket,
            "claim",
            after={"article": line.name, "kind": kind, "quantity": quantity, "text": declaration},
        )
        notifications.notify_holders(
            tickets.ADJUST,
            ticket.establishment_id,
            "laundry.ticket_claim",
            number=ticket.number,
            article=line.name,
        )
    return claim


def reducible(line) -> Decimal:
    """Ce qui reste à réduire sur cette ligne, taxes comprises."""
    return line.total - sum((c.amount for c in line.claims.all() if c.amount), Decimal(0))


def _reduce(claim, amount, reason) -> Decimal:
    """Réduit la ligne ; renvoie le montant exact porté sur la pièce."""
    ticket, line = claim.ticket, claim.line
    left = reducible(line)
    if amount > left:
        raise Refused(
            f"La réduction ne dépasse pas ce que la ligne a coûté : "
            f"{money.quantize(left, ticket.currency)} {ticket.currency}.",
            code="REDUCTION_TROP_FORTE",
        )
    cap = parameters.get(tickets.CLAIM_CAP, ticket.establishment_id)
    if cap and amount > cap:
        raise Refused(
            f"Le plafond de dédommagement de l'établissement est de {cap} {ticket.currency}.",
            code="PLAFOND_DEDOMMAGEMENT",
        )
    ratio = amount / line.total
    if ticket.settlement == Ticket.Settlement.DIRECT:
        if ticket.invoice_id is None:
            raise Refused(
                "Facturez d'abord le ticket : la réduction est un avoir.",
                code="TICKET_NON_FACTURE",
            )
        original = ticket.invoice.lines.get(position=_rank(ticket, line))
        # Tout ce qui reste se crédite sans quantité : le dernier avoir tombe juste.
        quantity = None if amount == left else (line.quantity * ratio).quantize(STEP)
        claim.credit_note = invoices.credit(
            ticket.invoice_id,
            reason=reason,
            lines=[{"line_id": original.pk, "quantity": quantity}],
        )
        return claim.credit_note.total
    parts = [
        {**tax, "amount": money.quantize(Decimal(tax["amount"]) * ratio, ticket.currency)}
        for tax in line.taxes
    ]
    hotel = common.stays(ticket.establishment_id)
    if hotel is None:
        raise Refused("L'hébergement n'est pas actif ici.", code="SEJOUR_NON_IMPUTABLE")
    hotel.reduce(
        ticket.stay_ref,
        posted=str(line.pk),
        origin=tickets.CHARGE,
        currency=ticket.currency,
        line={
            "reference": str(claim.pk),
            "label": f"Réduction : {tickets.label(ticket, line)}",
            "quantity": Decimal(1),
            "total": amount,
            "total_ht": amount - sum((tax["amount"] for tax in parts), Decimal(0)),
            "taxes": parts,
        },
        reason=reason,
    )
    return amount


def _rank(ticket, line) -> int:
    """Rang de la ligne sur la facture, écrite dans l'ordre des lignes en vigueur."""
    return [row.pk for row in tickets._live(ticket)].index(line.pk) + 1


def decide(claim_id, *, outcome, decision, amount=None) -> Claim:
    decision = common.needed(decision, "Expliquez la décision.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ticket_id = Claim.objects.values_list("ticket_id", flat=True).get(pk=claim_id)
        ticket = tickets._at(ticket_id, (Status.DISPUTED,))
        claim = Claim.objects.select_for_update().get(pk=claim_id)
        claim.ticket = ticket
        if claim.outcome:
            raise Refused("Cette réclamation est déjà décidée.", code="RECLAMATION_DECIDEE")
        user_id = current().user_id
        if outcome == Outcome.REDUCTION:
            if claim.created_by_id == user_id:
                raise Refused(
                    "Vous avez déclaré cette réclamation : une autre personne accorde la "
                    "réduction.",
                    code="PROPRE_DECLARATION",
                )
            amount = money.quantize(amount or Decimal(0), ticket.currency)
            if amount <= 0:
                raise Refused("Indiquez le montant de la réduction.", code="MONTANT_OBLIGATOIRE")
            claim.amount = _reduce(claim, amount, decision)
        claim.outcome, claim.decision = outcome, decision
        claim.decided_at, claim.decided_by_id = timezone.now(), user_id
        claim.save()
        ticket.version += 1
        ticket.save()
        audit.record(
            "laundry_ticket.decide",
            ticket,
            after={
                "article": claim.line.name,
                "outcome": outcome,
                "amount": None if claim.amount is None else str(claim.amount),
                "decision": decision,
            },
        )
        common.changed()
    return claim

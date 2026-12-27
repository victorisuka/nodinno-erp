"""Compte de l'événement : prévu, réel, suppléments, acomptes, puis facture finale (10.5).

Les prix sont ceux du devis signé. Une ligne par personne suit le nombre facturé : le plus grand
du nombre garanti et des personnes venues (RG-EXE-01). Les taxes viennent du Socle, à la date
de la facture. L'hébergement, facturé par l'hôtel, n'y est que cité (RG-EXE-03).
"""

from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.services import invoices, payments, taxes

from ..models import Booking, LineFamily, ResourceUse, Supplement
from . import common, deposits, offers, outcome, quotes, tabs

Status = Booking.Status
ORIGIN = "event_invoice"
OPEN = (Status.CONFIRMED, Status.RUNNING, Status.FINISHED)
ZERO = Decimal(0)


def billed_guests(booking) -> int:
    return max(booking.guaranteed or 0, booking.present or 0)


def needs_return(booking) -> bool:
    """Du matériel est sorti et personne n'a dit qu'il est revenu (10.6)."""
    if booking.returned_at:
        return False
    return ResourceUse.objects.filter(slot__booking=booking).exists()


def _open(booking_id) -> Booking:
    booking = common.locked(Booking, booking_id)
    if booking.status not in OPEN:
        raise Refused(
            "Le compte s'ouvre à la confirmation et se ferme avec la facture.", code="COMPTE_FERME"
        )
    return booking


def _calculate(booking, currency, rows) -> dict:
    return taxes.calculate(
        [
            taxes.Line(
                quantity=row["count"],
                unit_price=row["unit_price"],
                family=row["sales_family"],
                discount_percent=row["discount_percent"],
                label=row["label"],
            )
            for row in rows
        ],
        establishment_id=booking.establishment_id,
        currency=currency,
        on_date=quotes.today(booking.establishment_id),
        customer_id=booking.customer_id,
    )


def view(booking) -> dict | None:
    """Ce que la facture dira si on l'émet maintenant ; vide sans contrat signé."""
    quote = deposits.contract(booking)
    if quote is None:
        return None
    guests, rows, lodging = billed_guests(booking) or quote.guests, [], []
    for line in quote.lines.order_by("position"):
        line.quote = quote
        row = {
            "supplement": None,
            "label": line.label,
            "on_date": line.on_date,
            "per_person": line.per_person,
            "sales_family": line.sales_family,
            "unit_price": line.unit_price,
            "discount_percent": line.discount_percent,
            "planned": line.count,
            "planned_ht": line.total_ht,
            "group": line.family,
            "cost": line.cost,
            "count": line.quantity * guests if line.per_person else line.quantity,
        }
        (lodging if line.family == LineFamily.LODGING else rows).append(row)
    for extra in booking.supplements.order_by("on_date", "created_at"):
        rows.append(
            {
                "supplement": extra,
                "label": extra.label,
                "on_date": extra.on_date,
                "per_person": False,
                "sales_family": extra.sales_family,
                "unit_price": extra.unit_price,
                "discount_percent": ZERO,
                "planned": ZERO,
                "planned_ht": ZERO,
                "group": "supplement",
                "cost": extra.cost,
                "count": extra.quantity,
            }
        )
    result = _calculate(booking, quote.currency, rows)
    for row, computed in zip(rows, result["lines"], strict=True):
        row.update({key: computed[key] for key in ("total_ht", "total", "discount", "taxes")})
    _add_tabs(rows, result, tabs.priced_lines(tabs.charges(booking), quote.currency))
    paid = deposits.total(booking, quote.currency)
    if booking.invoice_id:
        left = payments.balance_due(booking.invoice)
    else:
        left = result["total"] - paid
    return {
        "quote": quote,
        "guests": guests,
        "lines": rows,
        "lodging": lodging,
        "taxes": result["taxes"],
        "total_ht": result["total_ht"],
        "total_tax": result["total_tax"],
        "total": result["total"],
        "deposits": deposits.of(booking),
        "paid": paid,
        "left": left,
    }


def _add_tabs(rows, result, consumed) -> None:
    """Additions du point de vente : déjà calculées, elles s'ajoutent telles quelles (10.4)."""
    totals = {(tax["code"], Decimal(tax["rate"])): tax for tax in result["taxes"]}
    for line in consumed:
        rows.append(
            {
                "supplement": None,
                "label": line["label"],
                "on_date": None,
                "per_person": False,
                "sales_family": line["family"],
                "unit_price": line["unit_price"],
                "discount_percent": ZERO,
                "planned": ZERO,
                "planned_ht": ZERO,
                "group": "consommation",
                "cost": None,
                "count": line["quantity"],
                **{key: line[key] for key in ("total_ht", "total", "discount", "taxes")},
            }
        )
        for tax in line["taxes"]:
            key = (tax["code"], Decimal(tax["rate"]))
            if key not in totals:
                totals[key] = {**tax, "rate": key[1], "amount": ZERO}
                result["taxes"].append(totals[key])
            totals[key]["amount"] += tax["amount"]
        result["total_ht"] += line["total_ht"]
        result["total"] += line["total"]
    result["total_tax"] = result["total"] - result["total_ht"]


# Suppléments.


def add_supplement(booking_id, *, user_id=None, **values) -> Supplement:
    with transaction.atomic():
        booking = _open(booking_id)
        row = Supplement.objects.create(
            booking=booking,
            label=common.needed(
                values["label"], "Décrivez ce qui a été ajouté.", "LIBELLE_OBLIGATOIRE"
            ),
            on_date=values.get("on_date"),
            quantity=values["quantity"],
            unit_price=values["unit_price"],
            sales_family=offers.sales_family(values["sales_family"]),
            cost=values.get("cost"),
            created_by_id=user_id,
        )
        audit.record("event.supplement_added", booking, after=_trace(row))
        common.changed()
    return row


def remove_supplement(supplement_id) -> None:
    with transaction.atomic():
        booking_id = Supplement.objects.values_list("booking_id", flat=True).get(pk=supplement_id)
        booking = _open(booking_id)
        row = common.locked(Supplement, supplement_id)
        audit.record("event.supplement_removed", booking, before=_trace(row))
        row.delete()
        common.changed()


def _trace(row) -> dict:
    return {
        "label": row.label,
        "quantity": str(row.quantity),
        "unit_price": str(row.unit_price),
    }


def correct(booking_id, *, expected_version, present, returned=None, return_note="") -> Booking:
    """Personnes venues, recomptées avant la facture."""
    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status != Status.FINISHED:
            raise Refused(
                "Les personnes venues se corrigent entre la fin et la facture.", code="COMPTE_FERME"
            )
        changes = outcome.with_return({"present": present}, returned, return_note)
        common.apply(booking, changes, action="event.present")
    return booking


# Facture finale.


def invoice(booking_id, *, expected_version, expected_total) -> Booking:
    """Émet la facture, y affecte les acomptes et clôt le dossier.

    `expected_total` : le total que la personne a sous les yeux. Une taxe ou un supplément changé
    entre-temps se relit avant d'émettre une pièce qui ne se modifie plus.
    """
    from . import review

    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status != Status.FINISHED:
            raise Refused(
                "La facture finale s'émet une fois l'événement terminé.", code="FACTURE_IMPOSSIBLE"
            )
        if needs_return(booking):
            raise Refused(
                "Le matériel de l'événement n'est pas noté comme rendu : comptez-le d'abord.",
                code="MATERIEL_NON_RENDU",
            )
        tabs.refuse_open(booking)
        found = view(booking)
        if found["total"] != expected_total:
            raise Refused(
                f"Le total est maintenant de {found['total']} {found['quote'].currency} :"
                " relisez le compte avant d'émettre.",
                code="TOTAL_CHANGE",
            )
        issued = None
        if found["total"] > 0:
            draft = invoices.create_from_lines(
                establishment_id=booking.establishment_id,
                customer_id=booking.customer_id,
                currency=found["quote"].currency,
                lines=_lines(found),
                origin_type=ORIGIN,
                origin_id=str(booking.pk),
            )
            issued = invoices.issue(draft.pk, held=None)
            outcome.settle(booking, issued)
        common.apply(
            booking,
            {"status": Status.CLOSED, "invoice_id": issued and issued.pk},
            action="event.close",
        )
        # Arrêté ici, hors du journal : les coûts ne se lisent qu'avec leur droit.
        booking.review = review.frozen(review.of(booking, found))
        booking.save(update_fields=["review"])
        outcome.publish(
            "booking_closed",
            booking,
            invoice_id=str(issued.pk) if issued else None,
            total=str(found["total"]),
            currency=found["quote"].currency,
        )
    return booking


def _lines(found) -> list[dict]:
    rows = [
        {
            "label": row["label"],
            "quantity": row["count"],
            "unit_price": row["unit_price"],
            "family": row["sales_family"],
            "total_ht": row["total_ht"],
            "total": row["total"],
            "discount_amount": row["discount"],
            "taxes": row["taxes"],
        }
        for row in found["lines"]
    ]
    return rows + [
        {
            "label": f"{row['label'][:160]} (facturé par l'hôtel)",
            "quantity": row["count"],
            "unit_price": ZERO,
            "family": row["sales_family"],
            "total_ht": ZERO,
            "total": ZERO,
        }
        for row in found["lodging"]
    ]


def reopen(booking) -> None:
    """Facture entièrement annulée par un avoir : le compte se corrige et se refacture."""
    invoice = booking.invoice
    if invoice is None or invoice.status != invoice.Status.CANCELLED:
        raise Refused(
            "La facture est émise : corrigez-la par un avoir avant de rouvrir le compte.",
            code="REPRISE_IMPOSSIBLE",
        )
    booking.review = {}
    common.apply(
        booking, {"status": Status.FINISHED, "invoice_id": None}, action="event.account_reopened"
    )

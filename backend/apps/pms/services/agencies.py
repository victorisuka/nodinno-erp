"""Agences et commissions (spécifications du PMS, 9.1, 9.3 et 9.4 ; lot P-L9).

La commission est due à l'agence, jamais montrée au client. Elle se calcule au départ sur le
prix réellement facturé, net des avoirs (RG-AGE-01) ; un avoir ultérieur la recalcule. Une
commission payée est figée par la base : la correction est un ajustement (RG-AGE-03).
"""

from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, parameters
from apps.socle.models import Customer
from apps.socle.services import customers, invoices, money

from ..models import (
    Agency,
    AgencyRate,
    Charge,
    Commission,
    Folio,
    RatePlan,
    Reservation,
    RoomType,
)
from . import pricing, rooms

Status = Commission.Status
HUNDRED = Decimal(100)
ROOM_BASIS = "hebergement"


def save_agency(
    *, customer_id, commission_percent, on_penalty=False, conditions="", active=True, rates=()
) -> Agency:
    """Crée ou met à jour les conditions d'une agence, avec ses taux particuliers."""
    customer = customers.resolve(customer_id)
    if customer.category != Customer.Category.AGENCY:
        raise Refused("Choisissez un client de catégorie « agence ».", code="CLIENT_PAS_AGENCE")
    seen = set()
    for rate in rates:
        key = (str(rate.get("plan_id") or ""), str(rate.get("room_type_id") or ""))
        if key == ("", ""):
            raise Refused("Un taux particulier vise un plan, un type, ou les deux.")
        if key in seen:
            raise Refused("Deux taux particuliers visent le même plan et le même type.")
        seen.add(key)
    with transaction.atomic():
        agency = Agency.objects.select_for_update().filter(customer=customer).first()
        before = _snapshot(agency) if agency else None
        agency = agency or Agency(customer=customer)
        agency.commission_percent = Decimal(commission_percent)
        agency.on_penalty, agency.conditions, agency.active = on_penalty, conditions, active
        agency.save()
        agency.rates.all().delete()
        for rate in rates:
            plan = RatePlan.objects.get(pk=rate["plan_id"]) if rate.get("plan_id") else None
            room_type = (
                RoomType.objects.get(pk=rate["room_type_id"]) if rate.get("room_type_id") else None
            )
            if plan and room_type and plan.establishment_id != room_type.establishment_id:
                raise Refused("Ce plan et ce type ne sont pas du même établissement.")
            AgencyRate.objects.create(
                agency=agency, plan=plan, room_type=room_type, percent=Decimal(rate["percent"])
            )
        audit.record("agency.save", agency, before=before, after=_snapshot(agency))
    return agency


def _snapshot(agency) -> dict:
    return {
        "percent": str(agency.commission_percent),
        "on_penalty": agency.on_penalty,
        "active": agency.active,
        "rates": [
            {
                "plan": str(r.plan_id or ""),
                "room_type": str(r.room_type_id or ""),
                "percent": str(r.percent),
            }
            for r in agency.rates.all()
        ],
    }


def percent_for(agency, reservation) -> Decimal:
    """Le taux le plus précis : plan et type, puis plan, puis type, puis taux de l'agence."""
    rates = {(r.plan_id, r.room_type_id): r.percent for r in agency.rates.all()}
    for key in (
        (reservation.plan_id, reservation.room_type_id),
        (reservation.plan_id, None),
        (None, reservation.room_type_id),
    ):
        if key in rates:
            return rates[key]
    return agency.commission_percent


def _agency_of(reservation) -> Agency | None:
    if not reservation.agent_id:
        return None
    return Agency.objects.filter(
        customer_id=customers.resolve(reservation.agent_id).pk, active=True
    ).first()


def _base(reservation, agency) -> Decimal:
    """Hors taxe réellement facturé : hébergement seul, ou tout le séjour (paramètre)."""
    if reservation.status == Reservation.Status.CHECKED_OUT:
        pieces = Folio.objects.filter(
            stay__reservation=reservation, invoice__isnull=False
        ).values_list("invoice_id", flat=True)
    elif agency.on_penalty and reservation.penalty_invoice_id:
        pieces = [reservation.penalty_invoice_id]
    else:
        pieces = []
    basis = parameters.get("pms.commission_basis", establishment_id=reservation.establishment_id)
    total = Decimal(0)
    for invoice_id in pieces:
        for family, amount in invoices.net_by_family(invoice_id).items():
            if basis != ROOM_BASIS or family == pricing.ROOM_FAMILY:
                total += amount
    return max(total, Decimal(0))


def _publish(due, change) -> None:
    """`change` : ce que ce fait ajoute ou retire à la commission due."""
    reservation, agency = due.reservation, due.agency.customer
    domain_events.publish(
        "commission.calculated",
        {
            "commission_id": str(due.pk),
            "reservation_id": str(reservation.pk),
            "reservation_number": reservation.number,
            "establishment_id": str(reservation.establishment_id),
            "agency_customer_id": str(agency.pk),
            "customer_number": agency.number,
            "customer_name": agency.display_name,
            "kind": due.kind,
            "status": due.status,
            "amount": str(due.amount),
            "change": str(change),
            "currency": due.currency,
            "business_date": rooms.today(reservation.establishment_id).isoformat(),
        },
        producer="pms",
        version=2,
    )


def sync(reservation) -> Commission | None:
    """Accorde les commissions d'une réservation au montant facturé ; rejouable sans effet."""
    with transaction.atomic():
        rows = list(
            Commission.objects.select_for_update()
            .filter(reservation=reservation)
            .order_by("created_at")
        )
        main = next((r for r in rows if r.kind == Commission.Kind.COMMISSION), None)
        if main is not None and main.status == Status.CANCELLED:
            return None  # Annulée par une personne : un avoir ne la fait pas revivre.
        agency = main.agency if main else _agency_of(reservation)
        if agency is None:
            return None
        percent = main.percent if main else percent_for(agency, reservation)
        base = _base(reservation, agency)
        expected = money.quantize(base * percent / HUNDRED, reservation.currency)
        paid = sum((r.amount for r in rows if r.status == Status.PAID), Decimal(0))
        due = next((r for r in rows if r.status == Status.DUE), None)
        remaining = expected - paid
        if due is not None:
            if due.amount == remaining:
                return due
            before, change = {"amount": str(due.amount)}, remaining - due.amount
            due.base, due.amount = base, remaining
            if not remaining:
                due.status, due.reason = Status.CANCELLED, "Plus rien à commissionner"
            due.save()
            audit.record(
                "commission.recompute", due, before=before, after={"amount": str(remaining)}
            )
        elif remaining:
            due = Commission.objects.create(
                agency=agency,
                reservation=reservation,
                kind=Commission.Kind.ADJUSTMENT if main else Commission.Kind.COMMISSION,
                base=base,
                percent=percent,
                amount=remaining,
                currency=reservation.currency,
                reason="Facture corrigée par un avoir" if main else "",
            )
            audit.record("commission.create", due, after={"amount": str(remaining)})
            change = remaining
        else:
            return None
        _publish(due, change)
    return due


def on_credit_note(event) -> None:
    """Lecteur de `credit_note.issued` : un avoir change le prix réellement facturé."""
    invoice_id = event.payload["original_invoice_id"]
    for reservation in Reservation.objects.filter(
        Q(penalty_invoice_id=invoice_id) | Q(stay__folios__invoice_id=invoice_id),
        commissions__isnull=False,
    ).distinct():
        sync(reservation)


def settle(commission_ids, *, settlement, reference="") -> list[Commission]:
    """Commissions réglées : versement à l'agence, ou déduction sur ce qu'elle nous verse."""
    if settlement not in Commission.Settlement.values:
        raise Refused("Mode de règlement inconnu.")
    with transaction.atomic():
        rows = list(
            Commission.objects.select_for_update().filter(pk__in=commission_ids).order_by("pk")
        )
        if not rows or len(rows) != len(set(commission_ids)):
            raise Refused("Choisissez des commissions de cet établissement.")
        if any(r.status != Status.DUE for r in rows):
            raise Refused("Une commission choisie n'est plus à payer.", code="COMMISSION_FERMEE")
        if len({r.agency_id for r in rows}) > 1:
            raise Refused("Réglez une seule agence à la fois.")
        for row in rows:
            row.status, row.paid_at = Status.PAID, timezone.now()
            row.settlement, row.settlement_reference = settlement, reference.strip()[:100]
            row.save()
            audit.record(
                "commission.pay",
                row,
                before={"status": Status.DUE},
                after={"status": Status.PAID, "amount": str(row.amount), "mode": settlement},
            )
    return rows


def cancel(commission_id, *, reason) -> Commission:
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        row = Commission.objects.select_for_update().get(pk=commission_id)
        if row.status != Status.DUE:
            raise Refused("Cette commission n'est plus à payer.", code="COMMISSION_FERMEE")
        row.status, row.reason = Status.CANCELLED, reason[:200]
        row.save()
        audit.record("commission.cancel", row, after={"reason": reason})
        _publish(row, -row.amount)
    return row


def by_source(establishment_id, start, end) -> list[dict]:
    """Rapport par source et par apporteur (9.3).

    Nuits et chiffre : séjours partis sur la période. Annulations et non-présentations :
    réservations fermes dont l'arrivée tombe dans la période.
    """
    rows = {}

    def row(reservation):
        key = (reservation.source_id, reservation.agent_id)
        return rows.setdefault(
            key,
            {
                "source": reservation.source.name,
                "agent": reservation.agent.display_name if reservation.agent_id else "",
                "currency": reservation.currency,
                "nights": 0,
                "revenue": Decimal(0),
                "by_type": defaultdict(Decimal),
                "reservations": 0,
                "cancelled": 0,
                "no_shows": 0,
                "commission_due": Decimal(0),
                "commission_paid": Decimal(0),
            },
        )

    base = Reservation.objects.filter(establishment_id=establishment_id).select_related(
        "source", "agent", "room_type"
    )
    S = Reservation.Status
    departed = base.filter(status=S.CHECKED_OUT, departure__gte=start, departure__lte=end)
    nights = defaultdict(lambda: [0, Decimal(0)])
    for reservation_id, total in Charge.objects.filter(
        stay__reservation__in=departed, origin=Charge.Origin.NIGHT
    ).values_list("stay__reservation_id", "total_ht"):
        nights[reservation_id][0] += 1
        nights[reservation_id][1] += total
    for reservation in departed:
        entry, (count, total) = row(reservation), nights[reservation.pk]
        entry["nights"] += count
        entry["revenue"] += total
        entry["by_type"][reservation.room_type.code] += total
    # Une option jamais confirmée (sans règles copiées) n'est pas une réservation perdue.
    arriving = base.filter(arrival__gte=start, arrival__lte=end).exclude(policy={})
    for reservation in arriving:
        entry = row(reservation)
        entry["reservations"] += 1
        entry["cancelled"] += reservation.status == S.CANCELLED
        entry["no_shows"] += reservation.status == S.NO_SHOW
    for commission in (
        Commission.objects.filter(reservation__establishment_id=establishment_id)
        .filter(
            Q(reservation__in=departed)
            | Q(reservation__in=arriving.filter(status__in=[S.CANCELLED, S.NO_SHOW]))
        )
        .select_related("reservation__source", "reservation__agent")
    ):
        entry = row(commission.reservation)
        if commission.status == Status.PAID:
            entry["commission_paid"] += commission.amount
        elif commission.status == Status.DUE:
            entry["commission_due"] += commission.amount
    return sorted(rows.values(), key=lambda r: (r["source"], r["agent"]))

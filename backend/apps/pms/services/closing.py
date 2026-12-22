"""Clôture de journée et rapports (spécifications du PMS, section 11 ; lot P-L8).

La date d'exploitation n'avance qu'à la clôture (RG-PMS-04). La clôture est atomique : tout
est posté, le rapport est figé et la date avance, ou rien ne change (RG-CLO-01). Une journée
clôturée ne se rouvre pas (la base le refuse) ; une erreur se corrige sur la journée en cours.
Les rapports d'une journée passée se lisent sur son rapport figé (RG-CLO-06).
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Notification
from apps.core.services import audit, domain_events, events, notifications
from apps.socle.services import cash, customers, money, payments

from ..models import Charge, Closure, Folio, Reservation, Room, Stay
from . import alerts, credit, folios, housekeeping, rooms

Status = Reservation.Status
DAY = datetime.timedelta(days=1)
RATIO = Decimal("0.0001")


def _ratio(numerator, denominator) -> Decimal:
    return (
        (Decimal(numerator) / Decimal(denominator)).quantize(RATIO) if denominator else Decimal(0)
    )


def checks(establishment_id) -> dict:
    """Contrôles avant clôture (11.2) : points bloquants et avertissements."""
    day = rooms.today(establishment_id)
    clock = rooms.clock_day(establishment_id)
    reservations = Reservation.objects.filter(establishment_id=establishment_id).select_related(
        "room"
    )
    blockers, warnings = [], []
    if day > clock:
        blockers.append(f"La journée du {day:%d/%m/%Y} n'est pas encore commencée.")
    for r in reservations.filter(status__in=[Status.OPTION, Status.CONFIRMED], arrival__lte=day):
        blockers.append(
            f"Arrivée non traitée : {r.number} (enregistrer, annuler ou déclarer non présentée)."
        )
    for r in reservations.filter(status=Status.CHECKED_IN, departure__lte=day):
        room = r.room.number if r.room_id else "?"
        blockers.append(
            f"Départ non enregistré : {r.number}, chambre {room} (enregistrer ou prolonger)."
        )
    for session in cash.open_sessions(establishment_id).select_related("register"):
        blockers.append(f"Caisse encore ouverte : {session.register.name} (RG-CLO-03).")
    if clock > day:
        late = (clock - day).days
        warnings.append(
            f"Clôture en retard : {late} journées à clôturer depuis le {day:%d/%m/%Y}."
            if late > 1
            else f"La journée du {day:%d/%m/%Y} attend sa clôture."
        )
    for r in reservations.filter(status=Status.CHECKED_OUT, departure=day):
        due = sum(
            (
                payments.balance_due(f.invoice)
                for f in Folio.objects.filter(
                    stay__reservation=r, invoice__isnull=False
                ).select_related("invoice", "payer")
                # Une société qui règle sur compte n'est pas un départ non soldé (9.2).
                if customers.credit_limit(f.payer) is None
            ),
            Decimal(0),
        )
        if due > 0:
            warnings.append(f"Départ non soldé : {r.number}, {due:.2f} {r.currency} dus.")
    debtors = {
        folio.payer_id: folio.payer
        for folio in Folio.objects.filter(
            stay__establishment_id=establishment_id, status=Folio.Status.OPEN
        ).select_related("payer")
    }
    for payer in debtors.values():
        if customers.credit_limit(payer) and not credit.covers(payer):
            warnings.append(f"Plafond de crédit dépassé : {payer.display_name} (RG-AGE-05).")
    return {"day": day, "clock_day": clock, "blockers": blockers, "warnings": warnings}


def figures(establishment_id, day) -> dict:
    """Photographie de la journée (11.3) ; mêmes formules partout."""
    establishment = Establishment.objects.get(pk=establishment_id)
    code = establishment.main_currency or "USD"
    active = list(Room.objects.filter(establishment_id=establishment_id, status=Room.Status.ACTIVE))
    out_of_service = sum(1 for room in active if rooms.blocked_on(room, day))
    available = len(active) - out_of_service
    nights = Charge.objects.filter(
        stay__establishment_id=establishment_id, origin=Charge.Origin.NIGHT, night_date=day
    ).select_related("stay__reservation__room_type")
    occupied = nights.count()
    revenue = nights.aggregate(total=Sum("total_ht"))["total"] or Decimal(0)
    by_type = defaultdict(lambda: {"rooms": 0, "revenue": Decimal(0)})
    for night in nights:
        entry = by_type[night.stay.reservation.room_type.code]
        entry["rooms"] += 1
        entry["revenue"] += night.total_ht
    reservations = Reservation.objects.filter(establishment_id=establishment_id)
    no_shows = reservations.filter(status=Status.NO_SHOW, arrival=day)
    families = defaultdict(lambda: {"total_ht": Decimal(0), "total": Decimal(0)})
    for charge in Charge.objects.filter(
        stay__establishment_id=establishment_id, operating_date=day
    ).exclude(origin=Charge.Origin.TRANSFER):
        families[charge.family]["total_ht"] += charge.total_ht
        families[charge.family]["total"] += charge.total

    def text(value):
        return str(money.quantize(value, code))

    return {
        "day": day.isoformat(),
        "currency": code,
        "rooms": len(active),
        "out_of_service": out_of_service,
        "available": available,
        "occupied": occupied,
        "occupancy": str(_ratio(occupied, available)),
        "room_revenue": text(revenue),
        "adr": text(revenue / occupied if occupied else 0),
        "revpar": text(revenue / available if available else 0),
        "by_type": {
            key: {"rooms": value["rooms"], "revenue": text(value["revenue"])}
            for key, value in sorted(by_type.items())
        },
        "arrivals": Stay.objects.filter(
            establishment_id=establishment_id, reservation__arrival=day
        ).count(),
        "departures": reservations.filter(status=Status.CHECKED_OUT, departure=day).count(),
        "no_shows": no_shows.count(),
        "no_show_penalties": text(no_shows.aggregate(total=Sum("penalty"))["total"] or 0),
        "in_house": reservations.filter(status=Status.CHECKED_IN).count(),
        "charges": {
            key: {"total_ht": text(value["total_ht"]), "total": text(value["total"])}
            for key, value in sorted(families.items())
        },
    }


def close(establishment_id, *, user_id=None) -> Closure:
    """Workflow 12.6 : contrôles, nuitées postées, rapport figé, date avancée."""
    with transaction.atomic():
        Establishment.objects.select_for_update().get(pk=establishment_id)
        state = checks(establishment_id)
        if state["blockers"]:
            raise Refused(
                "Clôture impossible : " + " ".join(state["blockers"]), code="CLOTURE_BLOQUEE"
            )
        day = state["day"]
        for stay in Stay.objects.filter(
            establishment_id=establishment_id, reservation__status=Status.CHECKED_IN
        ).select_related("reservation"):
            folios.post_nights(stay, day + DAY)  # RG-CLO-02 : une nuitée par nuit.
        report = figures(establishment_id, day)
        try:
            with transaction.atomic():
                closure = Closure.objects.create(
                    establishment_id=establishment_id,
                    day=day,
                    report=report,
                    warnings=state["warnings"],
                )
        except IntegrityError:
            raise Refused("Cette journée est déjà clôturée.", code="DEJA_CLOTUREE") from None
        audit.record(
            "pms.day_close",
            closure,
            after={"day": day.isoformat(), "occupied": report["occupied"]},
        )
        domain_events.publish(
            "day.closed",
            {
                "establishment_id": str(establishment_id),
                "day": day.isoformat(),
                "occupied": report["occupied"],
                "room_revenue": report["room_revenue"],
                "currency": report["currency"],
            },
            producer="pms",
        )
        # La liste du ménage de la nouvelle journée (10.2).
        housekeeping.plan(establishment_id, day + DAY)
        events.emit("day.closed", payload={"establishment_id": str(establishment_id)})
    return closure


# Rapports (11.3) : les journées passées se lisent sur leur rapport figé.


def period(establishment_id, start, end) -> dict:
    """Indicateurs d'une période : par journée clôturée, puis cumulés."""
    closures = list(
        Closure.objects.filter(
            establishment_id=establishment_id, day__gte=start, day__lte=end
        ).order_by("day")
    )
    occupied = sum(c.report["occupied"] for c in closures)
    available = sum(c.report["available"] for c in closures)
    revenue = sum((Decimal(c.report["room_revenue"]) for c in closures), Decimal(0))
    code = closures[0].report["currency"] if closures else "USD"
    by_type = defaultdict(lambda: {"rooms": 0, "revenue": Decimal(0)})
    for closure in closures:
        for key, value in closure.report["by_type"].items():
            by_type[key]["rooms"] += value["rooms"]
            by_type[key]["revenue"] += Decimal(value["revenue"])

    def text(value):
        return str(money.quantize(value, code))

    return {
        "start": start,
        "end": end,
        "currency": code,
        "days": [c.report for c in closures],
        "totals": {
            "occupied": occupied,
            "available": available,
            "occupancy": str(_ratio(occupied, available)),
            "room_revenue": text(revenue),
            "adr": text(revenue / occupied if occupied else 0),
            "revpar": text(revenue / available if available else 0),
            "no_shows": sum(c.report["no_shows"] for c in closures),
        },
        "by_type": [
            {"code": key, "rooms": value["rooms"], "revenue": text(value["revenue"])}
            for key, value in sorted(by_type.items())
        ],
    }


def balances(establishment_id) -> list[dict]:
    """Balance clients (11.3) : folios ouverts et factures de folio restant dues."""
    rows = []
    for folio in Folio.objects.filter(stay__establishment_id=establishment_id).select_related(
        "payer", "invoice", "stay__reservation__room"
    ):
        due = folios.balance(folio)
        if due == 0 or (folio.invoice_id is None and folio.status != Folio.Status.OPEN):
            continue
        reservation = folio.stay.reservation
        rows.append(
            {
                "reservation_id": reservation.pk,
                "number": reservation.number,
                "room": reservation.room.number if reservation.room_id else "",
                "folio": folio.sequence,
                "payer": folio.payer.display_name,
                "invoice": folio.invoice.number if folio.invoice_id else "",
                "invoice_id": folio.invoice_id,
                "balance": str(money.quantize(due, reservation.currency)),
                "currency": reservation.currency,
            }
        )
    return sorted(rows, key=lambda r: (r["invoice"] != "", r["number"]))


def no_shows(establishment_id, start, end) -> list[Reservation]:
    return list(
        Reservation.objects.filter(
            establishment_id=establishment_id,
            status=Status.NO_SHOW,
            arrival__gte=start,
            arrival__lte=end,
        )
        .select_related("customer", "penalty_invoice")
        .order_by("arrival")
    )


# Clôture oubliée (RG-CLO-05) : le travail continue, les responsables sont prévenus.


def remind(establishment_id) -> int:
    """Prévient une fois par journée en retard les personnes qui peuvent clôturer."""
    day = rooms.today(establishment_id)
    if rooms.clock_day(establishment_id) <= day:
        return 0
    establishment = Establishment.objects.get(pk=establishment_id)
    sent = 0
    for membership in alerts.holders("closure.run", establishment_id):
        already = Notification.objects.filter(
            membership=membership,
            kind="closure.late",
            params__establishment=establishment.name,
            params__day=day.isoformat(),
        ).exists()
        if not already:
            notifications.notify(
                membership.pk, "closure.late", establishment=establishment.name, day=day.isoformat()
            )
            sent += 1
    return sent

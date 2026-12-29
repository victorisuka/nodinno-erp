"""Liste de vigilance (spécifications du PMS, 6.9 et 12.2, RG-RES-08 ; lot P-L10).

Un client signalé n'est jamais refusé automatiquement : la réservation se crée et les
responsables sont prévenus ; à l'arrivée, il faut leur décision, tracée. Le motif ne se lit
qu'avec `watchlist.view`, et chaque lecture est journalisée. La réception sait seulement
qu'une décision est attendue.
"""

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, notifications
from apps.socle.services import customers

from ..models import Occupant, Reservation, WatchDecision, WatchEntry

NONE, PENDING, ACCEPTED, REFUSED = "aucune", "a_decider", "acceptee", "refusee"


def add(*, customer_id, kind, reason) -> WatchEntry:
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    customer = customers.resolve(customer_id)
    with transaction.atomic():
        entry = WatchEntry.objects.create(customer=customer, kind=kind, reason=reason[:500])
        # Le motif reste dans la fiche : l'audit, plus largement lu, n'en garde pas copie.
        audit.record("watchlist.add", entry, after={"customer": customer.number, "kind": kind})
    return entry


def lift(entry_id, *, reason) -> WatchEntry:
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        entry = WatchEntry.objects.select_for_update().get(pk=entry_id)
        if not entry.active:
            raise Refused("Ce signalement est déjà levé.", code="DEJA_LEVE")
        entry.active, entry.lifted_at, entry.lift_reason = False, timezone.now(), reason[:200]
        entry.save()
        audit.record("watchlist.lift", entry, after={"active": False})
    return entry


def read(target, customer_ids=None, *, include_lifted=False) -> list[WatchEntry]:
    """Signalements avec leur motif ; la consultation est journalisée sur `target`."""
    rows = WatchEntry.objects.select_related("customer", "created_by").order_by("-created_at")
    if customer_ids is not None:
        rows = rows.filter(customer_id__in=customer_ids)
    if not include_lifted:
        rows = rows.filter(active=True)
    rows = list(rows)
    audit.record("watchlist.view", target, after={"entries": len(rows)})
    return rows


def flagged(customer_ids) -> set:
    """Clients à écarter des offres, sans dire pourquoi (CRM, 7.3)."""
    rows = WatchEntry.objects.filter(customer_id__in=customer_ids, active=True)
    return set(rows.values_list("customer_id", flat=True))


def people_of(reservation) -> set:
    """Client et occupants installés, lus sans passer par `reservation.stay` (mis en cache)."""
    return {reservation.customer_id} | set(
        Occupant.objects.filter(stay__reservation_id=reservation.pk).values_list(
            "customer_id", flat=True
        )
    )


def _entries(reservation, occupant_ids=()) -> list[str]:
    people = people_of(reservation) | set(occupant_ids)
    return sorted(
        str(pk)
        for pk in WatchEntry.objects.filter(customer_id__in=people, active=True).values_list(
            "pk", flat=True
        )
    )


def state(reservation, occupant_ids=()) -> str:
    """Situation sans motif : aucune, à décider, acceptée ou refusée."""
    entries = _entries(reservation, occupant_ids)
    if not entries:
        return NONE
    decision = reservation.watch_decisions.order_by("-created_at").first()
    if decision is None or not set(entries) <= set(decision.entries):
        return PENDING
    return ACCEPTED if decision.accepted else REFUSED


def decide(reservation_id, *, accepted, comment, occupant_ids=()) -> WatchDecision:
    comment = (comment or "").strip()
    if not comment:
        raise Refused("Expliquez votre décision.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
        if reservation.status not in (Reservation.Status.OPTION, Reservation.Status.CONFIRMED):
            raise Refused("Cette réservation n'attend plus d'arrivée.", code="RESERVATION_FERMEE")
        entries = _entries(reservation, occupant_ids)
        if not entries:
            raise Refused("Aucun client signalé sur cette réservation.", code="AUCUN_SIGNALEMENT")
        decision = WatchDecision.objects.create(
            reservation=reservation, accepted=accepted, comment=comment[:300], entries=entries
        )
        audit.record("watchlist.decide", reservation, after={"accepted": accepted})
        events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})
    return decision


def alert(reservation) -> None:
    """À la création, ou quand l'occupant est nommé : les responsables sont prévenus."""
    if state(reservation) == PENDING:
        notifications.notify_holders(
            "watchlist.manage",
            reservation.establishment_id,
            "watchlist.booking",
            number=reservation.number,
            arrival=reservation.arrival.isoformat(),
        )


def check_arrival(reservation, occupant_ids=()) -> None:
    situation = state(reservation, occupant_ids)
    if situation == PENDING:
        raise Refused("Un responsable doit décider de cette arrivée.", code="VIGILANCE_A_DECIDER")
    if situation == REFUSED:
        raise Refused("Un responsable a refusé cette arrivée.", code="VIGILANCE_REFUSEE")

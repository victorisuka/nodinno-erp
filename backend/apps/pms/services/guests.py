"""Le PMS suit les fiches du Socle : fusion et anonymisation d'un client (lot P-L10)."""

from ..models import (
    Agency,
    Confirmation,
    Folio,
    HealthNote,
    Occupant,
    PreRegistration,
    RatePlan,
    Reservation,
    ReservationGroup,
    WaitlistEntry,
    WatchEntry,
)
from . import confirmations


def merged(keep, drop) -> None:
    """Reporte sur la fiche conservée ce que le PMS rattachait à l'autre.

    Sans cela, les paiements suivraient la fiche conservée et les folios resteraient à
    l'ancienne : l'affectation serait refusée.
    """
    for model, field in (
        (Reservation, "customer"),
        (Reservation, "agent"),
        (Folio, "payer"),
        (ReservationGroup, "leader"),
        (WaitlistEntry, "customer"),
        (WatchEntry, "customer"),
        (HealthNote, "customer"),
        (Confirmation, "customer"),
        (RatePlan, "company"),
    ):
        model.objects.filter(**{field: drop}).update(**{field: keep})
    for occupant in Occupant.objects.filter(customer=drop):
        twin = Occupant.objects.filter(stay_id=occupant.stay_id, customer=keep).first()
        if twin is None:
            occupant.customer = keep
            occupant.save()
        else:
            if occupant.primary:
                twin.primary = True
                twin.save()
            occupant.delete()
    agency = Agency.objects.filter(customer=drop).first()
    if agency is not None:
        if Agency.objects.filter(customer=keep).exists():
            # Ses commissions restent les siennes ; les prochaines vont à la fiche conservée.
            agency.active = False
        else:
            agency.customer = keep
        agency.save()


def anonymisation_blockers(customer) -> list[str]:
    reasons = []
    S = Reservation.Status
    if Reservation.objects.filter(
        customer=customer, status__in=[S.OPTION, S.CONFIRMED, S.CHECKED_IN]
    ).exists():
        reasons.append("réservation ou séjour en cours")
    if Folio.objects.filter(payer=customer, status=Folio.Status.OPEN).exists():
        reasons.append("folio ouvert à son nom")
    return reasons


def anonymised(customer) -> None:
    """Efface les copies de l'identité, la santé et les demandes saisies librement."""
    HealthNote.objects.filter(customer=customer).delete()
    confirmations.forget(customer)
    PreRegistration.objects.filter(reservation__customer=customer).update(
        email="", payload_encrypted=""
    )
    Reservation.objects.filter(customer=customer).exclude(guest_requests="").update(
        guest_requests=""
    )

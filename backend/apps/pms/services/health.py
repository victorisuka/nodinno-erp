"""Consignes de santé d'un client (spécifications du PMS, 7.7, EF-PMS-37, RG-HSK-04).

Le détail (« allergie aux plumes ») est chiffré, réservé à `health_note.view`, et chaque
lecture est journalisée. La consigne pratique (« literie sans plumes ») suffit au travail :
l'accueil et le ménage la voient avec les autres demandes, sans la raison ni le nom.
"""

from collections import defaultdict

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, mfa
from apps.socle.models import Customer
from apps.socle.services import customers

from ..models import HealthNote, Occupant
from . import vigilance


def add(customer_id, *, detail, instruction="", consent=False) -> HealthNote:
    detail = (detail or "").strip()
    if not detail:
        raise Refused("Décrivez la consigne de santé.", code="DETAIL_OBLIGATOIRE")
    if not consent:
        raise Refused(
            "Enregistrez une donnée de santé seulement avec l'accord du client.",
            code="ACCORD_OBLIGATOIRE",
        )
    customer = customers.resolve(customer_id)
    if customer.walk_in_establishment_id or customer.kind != Customer.Kind.PERSON:
        # RG-CLI-07 ; une société n'a pas de santé.
        raise Refused("Choisissez la fiche d'une personne.", code="CLIENT_NON_ADMIS")
    if customer.status == Customer.Status.ANONYMISED:
        raise Refused("Cette fiche est anonymisée.", code="CLIENT_NON_ADMIS")
    with transaction.atomic():
        note = HealthNote.objects.create(
            customer=customer,
            detail_encrypted=mfa._fernet().encrypt(detail[:500].encode()).decode(),
            instruction=(instruction or "").strip()[:200],
        )
        # Ni le détail ni la consigne dans le journal, plus largement lu.
        audit.record("health_note.add", note, after={"customer": customer.number, "consent": True})
        _announce()
    return note


def remove(note_id) -> None:
    """Effacement réel : une donnée de santé inutile ne se garde pas."""
    with transaction.atomic():
        note = HealthNote.objects.select_for_update().select_related("customer").get(pk=note_id)
        audit.record("health_note.remove", note, before={"customer": note.customer.number})
        note.delete()
        _announce()


def reveal(note_id) -> str:
    """Détail en clair ; la consultation est journalisée, sans la valeur."""
    note = HealthNote.objects.select_related("customer").get(pk=note_id)
    detail = mfa._fernet().decrypt(note.detail_encrypted.encode()).decode()
    audit.record("health_note.view", note, after={"customer": note.customer.number})
    return detail


def notes(customer_ids):
    """Notes sans leur détail."""
    return (
        HealthNote.objects.filter(customer_id__in=customer_ids)
        .select_related("customer", "created_by")
        .order_by("created_at")
    )


def of_reservation(reservation):
    return notes(vigilance.people_of(reservation))


def instructions(reservations) -> dict:
    """Consignes pratiques par réservation, pour son client et ses occupants."""
    people = {r.pk: {r.customer_id} for r in reservations}
    for reservation_id, customer_id in Occupant.objects.filter(
        stay__reservation_id__in=people
    ).values_list("stay__reservation_id", "customer_id"):
        people[reservation_id].add(customer_id)
    texts = defaultdict(list)
    for customer_id, text in (
        HealthNote.objects.filter(customer_id__in=set().union(*people.values()))
        .exclude(instruction="")
        .order_by("created_at")
        .values_list("customer_id", "instruction")
    ):
        texts[customer_id].append(text)
    return {
        pk: list(dict.fromkeys(text for customer in ids for text in texts.get(customer, ())))
        for pk, ids in people.items()
    }


def requests_of(reservation, found=None) -> str:
    """Demandes du client et consignes pratiques : ce que lit le ménage (10.2)."""
    if reservation is None:
        return ""
    extra = (instructions([reservation]) if found is None else found).get(reservation.pk, ())
    return "\n".join(text for text in (reservation.guest_requests, *extra) if text)


def _announce() -> None:
    """Les écrans se rechargent ; l'événement ne dit ni de qui ni de quoi il s'agit."""
    events.emit("reservation.changed")

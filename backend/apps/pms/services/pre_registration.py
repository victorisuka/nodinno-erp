"""Pré-enregistrement par un lien à durée limitée (spécifications du PMS, 6.10 ; lot P-L10).

Le client n'a pas de compte : il présente un jeton, dont seule l'empreinte est gardée. La
page publique ne montre que l'hôtel, les dates et le type ; elle ne relit jamais ce qui a été
saisi. La saisie, chiffrée, ne modifie rien : la réception la vérifie, puis elle est effacée.
"""

import datetime
import json
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.context import lookup, tenant_context
from apps.core.errors_identity import InvalidLink, Refused
from apps.core.models import Establishment, Organisation
from apps.core.services import audit, events, mail, mfa, modules, notifications
from apps.core.services.tokens import digest, new_token
from apps.socle.models import Customer
from apps.socle.services import customers

from ..models import PreRegistration, Reservation
from . import rooms

Status = PreRegistration.Status
OPEN = (Status.SENT, Status.SUBMITTED)
EXPECTED = (Reservation.Status.OPTION, Reservation.Status.CONFIRMED)
KEEP = datetime.timedelta(days=30)


def send(reservation_id, *, email="") -> tuple[PreRegistration, str]:
    """Crée le lien et l'envoie ; un nouveau lien annule le précédent. Renvoie aussi l'adresse
    du lien, montrée une seule fois, pour l'envoyer autrement (messagerie)."""
    with transaction.atomic():
        reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
        if reservation.status not in EXPECTED or reservation.arrival < rooms.today(
            reservation.establishment_id
        ):
            raise Refused("Cette réservation n'attend plus d'arrivée.", code="RESERVATION_FERMEE")
        customer = reservation.customer
        if customer.kind != Customer.Kind.PERSON:
            raise Refused("Nommez d'abord l'occupant de la chambre.", code="OCCUPANT_OBLIGATOIRE")
        if reservation.pre_registrations.filter(status=Status.SUBMITTED).exists():
            raise Refused(
                "Une saisie attend déjà votre vérification.", code="PRE_ENREGISTREMENT_RECU"
            )
        reservation.pre_registrations.filter(status__in=OPEN).update(status=Status.CLOSED)
        establishment = reservation.establishment
        zone = ZoneInfo(establishment.timezone or "UTC")
        token, token_hash = new_token()
        row = PreRegistration.objects.create(
            reservation=reservation,
            token_hash=token_hash,
            # Valable jusqu'à la fin du jour d'arrivée, à l'heure de l'hôtel.
            expires_at=datetime.datetime.combine(
                reservation.arrival + datetime.timedelta(days=1), datetime.time.min, tzinfo=zone
            ),
            email=(email or "").strip() or customers.email_of(customer),
        )
        url = f"{settings.FRONTEND_URL}/pre-enregistrement/{token}"
        if row.email:
            mail.message(
                row.email,
                f"{establishment.name} : préparez votre arrivée",
                f"Bonjour {customer.first_name or customer.last_name},\n\n"
                f"Votre séjour à {establishment.name} commence le {reservation.arrival:%d/%m/%Y}.\n"
                "Pour gagner du temps à la réception, vous pouvez remplir votre fiche à "
                f"l'avance :\n{url}\n\n"
                "Ce lien est personnel et valable jusqu'au jour de votre arrivée.\n",
            )
        audit.record("pre_registration.send", reservation, after={"by_email": bool(row.email)})
        events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})
    return row, url


# Côté client, sans session.


def _find(token) -> PreRegistration:
    token_hash = digest(token)
    with lookup("token", token_hash):
        row = PreRegistration.unscoped.filter(token_hash=token_hash).first()
    if row is None or row.status not in OPEN or row.expires_at <= timezone.now():
        raise InvalidLink
    return row


def _expected(row) -> Reservation:
    """Dans le contexte de l'organisation : hôtel ouvert, module actif, arrivée attendue."""
    organisation = Organisation.objects.get(pk=row.organisation_id)
    reservation = Reservation.objects.select_related("establishment", "room_type", "customer").get(
        pk=row.reservation_id
    )
    establishment = reservation.establishment
    if (
        organisation.status not in (Organisation.Status.ACTIVE, Organisation.Status.SETUP)
        or establishment.status != Establishment.Status.ACTIVE
        or modules.situation(fresh=True).state(establishment.pk, "pms") != modules.State.ACTIVE
        or reservation.status not in EXPECTED
    ):
        raise InvalidLink
    return reservation


def public_view(token) -> dict:
    row = _find(token)
    with tenant_context(organisation_id=row.organisation_id):
        reservation = _expected(row)
        return {
            "hotel": reservation.establishment.name,
            "arrival": reservation.arrival,
            "departure": reservation.departure,
            "room_type": reservation.room_type.name,
            "submitted": row.status == Status.SUBMITTED,
        }


def submit(token, data) -> None:
    """Enregistre la saisie chiffrée ; une nouvelle saisie remplace la précédente."""
    found = _find(token)
    with tenant_context(organisation_id=found.organisation_id):
        reservation = _expected(found)
        row = PreRegistration.objects.select_for_update().get(pk=found.pk)
        if row.status not in OPEN:
            raise InvalidLink
        first = row.status == Status.SENT
        content = json.dumps(data, default=str).encode()
        row.payload_encrypted = mfa._fernet().encrypt(content).decode()
        row.status, row.submitted_at = Status.SUBMITTED, timezone.now()
        row.save()
        audit.record("pre_registration.submit", reservation, after={"status": row.status})
        if first:
            notifications.notify_holders(
                "stay.check_in",
                reservation.establishment_id,
                "pre_registration.received",
                number=reservation.number,
            )
        events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})


# Vérification par la réception.


def _submitted(row_id) -> PreRegistration:
    row = PreRegistration.objects.select_for_update().get(pk=row_id)
    if row.status != Status.SUBMITTED:
        raise Refused("Aucune saisie à vérifier.", code="PRE_ENREGISTREMENT_CLOS")
    return row


def _payload(row) -> dict:
    return json.loads(mfa._fernet().decrypt(row.payload_encrypted.encode()))


def review(row_id) -> dict:
    """Saisie du client, déchiffrée ; chaque lecture est journalisée."""
    with transaction.atomic():
        row = _submitted(row_id)
        audit.record("pre_registration.view", row.reservation, after={"status": row.status})
    return _payload(row)


def _close(row, status, note="") -> None:
    row.status, row.payload_encrypted, row.review_note = status, "", note[:200]
    row.save()
    events.emit("reservation.changed", payload={"reservation_id": str(row.reservation_id)})


def approve(row_id, *, force=False) -> Reservation:
    """Pièce ajoutée à la fiche, heure et souhaits portés sur la réservation. Le nom de la fiche
    ne change jamais d'office : la réception le corrige elle-même s'il le faut."""
    with transaction.atomic():
        row = _submitted(row_id)
        data = _payload(row)
        reservation = Reservation.objects.select_for_update().get(pk=row.reservation_id)
        if reservation.status not in EXPECTED:
            raise Refused("Cette réservation n'attend plus d'arrivée.", code="RESERVATION_FERMEE")
        birth_date, valid_until = (
            datetime.date.fromisoformat(data[key]) if data.get(key) else None
            for key in ("birth_date", "document_valid_until")
        )
        try:
            customers.complete_identity(
                reservation.customer_id,
                document={
                    "doc_type": data["document_type"],
                    "number": data["document_number"],
                    "valid_until": valid_until,
                    "country": data.get("document_country", ""),
                },
                birth_date=birth_date,
                nationality=data.get("nationality", ""),
                force=force,
            )
        except customers.Duplicate as error:
            names = ", ".join(sorted({str(c["name"]) for c in error.candidates}))
            raise Refused(
                f"Une autre fiche ressemble à ce client : {names}. Vérifiez avant de valider.",
                code="DOUBLON_PROBABLE",
            ) from None
        if data.get("arrival_time"):
            reservation.expected_arrival_time = datetime.time.fromisoformat(data["arrival_time"])
        wishes = (data.get("preferences") or "").strip()
        if wishes and wishes not in reservation.guest_requests:
            reservation.guest_requests = f"{reservation.guest_requests}\n{wishes}".strip()
        reservation.version += 1
        reservation.save()
        _close(row, Status.APPROVED)
        audit.record("pre_registration.approve", reservation, after={"document": True})
    return reservation


def reject(row_id, *, note) -> None:
    note = (note or "").strip()
    if not note:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        row = _submitted(row_id)
        _close(row, Status.REJECTED, note)
        audit.record("pre_registration.reject", row.reservation, after={"note": note[:200]})


def purge(now=None) -> int:
    """Une saisie jamais vérifiée ne se garde pas plus de 30 jours après l'arrivée prévue."""
    now = now or timezone.now()
    return PreRegistration.objects.filter(status__in=OPEN, expires_at__lt=now - KEEP).update(
        status=Status.CLOSED, payload_encrypted="", review_note="Effacé sans vérification"
    )

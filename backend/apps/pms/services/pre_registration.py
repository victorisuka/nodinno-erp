"""Pré-enregistrement par un lien à durée limitée (spécifications du PMS, 6.10 ; lot P-L10).

Le client n'a pas de compte : il présente un jeton, dont seule l'empreinte est gardée. La
page publique ne montre que l'hôtel, les dates et le type ; elle ne relit jamais ce qui a été
saisi. La saisie, chiffrée, ne modifie rien : la réception la vérifie, puis elle est effacée.

Le lien part à la demande de la réception, ou seul avant l'arrivée si l'hôtel le règle
(`pms.pre_registration_days`, décision 0034).

Message et page sont en français ou en anglais (décision 0037) : le lien porte la langue, que le
client peut changer sur la page.
"""

import datetime
import json
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.context import current, lookup, tenant_context
from apps.core.errors_identity import InvalidLink, Refused
from apps.core.models import Establishment, Organisation
from apps.core.services import (
    audit,
    events,
    mail,
    mfa,
    modules,
    notifications,
    outgoing,
    parameters,
)
from apps.core.services.tokens import digest, new_token
from apps.socle.models import Customer
from apps.socle.services import customers, languages

from ..models import PreRegistration, Reservation
from . import rooms, vigilance

Status = PreRegistration.Status
OPEN = (Status.SENT, Status.SUBMITTED)
EXPECTED = (Reservation.Status.OPTION, Reservation.Status.CONFIRMED)
RUNNING = (Organisation.Status.ACTIVE, Organisation.Status.SETUP)
KEEP = datetime.timedelta(days=30)
# Un message automatique ne part pas la nuit, à l'heure de l'hôtel.
HOURS = range(8, 20)
# Questions d'accord de contact, posées par un module qui les connaît (CRM) : un objet avec
# `questions(client, hôtel, langue)` et `record(client, hôtel, réponses)`.
CONSENT_SOURCES = []
# Préférences et anniversaire du client, retenus par ce même module : `questions(client, hôtel,
# langue)` ou rien, puis `record(client, hôtel, codes, anniversaire)`.
WISH_SOURCES = []
# Un client signalé attend la décision du responsable avant qu'on lui écrive.
VIGILANCE_OK = (vigilance.NONE, vigilance.ACCEPTED)


def _expiry(reservation) -> datetime.datetime:
    """Valable jusqu'à la fin du jour d'arrivée, à l'heure de l'hôtel."""
    zone = ZoneInfo(reservation.establishment.timezone or "UTC")
    end = reservation.arrival + datetime.timedelta(days=1)
    return datetime.datetime.combine(end, datetime.time.min, tzinfo=zone)


def _url(token, language) -> str:
    suffix = "?lang=en" if language == languages.ENGLISH else ""
    return f"{settings.FRONTEND_URL}/pre-enregistrement/{token}{suffix}"


def _mail(reservation, url, language) -> tuple[str, str]:
    customer, hotel = reservation.customer, reservation.establishment
    if language == languages.ENGLISH:
        return (
            f"{hotel.name}: prepare your arrival",
            f"Dear {customer.first_name or customer.last_name},\n\n"
            f"Your stay at {hotel.name} starts on "
            f"{languages.day(reservation.arrival, language)}.\n"
            "To save time at reception, you can fill in your registration form in "
            f"advance:\n{url}\n\n"
            "This link is personal and valid until the day of your arrival.\n",
        )
    return (
        f"{hotel.name} : préparez votre arrivée",
        f"Bonjour {customer.first_name or customer.last_name},\n\n"
        f"Votre séjour à {hotel.name} commence le {reservation.arrival:%d/%m/%Y}.\n"
        "Pour gagner du temps à la réception, vous pouvez remplir votre fiche à "
        f"l'avance :\n{url}\n\n"
        "Ce lien est personnel et valable jusqu'au jour de votre arrivée.\n",
    )


def send(reservation_id, *, email="", language="") -> tuple[PreRegistration, str]:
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
        reservation.pre_registrations.filter(
            status__in=(*OPEN, Status.PENDING, Status.FAILED)
        ).update(status=Status.CLOSED, next_attempt_at=None)
        token, token_hash = new_token()
        row = PreRegistration.objects.create(
            reservation=reservation,
            token_hash=token_hash,
            expires_at=_expiry(reservation),
            email=(email or "").strip() or customers.email_of(customer),
        )
        if language:
            language = languages.code(language)
        else:
            language = languages.of(customer, reservation.establishment)
        url = _url(token, language)
        if row.email:
            mail.message(row.email, *_mail(reservation, url, language))
        audit.record("pre_registration.send", reservation, after={"by_email": bool(row.email)})
        events.emit("reservation.changed", payload={"reservation_id": str(reservation.pk)})
    return row, url


# Envoi automatique avant l'arrivée.


def _wanted(reservation, today, last) -> bool:
    """Le client n'a encore rien reçu ni donné, et rien ne s'oppose à lui écrire."""
    customer = reservation.customer
    return (
        reservation.status == Reservation.Status.CONFIRMED
        # Au nom du responsable en attendant l'occupant : c'est à lui qu'il faudra écrire.
        and not reservation.awaiting_name
        and today < reservation.arrival <= last
        and customer.kind == Customer.Kind.PERSON
        and bool(customers.email_of(customer))
        and not customers.has_identity(customer.pk)
        # Déjà un lien, même fermé : la réception a pris la main. Un client qui a réservé
        # plusieurs chambres pour le même jour n'en reçoit qu'un.
        and not PreRegistration.objects.filter(
            reservation__customer=customer,
            reservation__establishment_id=reservation.establishment_id,
            reservation__arrival=reservation.arrival,
        ).exists()
        and vigilance.state(reservation) in VIGILANCE_OK
    )


def schedule(now=None) -> int:
    """Met à l'envoi les liens dus dans l'organisation du contexte. Sans réglage, rien ne part."""
    now = now or timezone.now()
    organisation = Organisation.objects.filter(pk=current().organisation_id).first()
    if organisation is None or organisation.status not in RUNNING:
        return 0
    situation, queued = modules.situation(fresh=True), 0
    for hotel in Establishment.objects.filter(status=Establishment.Status.ACTIVE):
        if situation.state(hotel.pk, "pms") != modules.State.ACTIVE:
            continue
        days = parameters.get("pms.pre_registration_days", establishment_id=hotel.pk)
        if not days or now.astimezone(ZoneInfo(hotel.timezone or "UTC")).hour not in HOURS:
            continue
        # Une clôture oubliée laisse la date d'exploitation en retard : l'horloge compte aussi.
        today = max(rooms.today(hotel.pk), rooms.clock_day(hotel.pk))
        last = today + datetime.timedelta(days=days)
        due = Reservation.objects.filter(
            establishment=hotel,
            status=Reservation.Status.CONFIRMED,
            arrival__gt=today,
            arrival__lte=last,
            pre_registrations=None,
        ).order_by("arrival", "number")
        for pk in list(due.values_list("pk", flat=True)):
            queued += _enqueue(pk, today, last)
    return queued


def _enqueue(reservation_id, today, last) -> bool:
    with transaction.atomic():
        reservation = (
            Reservation.objects.select_for_update(skip_locked=True)
            .filter(pk=reservation_id)
            .first()
        )
        if reservation is None or not _wanted(reservation, today, last):
            return False
        # Le jeton définitif est tiré au moment de l'envoi : il n'est jamais gardé en clair.
        row = PreRegistration(
            reservation=reservation,
            token_hash=new_token()[1],
            expires_at=_expiry(reservation),
            automatic=True,
        )
        outgoing.queue(row, customers.email_of(reservation.customer))
        row.save()
    return True


def _message(row):
    """Message d'un envoi automatique, avec un jeton neuf à chaque essai ; None s'il n'a plus
    lieu d'être. La réservation a pu changer de client ou de date depuis la mise en file."""
    try:
        reservation = _expected(row)
    except InvalidLink:
        return None
    row.email = customers.email_of(reservation.customer)
    row.expires_at = _expiry(reservation)
    if not row.email or row.expires_at <= timezone.now():
        return None
    token, row.token_hash = new_token()
    language = languages.of(reservation.customer, reservation.establishment)
    return (*_mail(reservation, _url(token, language), language), [])


def _finished(row) -> None:
    if row.status == Status.FAILED and row.attempts <= len(outgoing.DELAYS):
        row.status = Status.CLOSED  # Abandonné sans objet : ce n'est pas un échec.
        row.save()
    elif row.status == Status.FAILED:
        notifications.notify_holders(
            "stay.check_in",
            row.reservation.establishment_id,
            "pre_registration.failed",
            number=row.reservation.number,
        )
    audit.record(
        "pre_registration.send",
        row.reservation,
        after={"by_email": True, "automatic": True, "status": row.status},
    )
    events.emit("reservation.changed", payload={"reservation_id": str(row.reservation_id)})


def deliver() -> int:
    """Envoie les liens automatiques dus dans l'organisation du contexte."""
    return outgoing.deliver(PreRegistration, _message, _finished)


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
        organisation.status not in RUNNING
        or establishment.status != Establishment.Status.ACTIVE
        or modules.situation(fresh=True).state(establishment.pk, "pms") != modules.State.ACTIVE
        or reservation.status not in EXPECTED
    ):
        raise InvalidLink
    return reservation


def public_view(token, language=languages.FRENCH) -> dict:
    row = _find(token)
    with tenant_context(organisation_id=row.organisation_id):
        reservation = _expected(row)
        room_type = reservation.room_type
        return {
            "hotel": reservation.establishment.name,
            "arrival": reservation.arrival,
            "departure": reservation.departure,
            "room_type": room_type.translations.get(language) or room_type.name,
            "submitted": row.status == Status.SUBMITTED,
            "consents": [
                question
                for source in CONSENT_SOURCES
                for question in source.questions(
                    reservation.customer, reservation.establishment, language
                )
            ],
            "wishes": next(filter(None, map(_wishes(reservation, language), WISH_SOURCES)), None),
        }


def _wishes(reservation, language):
    return lambda source: source.questions(
        reservation.customer, reservation.establishment, language
    )


def submit(token, data) -> None:
    """Enregistre la saisie chiffrée ; une nouvelle saisie remplace la précédente."""
    found = _find(token)
    with tenant_context(organisation_id=found.organisation_id):
        reservation = _expected(found)
        row = PreRegistration.objects.select_for_update().get(pk=found.pk)
        if row.status not in OPEN:
            raise InvalidLink
        first = row.status == Status.SENT
        # Le choix du client vaut tout de suite ; il n'attend pas la vérification de la fiche.
        answers = data.pop("consents", [])
        for source in CONSENT_SOURCES if answers else ():
            source.record(reservation.customer, reservation.establishment, answers)
        wishes, birthday = data.pop("wishes", []), data.pop("birthday", None)
        for source in WISH_SOURCES if wishes or birthday else ():
            source.record(reservation.customer, reservation.establishment, wishes, birthday)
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

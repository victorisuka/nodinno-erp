"""Fiche d'enregistrement à signer à l'arrivée (spécifications du PMS, 7.1).

La fiche est produite à la demande et jamais conservée : aucune copie de l'identité ne reste
en dehors du Socle. Ce que le PMS ignore est laissé vide, à remplir à la main.
"""

from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, parameters
from apps.socle.models import Customer, CustomerAddress, CustomerContact
from apps.socle.services import customers, documents

from .. import pdf
from ..models import Reservation

# Cases d'accord de contact, fournies par un module qui les connaît (CRM) :
# fonction (client, établissement) → [{title, body, choices}].
CONSENT_SOURCES = []
DOCUMENTS = [
    ("passeport", "Passeport"),
    ("cni", "Carte d'identité"),
    ("permis", "Permis de conduire"),
    ("autre", "Autre pièce"),
]


def _day(value) -> str:
    return f"{value:%d/%m/%Y}" if value else ""


def _document(rows, today) -> dict:
    """Pièce la plus récente encore valable ; à défaut, aucune : la réception la relève."""
    valid = [d for d in rows if d["valid_until"] is None or d["valid_until"] >= today]
    if not valid:
        return {}
    row = valid[-1]
    return {
        "type": dict(DOCUMENTS).get(row["doc_type"], row["doc_type"]),
        "number": row["number"],
        "country": row["country"],
        "valid_until": _day(row["valid_until"]),
    }


def _person(customer, *, sensitive: bool, today) -> dict:
    """Identité d'une personne ; chaque lecture des données sensibles est journalisée."""
    person = {
        "last_name": customer.last_name,
        "first_name": customer.first_name,
        "birth_date": "",
        "nationality": "",
        "document": {},
    }
    if sensitive:
        known = customers.read_sensitive(customer.pk)
        person["birth_date"] = _day(known["birth_date"])
        person["nationality"] = known["nationality"]
        person["document"] = _document(known["documents"], today)
    return person


def _address(customer) -> str:
    rows = list(CustomerAddress.objects.filter(customer=customer).order_by("created_at"))
    home = [a for a in rows if a.kind == CustomerAddress.Kind.HOME] or rows
    if not home:
        return ""
    row = home[0]
    town = " ".join(v for v in (row.postal_code, row.city) if v)
    return ", ".join(v for v in (", ".join(row.lines.splitlines()), town, row.country) if v)


def _phone(customer) -> str:
    row = (
        CustomerContact.objects.filter(customer=customer, channel=CustomerContact.Channel.PHONE)
        .order_by("-is_primary", "created_at")
        .first()
    )
    return row.value if row else ""


def _guest(customer, *, sensitive: bool, today) -> dict:
    """Client principal ; une société ou le client de passage ne nomme personne."""
    named = customer.kind == Customer.Kind.PERSON and not customer.walk_in_establishment_id
    if not named:
        company = customer.company_name if customer.kind == Customer.Kind.COMPANY else ""
        return {"company": company, "document": {}}
    return {
        **_person(customer, sensitive=sensitive, today=today),
        "company": customer.company.display_name if customer.company_id else "",
        "address": _address(customer),
        "phone": _phone(customer),
        "email": customers.email_of(customer),
    }


def content_of(reservation, *, sensitive: bool) -> dict:
    """Ce que dit la fiche. Sans prix ni consigne de santé : elle passe de main en main."""
    hotel = reservation.establishment
    zone = ZoneInfo(hotel.timezone or "UTC")
    now = timezone.now().astimezone(zone)
    stay = getattr(reservation, "stay", None)
    principal, others = reservation.customer, []
    if stay is not None:
        for occupant in stay.occupants.select_related("customer__company").order_by("created_at"):
            if occupant.primary:
                principal = occupant.customer
            else:
                others.append(_person(occupant.customer, sensitive=sensitive, today=now.date()))
        arrived = stay.checked_in_at.astimezone(zone)
        arrival_time = f"{arrived:%H:%M}"
    else:
        expected = reservation.expected_arrival_time
        arrival_time = f"{expected:%H:%M}" if expected else ""
    people = reservation.adults + len(reservation.children_ages)
    return {
        "number": reservation.number,
        "printed_at": f"{now:%d/%m/%Y %H:%M}",
        "hotel": {
            "name": hotel.name,
            "address": hotel.address,
            "phone": hotel.phone,
            "email": hotel.email,
        },
        "stay": {
            "arrival": _day(reservation.arrival),
            "arrival_time": arrival_time,
            "departure": _day(reservation.departure),
            "check_out_time": parameters.get("pms.check_out_time", establishment_id=hotel.pk),
            "nights": (reservation.departure - reservation.arrival).days,
            "room": reservation.room.number if reservation.room_id else "",
            "room_type": reservation.room_type.name,
            "adults": reservation.adults,
            "children": len(reservation.children_ages),
        },
        "guest": _guest(principal, sensitive=sensitive, today=now.date()),
        "companions": others,
        "consents": [row for source in CONSENT_SOURCES for row in source(principal, hotel)],
        # Une ligne vide par personne attendue et pas encore nommée.
        "blank_companions": max(people - 1 - len(others), 0),
    }


def produce(reservation_id, *, sensitive: bool) -> tuple[str, bytes]:
    """Fiche prête à imprimer. Sans le droit aux données sensibles, leurs cases restent vides."""
    with transaction.atomic():
        reservation = Reservation.objects.select_related(
            "establishment", "customer__company", "room", "room_type"
        ).get(pk=reservation_id)
        if reservation.status not in (
            Reservation.Status.CONFIRMED,
            Reservation.Status.CHECKED_IN,
        ):
            raise Refused(
                "La fiche d'enregistrement s'imprime pour une arrivée attendue ou un client "
                "installé.",
                code="FICHE_IMPOSSIBLE",
            )
        content = content_of(reservation, sensitive=sensitive)
        audit.record("registration_card.print", reservation, after={"identity": sensitive})
    letterhead = documents.letterhead(reservation.establishment, documents.REGISTRATION)
    return f"fiche-{reservation.number}.pdf", pdf.render_registration(content, letterhead)

"""Dossiers : la demande d'un client, sa modification, sa perte (9.1)."""

from django.db import transaction
from django.db.models import Q

from apps.core.errors_identity import Refused
from apps.core.services import audit, notifications, sequences
from apps.socle.services import customers

from ..models import Booking, DepositReminder
from . import account, common, deposits, options, quotes, sheets, slots, tabs

Status = Booking.Status
EDIT = "event.edit"
# Vendu et pas encore facturé.
SOLD = (Status.CONFIRMED, Status.RUNNING, Status.FINISHED)


def of_place(establishment_id):
    return Booking.objects.filter(establishment_id=establishment_id)


def pending(establishment_id) -> list[str]:
    """Option, événement vendu, ou acompte qui attend sa facture (11.3)."""
    label = {
        Status.OPTION: "option en cours",
        Status.CONFIRMED: "événement confirmé",
        Status.RUNNING: "événement en cours",
        Status.FINISHED: "événement à facturer",
    }
    found = of_place(establishment_id).filter(status__in=(*slots.OPEN, *SOLD)).order_by("number")
    return [
        f"{label.get(row.status, 'acompte reçu')} : {row.number} ({row.title})"
        for row in found
        if row.status in label or deposits.held(row)
    ]


def owners(establishment_id) -> list:
    """Personnes qui peuvent suivre un dossier ici."""
    rows = notifications.holders(EDIT, establishment_id)
    return sorted(rows, key=lambda m: (m.user.first_name, m.user.last_name))


def listing(establishment_id, *, status="", search="", owner=None, start=None, end=None):
    rows = of_place(establishment_id).select_related("customer")
    if status:
        rows = rows.filter(status=status)
    if owner:
        rows = rows.filter(owner_id=owner)
    if start:
        rows = rows.filter(ends_on__gte=start)
    if end:
        rows = rows.filter(starts_on__lte=end)
    search = common.text(search)
    if search:
        rows = rows.filter(
            Q(number__icontains=search)
            | Q(title__icontains=search)
            | Q(customer__search_text__icontains=customers.simplify(search))
        )
    # Les options d'abord par échéance : la plus proche demande une décision.
    order = ("option_until",) if status == Status.OPTION else ("starts_on",)
    return rows.order_by(*order, "number")


def _clean(establishment_id, values, row=None) -> dict:
    if values["ends_on"] < values["starts_on"]:
        raise Refused("L'événement finit avant de commencer.", code="DATES_INVALIDES")
    owner_id = values.get("owner_id")
    known = {row.owner_id, None} if row else {None}
    if owner_id not in known and owner_id not in {m.user_id for m in owners(establishment_id)}:
        raise Refused("Cette personne ne suit pas de dossier ici.", code="RESPONSABLE_INCONNU")
    if row is None or values["customer_id"] != row.customer_id:
        customer_id = _customer(values["customer_id"]).pk
    else:
        customer_id = row.customer_id
    return {
        "title": common.needed(
            values.get("title"), "Donnez un nom à l'événement.", "NOM_OBLIGATOIRE"
        ),
        "type": values["type"],
        "customer_id": customer_id,
        "contact_name": common.text(values.get("contact_name")),
        "contact_phone": common.text(values.get("contact_phone")),
        "starts_on": values["starts_on"],
        "ends_on": values["ends_on"],
        "expected": values["expected"],
        "owner_id": owner_id,
        "source": common.text(values.get("source")),
        "notes": common.text(values.get("notes")),
    }


def _customer(customer_id):
    row = customers.resolve(customer_id)
    if row.walk_in_establishment_id:
        raise Refused(
            "Un événement a un vrai client : choisissez ou créez sa fiche.", code="CLIENT_INVALIDE"
        )
    return row


def create(establishment_id, *, created_by=None, slot=None, second_rank=False, **values) -> Booking:
    """`slot` : le créneau tracé sur le calendrier, enregistré avec la demande ou pas du tout."""
    with transaction.atomic():
        if not values.get("owner_id") and created_by in {
            m.user_id for m in owners(establishment_id)
        }:
            values["owner_id"] = created_by
        clean = _clean(establishment_id, values)
        row = Booking.objects.create(
            establishment_id=establishment_id,
            number=sequences.next_number(establishment_id, "event_booking"),
            created_by_id=created_by,
            **clean,
        )
        audit.record(
            "event.create",
            row,
            after={"number": row.number, "title": row.title, "customer": str(row.customer_id)},
        )
        if slot:
            slots.add(row.pk, created_by=created_by, **slot)
            row.refresh_from_db()
        common.changed()
    return row


def update(booking_id, *, expected_version, **values) -> Booking:
    with transaction.atomic():
        row = common.locked(Booking, booking_id, expected_version)
        if row.status not in slots.EDITABLE:
            raise common.closed(row)
        if row.status == Status.CONFIRMED and values["customer_id"] != row.customer_id:
            raise Refused(
                "Le contrat est au nom de ce client : il ne change plus.", code="CLIENT_FIGE"
            )
        changes = _clean(row.establishment_id, values, row)
        days = list(row.slots.values_list("business_date", flat=True))
        if days and (changes["starts_on"] > min(days) or changes["ends_on"] < max(days)):
            raise Refused(
                "Un créneau est en dehors de ces dates : déplacez-le d'abord.",
                code="CRENEAU_HORS_DATES",
            )
        if changes["expected"] != row.expected:
            # Le nombre attendu suit dans chaque créneau qui le reprenait (RG-ESP-02).
            for found in row.slots.select_related("space").filter(guests=row.expected):
                slots.layout_of(found.space, found.layout, changes["expected"])
                found.guests = changes["expected"]
                found.version += 1
                found.save()
        common.apply(row, changes, action="event.edit")
        sheets.follow_booking(row)
    return row


def lose(booking_id, *, expected_version, reason) -> Booking:
    with transaction.atomic():
        row = common.locked(Booking, booking_id, expected_version)
        if row.status not in slots.OPEN:
            raise Refused(
                "Un événement confirmé ne se perd pas : annulez-le."
                if row.status in (Status.CONFIRMED, Status.RUNNING)
                else "Ce dossier est déjà fermé.",
                code="DOSSIER_FERME",
            )
        if deposits.contract(row) and deposits.held(row):
            raise Refused(
                "Le contrat est signé et un acompte est reçu : annulez le dossier, son barème"
                " s'applique.",
                code="CONTRAT_SIGNE",
            )
        reason = common.needed(reason, "Dites pourquoi le client renonce.", "MOTIF_OBLIGATOIRE")
        quotes.booking_lost(row, reason)
        options.drop(row, action="event.lose", status=Status.LOST, lost_reason=reason)
    return row


def reopen(booking_id, *, expected_version) -> Booking:
    """Le client revient : le dossier redevient une demande, sans rien bloquer.

    Un dossier clos se rouvre seulement si un avoir a annulé sa facture.
    """
    with transaction.atomic():
        row = common.locked(Booking, booking_id, expected_version)
        if row.status == Status.CLOSED:
            account.reopen(row)
            return row
        if row.status != Status.LOST:
            raise Refused("Ce dossier n'est pas perdu.", code="REPRISE_IMPOSSIBLE")
        common.apply(row, {"status": Status.REQUEST, "lost_reason": ""}, action="event.reopen")
    return row


# Fiches clients : fusion et anonymisation.


def customer_merged(keep, drop) -> None:
    Booking.objects.filter(customer=drop).update(customer=keep)


def anonymisation_blockers(customer) -> list[str]:
    if Booking.objects.filter(customer=customer, status__in=(*slots.OPEN, *SOLD)).exists():
        return ["événement en cours"]
    return []


def customer_anonymised(customer) -> None:
    """Efface les copies de l'identité et les textes libres."""
    Booking.objects.filter(customer=customer).update(
        title="Événement",
        contact_name="",
        contact_phone="",
        notes="",
        unpaid_reason="",
        return_note="",
    )
    DepositReminder.objects.filter(booking__customer=customer).update(email="", message="")
    tabs.forget(customer)
    quotes.forget(customer)
    sheets.forget(customer)

"""Réservations de tables (EF-POS-17) : créneau, avertissements, arrivée des clients, rappel."""

import datetime
from dataclasses import replace

from django.db import transaction
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, outgoing, parameters
from apps.core.services.legal_entities import VersionConflict
from apps.socle.services import customers, languages

from ..models import Outlet, RecordStatus, Table, TableReminder, TableReservation
from . import moves, orders
from .clock import local_now, moment, zone

Status = TableReservation.Status
HOLDING = [Status.UPCOMING, Status.SEATED]  # Leur créneau occupe la table.
FIELDS = {"table_id", "covers", "customer_id", "name", "phone", "email", "note"}
MAX_DAYS = 366
# Une réservation prise au téléphone pour « tout de suite » reste possible.
LATE = datetime.timedelta(minutes=30)
ANONYMOUS = "Client anonymisé"


def reservations():
    return TableReservation.objects.select_related("outlet", "table", "customer", "order")


# Lecture.


def day_bounds(establishment_id, first, last):
    """Du début du premier jour à la fin du dernier, à l'horloge du lieu."""
    if last < first or (last - first).days > 62:
        raise Refused("Choisissez une période de deux mois au plus.", code="PERIODE_INVALIDE")
    after = last + datetime.timedelta(days=1)
    return moment(establishment_id, first, "00:00"), moment(establishment_id, after, "00:00")


def of_day(establishment_id, day, outlet_id=None):
    start, end = day_bounds(establishment_id, day, day)
    rows = reservations().filter(
        establishment_id=establishment_id, starts_at__gte=start, starts_at__lt=end
    )
    if outlet_id:
        rows = rows.filter(outlet_id=outlet_id)
    return rows.prefetch_related("reminders").order_by("starts_at", "name")


def calendar(establishment_id, first, last, outlet_id=None) -> list[dict]:
    """Réservations et couverts attendus chaque jour ; les jours sans rien n'y sont pas."""
    start, end = day_bounds(establishment_id, first, last)
    rows = TableReservation.objects.filter(
        establishment_id=establishment_id,
        status__in=HOLDING,
        starts_at__gte=start,
        starts_at__lt=end,
    )
    if outlet_id:
        rows = rows.filter(outlet_id=outlet_id)
    days = rows.annotate(day=TruncDate("starts_at", tzinfo=zone(establishment_id))).values("day")
    return list(days.annotate(count=Count("id"), covers=Sum("covers")).order_by("day"))


def announced(outlet) -> list:
    """À montrer sur le plan : l'heure approche, ou les clients sont en retard (4.1)."""
    now = timezone.now()
    return list(
        reservations()
        .filter(
            outlet=outlet,
            status=Status.UPCOMING,
            starts_at__lte=now + datetime.timedelta(minutes=outlet.reservation_notice),
            ends_at__gt=now,
        )
        .order_by("starts_at")
    )


# Saisie.


def _customer(customer_id):
    customer = customers.resolve(customer_id)
    if customer.walk_in_establishment_id or customer.status == customer.Status.ANONYMISED:
        raise Refused("Choisissez une fiche client en service.", code="CLIENT_INACTIF")
    return customer


def _phone(customer) -> str:
    row = customer.contacts.exclude(channel="email").order_by("-is_primary", "created_at").first()
    return row.value[:30] if row else ""


def _warnings(row) -> tuple[str, str]:
    """(code, message) de ce qui mérite l'accord d'un responsable ; vides si tout va bien."""
    if not row.table_id:
        return "", ""
    found, code = [], ""
    others = TableReservation.objects.filter(
        table_id=row.table_id,
        status__in=HOLDING,
        starts_at__lt=row.ends_at,
        ends_at__gt=row.starts_at,
    ).exclude(pk=row.pk)
    # Des clients déjà repartis ne tiennent plus leur table.
    others = others.exclude(status=Status.SEATED, order__closed_at__isnull=False)
    other = others.order_by("starts_at").first()
    if row.covers > row.table.seats:
        code = "TABLE_TROP_PETITE"
        found.append(f"La table {row.table.number} n'a que {row.table.seats} places")
    if other:
        code = "TABLE_RESERVEE"
        begins, ends = (
            f"{when.astimezone(zone(row.establishment_id)):%H:%M}"
            for when in (other.starts_at, other.ends_at)
        )
        found.append(
            f"La table {row.table.number} est réservée de {begins} à {ends} ({other.name})"
        )
    return code, " ; ".join(found) + "." if found else ""


def _apply(row, *, day, time, duration, force, may_override, values) -> None:
    unknown = set(values) - FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    moved = day is not None or time is not None or duration is not None or not row.starts_at
    if moved:
        here = zone(row.establishment_id)
        if row.starts_at:
            local = row.starts_at.astimezone(here)
            day, time = day or local.date(), time or f"{local:%H:%M}"
            length = row.ends_at - row.starts_at
        starts_at = moment(row.establishment_id, day, time)
        if duration is not None:
            length = datetime.timedelta(minutes=duration)
        now = local_now(row.establishment_id)
        if starts_at != row.starts_at and starts_at < now - LATE:
            raise Refused("Cette heure est déjà passée.", code="HEURE_PASSEE")
        if (starts_at - now).days > MAX_DAYS:
            raise Refused("Réservez au plus un an à l'avance.", code="DATE_TROP_LOINTAINE")
        row.starts_at, row.ends_at = starts_at, starts_at + length
    if values.get("customer_id"):
        customer = _customer(values["customer_id"])
        values["customer_id"] = customer.pk
        for field, known in (
            ("name", customer.display_name[:100]),
            ("phone", _phone(customer)),
            ("email", customers.email_of(customer)),
        ):
            values[field] = (values.get(field) or "").strip() or known
    if values.get("table_id"):
        table = Table.objects.filter(
            pk=values["table_id"], outlet_id=row.outlet_id, status=RecordStatus.ACTIVE
        ).first()
        if table is None:
            raise Refused("Table inconnue dans ce point de vente.", code="TABLE_INCONNUE")
        row.table = table
    elif "table_id" in values:
        row.table = None
    for field in FIELDS - {"table_id"}:
        if field in values:
            value = values[field]
            setattr(row, field, value.strip() if isinstance(value, str) else value)
    if not row.name:
        raise Refused("Indiquez le nom du client.", code="NOM_OBLIGATOIRE")
    if moved or {"table_id", "covers"} & set(values):
        code, message = _warnings(row)
        if code and not force:
            raise Refused(message, code=code)
        if code and not may_override:
            raise PermissionRefused("Passer outre demande l'accord d'un responsable.")
        row.forced = bool(code)


def _traced(row) -> dict:
    """Ce que le journal garde ; ni téléphone, ni adresse."""
    return {
        "starts_at": row.starts_at.isoformat(),
        "covers": row.covers,
        "table": row.table.number if row.table_id else None,
        "status": row.status,
        "forced": row.forced,
    }


def _held(outlet_id) -> Outlet:
    """Même verrou que l'ouverture d'une commande : deux saisies ne prennent pas la même table."""
    return Outlet.objects.select_for_update().get(pk=outlet_id)


def create(
    *,
    establishment_id,
    outlet_id,
    key,
    day,
    time,
    duration=120,
    force=False,
    may_override=False,
    **values,
) -> TableReservation:
    if not key:
        raise Refused("En-tête Idempotency-Key obligatoire.", code="CLE_OBLIGATOIRE")
    with transaction.atomic():
        outlet = Outlet.objects.filter(pk=outlet_id, establishment_id=establishment_id).first()
        if outlet is None or outlet.status != RecordStatus.ACTIVE:
            raise Refused("Point de vente inconnu.", code="POINT_DE_VENTE_INCONNU")
        outlet = _held(outlet_id)
        existing = reservations().filter(idempotency_key=key).first()
        if existing:
            return existing
        row = TableReservation(
            establishment_id=establishment_id, outlet=outlet, idempotency_key=key
        )
        _apply(
            row,
            day=day,
            time=time,
            duration=duration,
            force=force,
            may_override=may_override,
            values=values,
        )
        row.save()
        audit.record("table_reservation.create", row, after=_traced(row))
        events.emit("order.changed")
    return reservations().get(pk=row.pk)


def _upcoming(reservation_id, expected_version) -> TableReservation:
    outlet_id = TableReservation.objects.values_list("outlet_id", flat=True).get(pk=reservation_id)
    _held(outlet_id)
    row = TableReservation.objects.select_for_update().get(pk=reservation_id)
    if row.version != expected_version:
        raise VersionConflict
    if row.status != Status.UPCOMING:
        raise Refused("Cette réservation n'est plus à venir.", code="RESERVATION_FERMEE")
    return row


def _changed(row, action, before) -> TableReservation:
    row.version += 1
    row.save()
    after = _traced(row) | ({"reason": row.cancel_reason} if row.cancel_reason else {})
    audit.record(f"table_reservation.{action}", row, before=before, after=after)
    events.emit("order.changed")
    return reservations().get(pk=row.pk)


def update(
    reservation_id,
    *,
    expected_version,
    day=None,
    time=None,
    duration=None,
    force=False,
    may_override=False,
    **values,
) -> TableReservation:
    with transaction.atomic():
        row = _upcoming(reservation_id, expected_version)
        before = _traced(row)
        _apply(
            row,
            day=day,
            time=time,
            duration=duration,
            force=force,
            may_override=may_override,
            values=values,
        )
        return _changed(row, "edit", before)


def cancel(reservation_id, *, expected_version, reason="") -> TableReservation:
    with transaction.atomic():
        row = _upcoming(reservation_id, expected_version)
        before = _traced(row)
        row.status, row.cancel_reason = Status.CANCELLED, (reason or "").strip()
        return _changed(row, "cancel", before)


def no_show(reservation_id, *, expected_version) -> TableReservation:
    with transaction.atomic():
        row = _upcoming(reservation_id, expected_version)
        if row.starts_at > timezone.now():
            raise Refused("L'heure réservée n'est pas encore passée.", code="TROP_TOT")
        before = _traced(row)
        row.status = Status.NO_SHOW
        return _changed(row, "no_show", before)


def seat(
    reservation_id,
    *,
    actor,
    may_serve,
    expected_version,
    table_id=None,
    covers=None,
    session_id=None,
    server_id=None,
) -> TableReservation:
    """Les clients sont là : ouvre leur commande, avec les couverts prévus ou ceux venus (4.2).

    La personne de l'accueil qui ne sert pas confie la commande à un serveur.
    """
    with transaction.atomic():
        row = _upcoming(reservation_id, expected_version)
        table_id = table_id or row.table_id
        if not table_id:
            raise Refused("Choisissez une table.", code="TABLE_OBLIGATOIRE")
        if server_id is None and not may_serve:
            raise Refused("Choisissez le serveur de cette table.", code="SERVEUR_A_CHOISIR")
        server_id = server_id or actor.user_id
        if server_id != actor.user_id and server_id not in {
            person["id"] for person in moves.waiters(row.establishment_id)
        }:
            raise Refused("Cette personne ne prend pas de commandes ici.", code="SERVEUR_INCONNU")
        before = _traced(row)
        order = orders.open_order(
            establishment_id=row.establishment_id,
            outlet_id=row.outlet_id,
            actor=replace(actor, user_id=server_id),
            key=f"table-reservation-{row.pk}-{row.version}",
            table_id=table_id,
            covers=covers or row.covers,
            session_id=session_id,
        )
        moves.entrust(order, server_id, actor)
        row.table, row.order, row.status = order.table, order, Status.SEATED
        return _changed(row, "seat", before)


# Réglages : ce que la réservation tient encore.


def expected_tables(outlet, kept) -> list[str]:
    """Tables retirées du plan alors qu'une réservation les attend."""
    rows = TableReservation.objects.filter(
        outlet=outlet, status=Status.UPCOMING, ends_at__gt=timezone.now(), table__isnull=False
    ).exclude(table_id__in=kept)
    return sorted(set(rows.values_list("table__number", flat=True)))


def expected_in(outlet) -> bool:
    return TableReservation.objects.filter(
        outlet=outlet, status=Status.UPCOMING, ends_at__gt=timezone.now()
    ).exists()


# Rappel par e-mail.


def _queue_reminders(establishment_id) -> None:
    hours = parameters.get("pos.reservation_reminder_hours", establishment_id)
    if not hours:
        return
    now, notice = timezone.now(), datetime.timedelta(hours=hours)
    rows = TableReservation.objects.filter(
        establishment_id=establishment_id,
        status=Status.UPCOMING,
        starts_at__gt=now,
        starts_at__lte=now + notice,
    ).exclude(email="")
    for row in rows:
        # Prise il y a peu : le client n'a rien oublié.
        if row.created_at > row.starts_at - notice:
            continue
        if row.reminders.filter(starts_at=row.starts_at).exists():
            continue
        reminder = TableReminder(reservation=row, starts_at=row.starts_at)
        outgoing.queue(reminder, row.email)
        reminder.save()


def _compose(reminder):
    """Rien si la réservation a été annulée ou déplacée entre-temps, ou si l'heure est passée."""
    row = reservations().get(pk=reminder.reservation_id)
    if (
        row.status != Status.UPCOMING
        or row.starts_at != reminder.starts_at
        or row.starts_at <= timezone.now()
        or not row.email
    ):
        return None
    place = Establishment.objects.get(pk=row.establishment_id)
    language = languages.of(row.customer, place) if row.customer else languages.code(place.language)
    local = row.starts_at.astimezone(zone(place.pk))
    day = languages.day(local.date(), language)
    subject = languages.say(
        language,
        f"{place.name} : rappel de votre réservation",
        f"{place.name}: reminder of your reservation",
    )
    body = languages.say(
        language,
        f"Bonjour {row.name},\n\nNous vous attendons le {day} à {local:%H:%M}, pour "
        f"{row.covers} personne(s), à {row.outlet.name}.\n\nEn cas d'empêchement, merci de nous "
        f"prévenir.\n\n{place.name}\n",
        f"Dear {row.name},\n\nWe look forward to seeing you on {day} at {local:%H:%M}, for "
        f"{row.covers} guest(s), at {row.outlet.name}.\n\nIf you cannot come, please let us "
        f"know.\n\n{place.name}\n",
    )
    return subject, body, []


def remind() -> int:
    """Rappels de l'organisation du contexte. Un message abandonné n'est pas un échec d'envoi :
    la réservation dit pourquoi."""
    places = TableReservation.objects.filter(
        status=Status.UPCOMING, starts_at__gt=timezone.now()
    ).values_list("establishment_id", flat=True)
    for establishment_id in set(places):
        _queue_reminders(establishment_id)
    return outgoing.deliver(TableReminder, _compose, lambda reminder: None)


# Le Socle prévient quand une fiche change.


def merged(keep, drop) -> None:
    TableReservation.objects.filter(customer=drop).update(customer=keep)


def anonymisation_blockers(customer) -> list[str]:
    expected = TableReservation.objects.filter(
        customer=customer, status=Status.UPCOMING, ends_at__gt=timezone.now()
    )
    return ["table réservée"] if expected.exists() else []


def anonymised(customer) -> None:
    """Efface les copies de l'identité et les remarques saisies librement."""
    rows = TableReservation.objects.filter(customer=customer)
    TableReminder.objects.filter(reservation__in=rows).update(email="")
    rows.update(name=ANONYMOUS, phone="", email="", note="")

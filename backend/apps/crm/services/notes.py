"""Remarques sur un client (spécifications du CRM, 4.3 et 4.5).

Le client peut demander ses données : une remarque s'écrit comme si on la lui lisait. Elle se
corrige 24 heures, puis se remplace ; l'ancienne reste tracée jusqu'à la fin de sa conservation.
"""

import datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, parameters

from ..models import CustomerFact, CustomerNote
from . import consents, tastes

CREATE, RESTRICTED, HIDE = (
    "customer_note.create",
    "customer_note.view_restricted",
    "customer_note.hide",
)
KEPT = "crm.note_retention_months"
CORRECTION = datetime.timedelta(hours=24)
Visibility = CustomerNote.Visibility


def readable(rights, user_id, places):
    """Les remarques des établissements visibles ; réservées, à leur auteur et à qui en a le droit.
    Masquées ou remplacées, elles ne restent lisibles que par qui peut masquer."""
    reserved = [pk for pk in places if rights.has(RESTRICTED, pk)]
    traced = [pk for pk in places if rights.has(HIDE, pk)]
    return CustomerNote.objects.filter(establishment__in=places).filter(
        Q(visibility=Visibility.ESTABLISHMENT) | Q(author=user_id) | Q(establishment__in=reserved),
        Q(hidden_at=None, replacement=None) | Q(establishment__in=traced),
    )


def listing(customer, rights, user_id, places) -> list[CustomerNote]:
    rows = readable(rights, user_id, places).filter(customer=customer)
    return list(
        rows.select_related("establishment", "author", "hidden_by", "replacement").order_by(
            "-created_at", "id"
        )
    )


def correctable(note, user_id) -> bool:
    return (
        note.author_id == user_id
        and note.hidden_at is None
        and getattr(note, "replacement", None) is None
        and timezone.now() - note.created_at < CORRECTION
    )


def _body(value) -> str:
    value = value.strip()
    if not value:
        raise Refused("Écrivez la remarque.", code="REMARQUE_VIDE")
    return value


def _told(note, action, **more) -> None:
    """Le journal dit qui et quoi, jamais le texte."""
    audit.record(f"customer_note.{action}", note.customer, after={"note_id": str(note.pk), **more})
    events.emit("crm.changed")


def create(customer_id, *, establishment_id, body, visibility, user_id) -> CustomerNote:
    with transaction.atomic():
        note = CustomerNote.objects.create(
            customer=tastes.subject(customer_id),
            establishment_id=establishment_id,
            body=_body(body),
            visibility=visibility,
            author_id=user_id,
        )
        _told(note, "create", visibility=visibility)
    return note


def _live(pk) -> CustomerNote:
    # Verrou sur la remarque seule : son éventuelle remplaçante se lit ensuite.
    note = CustomerNote.objects.select_for_update().get(pk=pk)
    if note.hidden_at or CustomerNote.objects.filter(replaces=note).exists():
        raise Refused("Cette remarque est déjà masquée ou remplacée.", code="REMARQUE_CLOSE")
    return note


def correct(pk, *, body, visibility, user_id) -> CustomerNote:
    with transaction.atomic():
        note = _live(pk)
        if not correctable(note, user_id):
            raise Refused(
                "Seul l'auteur corrige sa remarque, pendant 24 heures. Remplacez-la.",
                code="REMARQUE_FIGEE",
            )
        note.body, note.visibility = _body(body), visibility
        note.save(update_fields=["body", "visibility", "updated_at"])
        _told(note, "correct", visibility=visibility)
    return note


def replace(pk, *, body, visibility, user_id) -> CustomerNote:
    with transaction.atomic():
        old = _live(pk)
        note = CustomerNote.objects.create(
            customer=tastes.subject(old.customer_id),
            establishment_id=old.establishment_id,
            body=_body(body),
            visibility=visibility,
            author_id=user_id,
            replaces=old,
        )
        _told(note, "replace", replaces=str(old.pk), visibility=visibility)
    return note


def hide(pk, *, reason, user_id) -> None:
    reason = reason.strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        note = _live(pk)
        note.hidden_at, note.hidden_by_id, note.hidden_reason = timezone.now(), user_id, reason
        note.save(update_fields=["hidden_at", "hidden_by", "hidden_reason", "updated_at"])
        _told(note, "hide")


def expire(now=None) -> int:
    """Efface les remarques d'un client qui n'est pas passé depuis la durée choisie (RG-PRE-04).
    Un séjour en cours est un passage ; une remarque plus récente que la durée attend."""
    limit = consents.months_ago(parameters.get(KEPT), now)
    came = CustomerFact.objects.filter(
        kind__in=["stay", "visit", "event"], profile__isnull=False
    ).filter(Q(occurred_on__gte=limit.date()) | Q(ends_on__gte=limit.date(), kind="stay"))
    gone = CustomerNote.objects.filter(created_at__lt=limit).exclude(
        customer__in=came.values("profile__customer")
    )
    with transaction.atomic():
        rows = list(gone.select_related("customer"))
        for customer in {row.customer for row in rows}:
            audit.record(
                "customer_note.expire",
                customer,
                after={"count": sum(row.customer_id == customer.pk for row in rows)},
            )
        CustomerNote.objects.filter(pk__in=[row.pk for row in rows]).delete()
    return len(rows)


def merged(keep, drop) -> None:
    CustomerNote.objects.filter(customer=drop).update(customer=keep)

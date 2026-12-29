"""Demandes du client sur ses données : accès et effacement (spécifications du CRM, 11.4).

L'effacement lui-même se fait dans le Socle, qui refuse s'il reste un solde ou un séjour en cours.
"""

import datetime

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, notifications
from apps.socle.models import Customer
from apps.socle.services import customers

from ..models import CustomerNote, CustomerPreference, DataRequest
from . import tastes

EXPORT = "customer_profile.export"
# Le plus court des délais cités par les spécifications.
ANSWER = datetime.timedelta(days=30)
WARNING = datetime.timedelta(days=7)
Kind, Status = DataRequest.Kind, DataRequest.Status


def _changed(row, action, **after) -> None:
    audit.record(f"data_request.{action}", row.customer, after={"kind": row.kind, **after})
    events.emit("crm.changed")


def create(
    customer_id, *, kind, establishment_id, received_on, identity_checked, user_id
) -> DataRequest:
    if not identity_checked:
        raise Refused("Vérifiez d'abord l'identité du client.", code="IDENTITE_A_VERIFIER")
    if received_on > tastes.today(establishment_id):
        raise Refused("Cette date est dans le futur.", code="DATE_IMPOSSIBLE")
    with transaction.atomic():
        customer = customers.resolve(customer_id)
        if customer.status == Customer.Status.ANONYMISED or customer.walk_in_establishment_id:
            raise Refused("Cette fiche ne contient rien à remettre.", code="CLIENT_INACTIF")
        Customer.objects.select_for_update().get(pk=customer.pk)
        if DataRequest.objects.filter(customer=customer, kind=kind, status=Status.OPEN).exists():
            raise Refused("La même demande est déjà ouverte.", code="DEMANDE_OUVERTE")
        row = DataRequest.objects.create(
            customer=customer,
            establishment_id=establishment_id,
            kind=kind,
            received_on=received_on,
            due_on=received_on + ANSWER,
            identity_checked_by_id=user_id,
        )
        _changed(row, "create", due_on=str(row.due_on))
        _notify(row, "data_request.received")
    return row


def _notify(row, kind) -> None:
    notifications.notify_holders(
        EXPORT, row.establishment_id, kind, number=row.customer.number, day=f"{row.due_on}"
    )


def _open(pk) -> DataRequest:
    row = DataRequest.objects.select_for_update().get(pk=pk)
    if row.status != Status.OPEN:
        raise Refused("Cette demande est close.", code="DEMANDE_CLOSE")
    return row


def given(pk) -> DataRequest:
    """Le fichier part : noté sur la demande et journalisé. Il n'est gardé nulle part."""
    with transaction.atomic():
        row = _open(pk)
        if row.kind != Kind.ACCESS:
            raise Refused("Cette demande n'appelle pas de fichier.", code="DEMANDE_SANS_FICHIER")
        row.file_given_at = timezone.now()
        row.save(update_fields=["file_given_at", "updated_at"])
        _changed(row, "file")
        audit.record("customer_profile.export", row.customer, after={"request_id": str(row.pk)})
    return row


def close(pk, *, refusal_reason="", user_id) -> DataRequest:
    """Répondue, ou refusée avec un motif. Un effacement se clôt seul, une fois la fiche
    anonymisée."""
    reason = refusal_reason.strip()
    with transaction.atomic():
        row = _open(pk)
        if not reason and row.kind == Kind.ERASURE:
            raise Refused(
                "Anonymisez la fiche du client : la demande se clôt alors seule. Sinon, écrivez "
                "le motif du refus.",
                code="EFFACEMENT_A_FAIRE",
            )
        if not reason and row.file_given_at is None:
            raise Refused("Produisez d'abord le fichier du client.", code="FICHIER_A_REMETTRE")
        _end(row, Status.REFUSED if reason else Status.ANSWERED, user_id, reason)
    return row


def _end(row, status, user_id=None, reason="") -> None:
    row.status, row.closed_at, row.closed_by_id = status, timezone.now(), user_id
    row.refusal_reason = reason
    row.save()
    _changed(row, "close", status=status)


def remind() -> int:
    """Sept jours avant l'échéance, une fois."""
    count = 0
    for row in DataRequest.objects.filter(
        status=Status.OPEN, reminded=False, due_on__lte=timezone.localdate() + WARNING
    ).select_related("customer"):
        _notify(row, "data_request.due")
        row.reminded = True
        row.save(update_fields=["reminded", "updated_at"])
        count += 1
    return count


# Fusion et anonymisation, dans la transaction du Socle.


def merged(keep, drop) -> None:
    """Deux demandes ouvertes du même type n'en font qu'une, avec l'échéance la plus proche."""
    for row in DataRequest.objects.filter(customer=drop):
        twin = DataRequest.objects.filter(customer=keep, kind=row.kind, status=Status.OPEN).first()
        if row.status == Status.OPEN and twin is not None:
            twin.due_on = min(twin.due_on, row.due_on)
            twin.received_on = min(twin.received_on, row.received_on)
            twin.save(update_fields=["due_on", "received_on", "updated_at"])
            row.delete()
            continue
        row.customer = keep
        row.save(update_fields=["customer", "updated_at"])


def anonymised(customer) -> None:
    """Préférences, remarques et textes libres s'effacent (RG-PRF-05) ; l'anniversaire part avec
    le profil. Les demandes restent, sans leur motif : elles prouvent qu'on a répondu."""
    CustomerPreference.objects.filter(customer=customer).delete()
    CustomerNote.objects.filter(customer=customer).delete()
    for row in DataRequest.objects.filter(customer=customer, status=Status.OPEN):
        _end(row, Status.ANSWERED)
    DataRequest.objects.filter(customer=customer).update(refusal_reason="")

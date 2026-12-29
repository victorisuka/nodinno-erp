"""Retours du prestataire d'envoi (7.6, 7.7, 15.3).

Le prestataire signe chaque appel. Son message ne porte que notre référence, jamais une adresse :
nous l'avons écrite dans l'en-tête `X-Nodinno-Ref` de l'envoi.
"""

import hashlib
import hmac
import time
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q

from apps.core.context import tenant_context
from apps.core.errors import NotFound
from apps.core.models import Organisation

from ..models import Campaign, Channel, DeadContact, Message, MessageEvent, Method, Purpose
from . import campaigns, consents, contacts

HEADER = "X-Nodinno-Ref"
GENERIC = "generique"
AGE = 300
Kind = MessageEvent.Kind
FROM_PROVIDER = [Kind.DELIVERED, Kind.LASTING, Kind.TEMPORARY, Kind.COMPLAINT]
# Pour mille messages remis (7.7).
ALERT, SUSPEND = 1, 3
STATES = {Kind.DELIVERED: Message.Status.DELIVERED, Kind.LASTING: Message.Status.BOUNCED}


def reference(message) -> str:
    return f"{message.organisation_id.hex}.{message.pk.hex}"


def signed(adapter, body, stamp, signature) -> None:
    """Signature vérifiée, rejeu refusé après cinq minutes ; sans secret, la route n'existe pas."""
    secret = settings.MESSAGING_WEBHOOK_SECRET
    if adapter != GENERIC or not secret:
        raise NotFound
    wanted = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    fresh = stamp.isdigit() and abs(time.time() - int(stamp)) <= AGE
    if not (hmac.compare_digest(wanted.encode(), signature.encode()) and fresh):
        raise NotFound


def receive(rows) -> int:
    """[{id, ref, kind, at}] ; une référence inconnue est passée, un retour répété aussi."""
    count = 0
    for row in rows:
        organisation, _, message = row["ref"].partition(".")
        try:
            organisation, message = UUID(organisation), UUID(message)
        except ValueError:
            continue
        with tenant_context(organisation_id=organisation):
            if Organisation.objects.filter(pk=organisation).exists():
                count += _one(message, row)
    return count


def _one(message_id, row) -> bool:
    with transaction.atomic():
        found = Message.objects.filter(pk=message_id).first()
        if found is None or found.status not in Message.LEFT:
            return False
        # La campagne d'abord, comme à l'envoi : deux verrous, toujours dans le même ordre.
        campaign = Campaign.objects.select_for_update().get(pk=found.campaign_id)
        message = Message.objects.select_for_update().get(pk=found.pk)
        if MessageEvent.objects.filter(provider_event_id=row["id"]).exists():
            return False
        MessageEvent.objects.create(
            message=message, kind=row["kind"], occurred_at=row["at"], provider_event_id=row["id"]
        )
        _settle(message)
        if row["kind"] == Kind.LASTING:
            quarantine(message)
        if row["kind"] == Kind.COMPLAINT:
            _complained(message, campaign)
    return True


def _settle(message) -> None:
    """L'ordre des dates du prestataire décide, pas celui de l'arrivée (15.1)."""
    last = message.events.filter(kind__in=STATES).order_by("-occurred_at", "-created_at").first()
    if last and message.status != STATES[last.kind]:
        message.status = STATES[last.kind]
        message.reason = "adresse" if last.kind == Kind.LASTING else ""
        message.save()


def quarantine(message) -> None:
    DeadContact.objects.get_or_create(contact_hash=message.contact_hash, channel=message.channel)


def _complained(message, campaign) -> None:
    """Signaler un message comme indésirable, c'est se retirer : plus aucun usage par ce canal."""
    if message.customer_id:
        known = {contacts.digest(row.value): row.pk for row in contacts.of(message.customer)}
        contact_id = known.get(message.contact_hash)
        if contact_id:
            consents.withdraw(
                message.customer_id,
                establishment_id=campaign.establishment_id,
                method=Method.COMPLAINT,
                targets=[(contact_id, Channel.EMAIL, purpose) for purpose in Purpose.values],
            )
    counted = campaign.messages.aggregate(
        reached=Count("pk", filter=Q(status__in=[Message.Status.SENT, Message.Status.DELIVERED])),
        upset=Count("pk", filter=Q(events__kind=Kind.COMPLAINT), distinct=True),
    )
    rate = 1000 * counted["upset"] / max(counted["reached"], 1)
    if rate >= SUSPEND and campaign.status == Campaign.Status.RUNNING:
        campaigns.pause(campaign.pk, why="plaintes")
    elif rate >= ALERT:
        campaigns.tell(campaign, "campaign.complaints", count=counted["upset"])

"""Qui recevra le message : du segment jusqu'aux retenus, étape par étape (7.1, 7.3).

Le décompte prépare ; il n'autorise rien. Les mêmes contrôles se refont pour chaque personne, juste
avant de lui écrire (`barrier`).
"""

import datetime

from django.db.models import Count, Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import parameters
from apps.pms.services import vigilance
from apps.socle.models import Customer, CustomerContact

from ..models import Channel, Complaint, DeadContact, Decision, Message, Purpose
from . import automations, consents, contacts, segments

CAP, CAP_DAYS = "crm.solicitation_max", "crm.solicitation_days"
STEPS = ["vises", "joignables", "avec_accord", "sous_plafond", "retenus"]
# Pourquoi un message n'est pas parti. « Règle interne » ne dit jamais laquelle.
NO_CONTACT, NO_CONSENT = "injoignable", "accord"
ASKED = "deja_questionne"
CAPPED, INTERNAL, TWIN, INACTIVE = "plafond", "regle_interne", "doublon", "fiche_inactive"
CHUNK = 5000


def _since():
    return timezone.now() - datetime.timedelta(days=parameters.get(CAP_DAYS))


def _book(channel):
    """Où se lit l'adresse de ce canal, dans la fiche du client."""
    return contacts.EMAIL if channel == Channel.EMAIL else contacts.PHONE


def dead(hashes, channel) -> set:
    rows = DeadContact.objects.filter(contact_hash__in=hashes, channel=channel)
    return set(rows.values_list("contact_hash", flat=True))


def kept_back(customer_ids, purpose) -> set:
    """Une offre n'est pas pour qui se plaint, ni pour qui figure sur la liste de vigilance."""
    if purpose == Purpose.SURVEY:
        return set()
    upset = Complaint.objects.filter(customer__in=customer_ids, status__in=Complaint.LIVE)
    return set(upset.values_list("customer_id", flat=True)) | vigilance.flagged(customer_ids)


def _solicited(field, values) -> dict:
    """Messages commerciaux reçus sur la période, tous canaux et tous établissements (RG-CAM-05)."""
    rows = Message.objects.filter(
        **{f"{field}__in": values}, status__in=Message.LEFT, sent_at__gt=_since()
    )
    return dict(rows.values_list(field).annotate(n=Count("pk")))


def people(campaign):
    """Ceux du segment aujourd'hui, ou ceux de la liste figée."""
    rows = segments.members(campaign.segment, campaign.list_id)
    return list(rows.order_by().values_list("customer_id", flat=True))


def count(campaign) -> tuple[dict, list]:
    """({étape: nombre}, clients retenus)."""
    everyone, purpose, channel = people(campaign), campaign.purpose, campaign.channel
    entity = campaign.establishment.legal_entity_id
    found, retained, taken = dict.fromkeys(STEPS, 0), [], set()
    found["vises"] = len(everyone)
    cap = parameters.get(CAP)
    for start in range(0, len(everyone), CHUNK):
        ids = everyone[start : start + CHUNK]
        known = {}
        rows = CustomerContact.objects.filter(customer_id__in=ids, channel=_book(channel))
        for pk, value in rows.values_list("customer_id", "value"):
            known.setdefault(pk, set()).add(contacts.digest(value))
        gone = dead({h for hashes in known.values() for h in hashes}, channel)
        found["joignables"] += sum(bool(hashes - gone) for hashes in known.values())
        agreed = consents.reachable_at(ids, purpose=purpose, legal_entity_id=entity)
        first = {}
        for pk in ids:
            for value in agreed.get(pk, {}).get(channel, ()):
                hashed = contacts.digest(value)
                if hashed not in gone:
                    first[pk] = hashed
                    break
        found["avec_accord"] += len(first)
        by_person = _solicited("customer_id", list(first))
        by_contact = _solicited("contact_hash", list(first.values()))
        under = [
            pk
            for pk, hashed in first.items()
            if max(by_person.get(pk, 0), by_contact.get(hashed, 0)) < cap
        ]
        found["sous_plafond"] += len(under)
        back = kept_back(under, purpose)
        for pk in under:
            if pk not in back and first[pk] not in taken:
                taken.add(first[pk])
                retained.append(pk)
    found["retenus"] = len(retained)
    return found, retained


def barrier(message, campaign) -> tuple:
    """Peut-on lui écrire maintenant ? (contact, accord, "") ou (None, None, raison)."""
    customer, channel = message.customer, campaign.channel
    if customer is None or customer.status != Customer.Status.ACTIVE:
        return None, None, INACTIVE
    known = [row for row in contacts.of(customer) if row.channel == _book(channel)]
    gone = dead([contacts.digest(row.value) for row in known], channel)
    known = [row for row in known if contacts.digest(row.value) not in gone]
    if not known:
        return None, None, NO_CONTACT
    for contact in known:
        try:
            proof = consents.can_contact(
                customer.pk,
                contact.value,
                channel=channel,
                purpose=campaign.purpose,
                legal_entity_id=campaign.establishment.legal_entity_id,
            )
        except Refused:
            continue
        break
    else:
        return None, None, NO_CONSENT
    assert proof.decision == Decision.GRANTED  # noqa: S101 (le contrat de `can_contact`)
    hashed = proof.contact_hash
    others = Message.objects.exclude(pk=message.pk).filter(status__in=Message.LEFT)
    if others.filter(campaign=campaign, contact_hash=hashed, occasion=message.occasion).exists():
        return None, None, TWIN
    mine = Q(customer=customer) | Q(contact_hash=hashed)
    if others.filter(mine, sent_at__gt=_since()).count() >= parameters.get(CAP):
        return None, None, CAPPED
    if campaign.survey_id and automations.asked_lately([customer.pk], but=message.pk):
        return None, None, ASKED
    if kept_back([customer.pk], campaign.purpose):
        return None, None, INTERNAL
    return contact, proof, ""

"""Contacts d'un client et leur empreinte. Le Socle garde les valeurs ; le CRM ne les copie pas."""

import hashlib
import hmac

from django.conf import settings

from apps.core.errors_identity import Refused
from apps.socle.models import Customer, CustomerContact
from apps.socle.services import customers

from ..models import Channel

PHONE, EMAIL = CustomerContact.Channel.PHONE, CustomerContact.Channel.EMAIL
# Un accord par téléphone distingue le SMS, la messagerie et l'appel (5.1).
CHANNELS = {EMAIL: (Channel.EMAIL,), PHONE: (Channel.SMS, Channel.MESSAGING, Channel.CALL)}


def digest(value: str) -> str:
    """Empreinte à clé : un numéro ne se retrouve pas en les essayant tous."""
    key = hashlib.sha256(f"contact:{settings.FIELD_ENCRYPTION_KEY}".encode()).digest()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def normalised(raw: str) -> str:
    """Numéro international ou adresse en minuscules ; refuse ce qui n'est ni l'un ni l'autre."""
    return customers.normalise_email(raw) if "@" in raw else customers.normalise_phone(raw)


def masked(value: str) -> str:
    """Assez pour que le client le reconnaisse, pas pour qu'un autre l'apprenne."""
    if "@" in value:
        name, _, domain = value.partition("@")
        return f"{name[:1]}•••@{domain}"
    return f"•••• {value[-4:]}"


def of(customer) -> list[CustomerContact]:
    return list(customer.contacts.order_by("-is_primary", "created_at", "id"))


def family(customer) -> list:
    """La fiche et celles fusionnées en elle : leurs lignes du journal restent les siennes."""
    found, parents = [customer.pk], [customer.pk]
    while parents:
        parents = list(
            Customer.objects.filter(merged_into_id__in=parents).values_list("pk", flat=True)
        )
        found += parents
    return found


def reachable(customer_id) -> Customer:
    """Client à qui l'on peut poser la question : connu, actif et majeur."""
    from django.utils import timezone

    customer = customers.resolve(customer_id)
    if customer.status != Customer.Status.ACTIVE:
        raise Refused("Cette fiche client n'est plus active.", code="CLIENT_INACTIF")
    if customer.walk_in_establishment_id:
        raise Refused("Un client de passage n'a pas d'accord de contact.", code="CLIENT_DE_PASSAGE")
    if customer.birth_date:  # RG-PRF-06.
        today, born = timezone.localdate(), customer.birth_date
        if today.year - born.year - ((today.month, today.day) < (born.month, born.day)) < 18:
            raise Refused("Aucun accord ne se recueille pour un mineur.", code="CLIENT_MINEUR")
    return customer

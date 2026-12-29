"""Expéditeur des campagnes : une adresse par établissement, un domaine vérifié (7.7).

Quatre enregistrements du domaine sont lus : SPF, DKIM, DMARC, et une preuve que ce domaine est bien
à cette organisation. Sans elle, un autre client de Nodinno pourrait écrire en son nom.
"""

import datetime
import hashlib
import hmac

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, bulk_mail, dns, events, notifications
from apps.core.services.legal_entities import VersionConflict

from ..models import MailSender

CHECKS = ["propriete", "spf", "dkim", "dmarc"]
AGAIN = datetime.timedelta(days=1)


def of(establishment_id) -> MailSender | None:
    return MailSender.objects.filter(establishment=establishment_id).first()


def domain(sender) -> str:
    return sender.address.rpartition("@")[2].lower()


def proof(sender) -> str:
    """À publier sur le domaine ; il dépend de l'organisation, pas d'un tirage."""
    key = hashlib.sha256(f"domaine:{settings.FIELD_ENCRYPTION_KEY}".encode()).digest()
    said = f"{sender.organisation_id}:{domain(sender)}".encode()
    return f"nodinno-verification={hmac.new(key, said, hashlib.sha256).hexdigest()[:32]}"


def records(sender) -> list[dict]:
    """Ce que l'organisation publie chez son hébergeur de domaine."""
    name = domain(sender)
    spf = f"v=spf1 {settings.CAMPAIGN_SPF} ~all" if settings.CAMPAIGN_SPF else ""
    found = {
        "propriete": (name, proof(sender)),
        "spf": (name, spf),
        "dkim": (f"{sender.dkim_selector}._domainkey.{name}", ""),
        "dmarc": (f"_dmarc.{name}", "v=DMARC1; p=quarantine"),
    }
    return [
        {"check": check, "name": found[check][0], "value": found[check][1], "ok": known}
        for check in CHECKS
        for known in [bool(sender.checks.get(check))]
    ]


def ready(establishment_id) -> MailSender:
    """L'expéditeur prêt à servir ; sinon, la raison."""
    sender = of(establishment_id)
    if sender is None or sender.verified_at is None:
        raise Refused(
            "Le domaine d'envoi de cet établissement n'est pas vérifié. Réglez-le dans les "
            "réglages de la relation client.",
            code="EXPEDITEUR_NON_VERIFIE",
        )
    if not bulk_mail.ready():
        raise Refused(
            "Aucun serveur d'envoi n'est réglé pour les campagnes.", code="ENVOI_NON_CONFIGURE"
        )
    return sender


def save(establishment_id, *, address, dkim_selector, reply_to="", version=0) -> MailSender:
    """Une autre adresse ou une autre clé se vérifie de nouveau."""
    with transaction.atomic():
        Establishment.objects.select_for_update().get(pk=establishment_id)
        sender = of(establishment_id)
        if version != (sender.version if sender else 0):
            raise VersionConflict
        address, before = address.lower(), None
        if sender is None:
            sender = MailSender(establishment_id=establishment_id, version=0)
        else:
            before = {"address": sender.address, "dkim_selector": sender.dkim_selector}
            same = domain(sender) == address.rpartition("@")[2]
            if not same or sender.dkim_selector != dkim_selector:
                sender.checks, sender.checked_at, sender.verified_at = {}, None, None
        sender.address, sender.reply_to = address, reply_to.lower()
        sender.dkim_selector = dkim_selector
        sender.version += 1
        sender.save()
        audit.record(
            "mail_sender.edit",
            sender,
            before=before,
            after={"address": sender.address, "dkim_selector": dkim_selector},
        )
        events.emit("crm.changed")
    return sender


def _found(sender) -> dict:
    name = domain(sender)
    base = dns.txt(name)
    spf = [row.lower().split() for row in base if row.lower().startswith("v=spf1")]
    wanted = settings.CAMPAIGN_SPF.lower()
    key = "".join(dns.txt(f"{sender.dkim_selector}._domainkey.{name}")).replace(" ", "")
    policy = [r.replace(" ", "").lower() for r in dns.txt(f"_dmarc.{name}")]
    return {
        "propriete": proof(sender) in [row.strip() for row in base],
        # Deux enregistrements SPF s'annulent : il en faut un seul.
        "spf": len(spf) == 1 and (not wanted or wanted in spf[0]),
        # « p= » vide : la clé est révoquée.
        "dkim": any(part.startswith("p=") and len(part) > 2 for part in key.split(";")),
        "dmarc": any(row.startswith("v=dmarc1") and ";p=" in row for row in policy),
    }


def verify(establishment_id) -> MailSender:
    """Lit le domaine maintenant. Le réseau est lu avant d'écrire quoi que ce soit."""
    sender = of(establishment_id)
    if sender is None:
        raise Refused("Donnez d'abord l'adresse d'envoi.", code="EXPEDITEUR_ABSENT")
    try:
        found = _found(sender)
    except dns.Unavailable, ValueError:
        raise Refused(
            "Le domaine n'a pas pu être lu. Réessayez dans quelques minutes.",
            code="DOMAINE_ILLISIBLE",
        ) from None
    with transaction.atomic():
        now, row = timezone.now(), MailSender.objects.select_for_update().get(pk=sender.pk)
        if row.version != sender.version:
            raise VersionConflict
        known = row.verified_at
        row.checks, row.checked_at = found, now
        row.verified_at = (known or now) if all(found.values()) else None
        row.save()
        if bool(known) != bool(row.verified_at):
            audit.record("mail_sender.verify", row, after={"address": row.address, **found})
        if known and not row.verified_at:
            _lost(row)
        events.emit("crm.changed")
    return row


def _lost(row) -> None:
    from . import campaigns

    campaigns.sender_lost(row.establishment_id)
    notifications.notify_holders(
        "crm_config.manage", row.establishment_id, "campaign.sender_lost", domain=domain(row)
    )


def follow() -> int:
    """Chaque jour : un domaine vérifié peut cesser de l'être."""
    due = MailSender.objects.filter(
        verified_at__isnull=False, checked_at__lte=timezone.now() - AGAIN
    )
    count = 0
    for establishment_id in list(due.values_list("establishment_id", flat=True)):
        try:
            verify(establishment_id)
        except Refused:
            continue  # Pas de réponse n'est pas une absence : on relira.
        count += 1
    return count

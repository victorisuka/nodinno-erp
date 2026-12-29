"""Écrire aux personnes d'une campagne, une par une (7.3, 7.7).

Trois temps, chacun dans sa transaction : contrôler et réserver le message, l'envoyer, noter le
résultat. Un arrêt brutal entre les deux derniers laisse un message réservé : il n'est jamais
renvoyé, car mieux vaut un message perdu qu'un message reçu deux fois.
"""

import datetime
import logging
import time
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Organisation
from apps.core.services import bulk_mail, parameters, sms
from apps.socle.services import languages

from ..models import Campaign, Channel, CustomerMetric, Message
from . import (
    audiences,
    automations,
    campaigns,
    letters,
    links,
    loyalty,
    returns,
    senders,
    surveys,
    texting,
)

FROM_HOUR, TO_HOUR = "crm.sending_from_hour", "crm.sending_to_hour"
Status = Message.Status
log = logging.getLogger(__name__)
# Trois essais en tout pour un refus passager (7.6).
DELAYS = [datetime.timedelta(minutes=15), datetime.timedelta(hours=2)]
OUTAGE_PAUSE = datetime.timedelta(minutes=5)
OUTAGE_LIMIT = datetime.timedelta(hours=24)  # RG-CAM-07.
LOST = datetime.timedelta(minutes=15)
SECONDS = 45  # La tâche revient chaque minute.
MORE, LATER = "encore", "plus_tard"


def open_now(establishment, now=None) -> bool:
    zone = ZoneInfo(establishment.timezone or timezone.get_current_timezone_name())
    hour = (now or timezone.now()).astimezone(zone).hour
    return (
        parameters.get(FROM_HOUR, establishment.pk)
        <= hour
        < parameters.get(TO_HOUR, establishment.pk)
    )


def _last_visit(customer, language) -> str:
    rows = CustomerMetric.objects.filter(profile__customer=customer)
    last = rows.aggregate(n=Max("last_visit_on"))["n"]
    return languages.day(last, language) if last else ""


def _written(message, campaign, sender, contact):
    """L'enveloppe ou le SMS, prêt à partir."""
    customer, place = message.customer, campaign.establishment
    language = letters.language_for(campaign.contents, customer, place)
    token = links.for_message(customer, place, contact.value, message)
    page = f"{settings.FRONTEND_URL}/mes-preferences/{token}"
    if language == languages.ENGLISH:
        page += "?lang=en"
    public = f"{settings.FRONTEND_URL}/api/v1/crm/public"
    values = {
        "prenom": customer.first_name,
        "etablissement": place.name,
        "dernier_passage": _last_visit(customer, language),
        "code": campaign.code,
        **loyalty.fields(customer, place.pk, language),
    }
    extra = surveys.invite(message, campaign.survey, language) if campaign.survey_id else None
    if campaign.channel == Channel.SMS:
        text = letters.short(
            campaign.contents,
            language,
            values=values,
            establishment=place,
            stop=texting.stop(place.pk, language, page),
            offer=campaigns.offer_of(campaign),
            extra=extra,
        )
        message.parts = sms.size(text).parts
        message.save(update_fields=["parts", "updated_at"])
        return sms.Text(contact.value, sender, text, returns.reference(message))
    letter = letters.write(
        campaign.contents,
        language,
        values=values,
        purpose=campaign.purpose,
        establishment=place,
        stop_url=page,
        offer=campaigns.offer_of(campaign),
        extra=extra,
        link=lambda rank, url: f"{public}/clicks/{token}/{language}/{rank}",
    )
    return bulk_mail.Envelope(
        recipient=contact.value,
        name=place.name,
        address=sender.address,
        reply_to=sender.reply_to or place.email,
        subject=letter.subject,
        text=letter.text,
        html=letter.html,
        images=letter.images,
        headers={
            # Désinscription en un clic (RFC 8058), en plus du lien visible.
            "List-Unsubscribe": f"<{public}/unsubscribe/{token}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            returns.HEADER: returns.reference(message),
        },
    )


def _sender(campaign):
    """Qui signe : une adresse vérifiée, ou un nom d'expéditeur de SMS."""
    if campaign.channel == Channel.SMS:
        try:
            return texting.ready(campaign.establishment_id)
        except Refused:
            return None
    sender = senders.of(campaign.establishment_id)
    return sender if sender and sender.verified_at else None


def _forget(campaign, rows, why) -> None:
    """Un message automatique survit à une panne ; ce qui attendait depuis un jour, non."""
    count = rows.update(status=Status.DROPPED, reason=why, next_attempt_at=None)
    campaign.outage_since = campaign.retry_at = None
    campaign.save()
    if count:
        campaigns.tell(campaign, "campaign.abandoned", count=count)


def _reserve(campaign_id):
    """(message, enveloppe) à envoyer ; MORE : un autre suit peut-être ; LATER : rien à faire."""
    with transaction.atomic():
        now = timezone.now()
        campaign = (
            Campaign.objects.select_for_update(of=("self",))
            .select_related("establishment", "survey")
            .get(pk=campaign_id)
        )
        if campaign.status != Campaign.Status.RUNNING:
            return LATER
        rows = campaign.messages.all()
        rows.filter(status=Status.SENDING, sent_at__lte=now - LOST).update(
            status=Status.DROPPED, reason="interrompu"
        )
        if campaign.outage_since and campaign.outage_since <= now - OUTAGE_LIMIT:
            if campaign.trigger:
                _forget(campaign, rows.filter(status=Status.QUEUED), "panne")
            else:
                campaigns.end(campaign, Campaign.Status.DONE, "panne")
            return LATER
        if campaign.offer_until and campaign.offer_until < campaigns.day_at(campaign.establishment):
            if campaign.trigger:
                campaigns.pause(campaign.pk, why="offre_finie")
            else:
                campaigns.end(campaign, Campaign.Status.DONE, "offre_finie")
            return LATER
        if campaign.trigger:
            # Un vœu ou un merci qui arrive une semaine trop tard ne se dit plus.
            late = rows.filter(status=Status.QUEUED, created_at__lte=now - automations.STALE)
            late.update(status=Status.DROPPED, reason="trop_tard", next_attempt_at=None)
            start = campaigns.day_at(campaign.establishment, campaign.scheduled_at)
            automations.fill(campaign, campaigns.day_at(campaign.establishment), start, now)
        if not rows.filter(status__in=[Status.QUEUED, Status.SENDING]).exists():
            if campaign.trigger:
                return LATER
            campaigns.end(campaign, Campaign.Status.DONE)
            return LATER
        if (campaign.retry_at and campaign.retry_at > now) or not open_now(campaign.establishment):
            return LATER
        message = (
            rows.select_for_update(of=("self",))
            .select_related("customer")
            .filter(status=Status.QUEUED, next_attempt_at__lte=now)
            .order_by("next_attempt_at", "pk")
            .first()
        )
        if message is None:
            return LATER
        sender = _sender(campaign)
        if sender is None:
            closed = campaign.channel == Channel.SMS
            campaigns.pause(campaign.pk, why="canal_ferme" if closed else "expediteur")
            return LATER
        contact, proof, why = audiences.barrier(message, campaign)
        message.next_attempt_at = None
        if why:
            message.status, message.reason = Status.SKIPPED, why
            message.save()
            return MORE
        message.status, message.sent_at = Status.SENDING, now
        message.contact_hash, message.consent = proof.contact_hash, proof
        message.attempts += 1
        message.save()
        try:
            with transaction.atomic():
                return message, _written(message, campaign, sender, contact)
        except Exception:
            # Ce message ne s'écrit pas : il ne bloque pas les suivants.
            log.exception("Message %s illisible.", message.pk)
            message.status, message.reason = Status.DROPPED, "erreur"
            message.save()
            return MORE


def _note(message, result) -> bool:
    """Garde le résultat ; faux si le serveur d'envoi ne répond plus."""
    with transaction.atomic():
        now = timezone.now()
        campaign = Campaign.objects.select_for_update().get(pk=message.campaign_id)
        row = Message.objects.select_for_update().get(pk=message.pk)
        if isinstance(result, bulk_mail.Outage):
            campaign.outage_since = campaign.outage_since or now
            campaign.retry_at = now + OUTAGE_PAUSE
            campaign.save()
            _requeue(row, campaign, now, attempts=row.attempts - 1)
            return False
        if campaign.outage_since:
            campaign.outage_since = campaign.retry_at = None
            campaign.save()
        if result is None:
            # Un retour du prestataire a pu arriver avant nous.
            if row.status == Status.SENDING:
                row.status = Status.SENT
                row.save()
        elif isinstance(result, bulk_mail.TemporaryRefusal):
            if row.attempts <= len(DELAYS):
                _requeue(row, campaign, now + DELAYS[row.attempts - 1], attempts=row.attempts)
            else:
                row.status, row.reason = Status.BOUNCED, "passager"
                row.save()
        else:
            row.status = Status.BOUNCED
            row.reason = "adresse" if result.lasting else "contenu"
            row.save()
            if result.lasting:
                returns.quarantine(row)
    return True


def _requeue(row, campaign, when, *, attempts) -> None:
    """Rien n'est parti : la preuve et la date se reprendront au prochain essai."""
    row.status, row.next_attempt_at, row.attempts = Status.QUEUED, when, attempts
    row.sent_at = row.consent = None
    row.contact_hash = ""
    if campaign.status not in (Campaign.Status.RUNNING, Campaign.Status.PAUSED):
        row.status, row.next_attempt_at, row.reason = Status.DROPPED, None, "arret"
    row.save()


def step(organisation_id, campaign_id) -> str:
    """Un message au plus : « envoye », ou MORE, ou LATER."""
    with tenant_context(organisation_id=organisation_id):
        found = _reserve(campaign_id)
    if isinstance(found, str):
        return found
    message, envelope = found
    try:
        carrier = sms if message.channel == Channel.SMS else bulk_mail
        carrier.send(envelope, proof=message.consent_id)
        result = None
    except (bulk_mail.Refusal, bulk_mail.TemporaryRefusal, bulk_mail.Outage) as error:
        result = error
    with tenant_context(organisation_id=organisation_id):
        return "envoye" if _note(message, result) else LATER


def running() -> list:
    rows = Campaign.objects.filter(status=Campaign.Status.RUNNING).order_by("launched_at")
    return list(rows.values_list("pk", flat=True))


def run(organisation_ids) -> int:
    """Un passage : lance ce qui est dû, puis écrit à tour de rôle, au débit réglé."""
    deadline, budget = time.monotonic() + SECONDS, settings.CAMPAIGN_MESSAGES_PER_MINUTE
    waiting, sent = [], 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            for pk in campaigns.due():
                try:
                    campaigns.launch(pk)
                except Exception:  # Une campagne en défaut n'arrête pas celles des autres.
                    log.exception("Campagne %s non lancée.", pk)
            waiting += [(organisation_id, pk) for pk in running()]
    while waiting and sent < budget and time.monotonic() < deadline:
        still = []
        for organisation_id, pk in waiting:
            if sent >= budget or time.monotonic() >= deadline:
                break
            try:
                result = step(organisation_id, pk)
            except Exception:
                log.exception("Campagne %s : envoi interrompu.", pk)
                result = LATER
            sent += result == "envoye"
            if result != LATER:
                still.append((organisation_id, pk))
        waiting = still
    return sent


def organisations() -> list:
    alive = (Organisation.Status.ACTIVE, Organisation.Status.SETUP)
    return list(Organisation.objects.filter(status__in=alive).values_list("pk", flat=True))

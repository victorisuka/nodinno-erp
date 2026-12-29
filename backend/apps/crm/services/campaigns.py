"""Campagnes par e-mail : préparer, faire approuver, lancer, suspendre, lire le bilan (7).

Une campagne part d'un établissement : l'accord de chacun vaut pour sa société. Aucun rôle ne peut
écrire sans accord (RG-CAM-01) ; lancée, elle ne se modifie plus (RG-CAM-04).
"""

import datetime
import secrets
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import (
    approvals,
    audit,
    domain_events,
    events,
    mail,
    notifications,
    parameters,
    sms,
)
from apps.core.services.legal_entities import VersionConflict
from apps.pms.services import history as hotel
from apps.socle.services import languages

from ..models import (
    Campaign,
    Channel,
    ConsentEvent,
    Decision,
    MailTemplate,
    MailTemplateVersion,
    Message,
    MessageEvent,
    Segment,
)
from . import (
    audiences,
    automations,
    letters,
    loyalty,
    segments,
    senders,
    surveys,
    templates,
    texting,
)

VIEW, CREATE, APPROVE = (f"campaign.{action}" for action in ("view", "create", "approve"))
APPROVAL = "campaign"
OVER = "crm.campaign_approval_over"
Status = Campaign.Status
# Sans 0, O, 1, I ni L : le code se dicte au téléphone.
LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
BATCH = 2000
WITHDRAWN_WITHIN = datetime.timedelta(days=7)
# Pourquoi une campagne n'est pas partie, ou s'est arrêtée seule.
NOTES = [
    "refusee",
    "audience_vide",
    "accord_requis",
    "segment_change",
    "expediteur",
    "offre_finie",
    "plaintes",
    "panne",
    "canal_ferme",
    "inutilisable",
]
# Ce que les campagnes savent envoyer ; la messagerie viendra avec son connecteur.
CHANNELS = [Channel.EMAIL, Channel.SMS]


def _changed(row, action, **after) -> None:
    audit.record(f"campaign.{action}", row, after={"code": row.code, **after})
    events.emit("crm.changed")


def _saved(row, *, touched=True) -> None:
    row.version += touched
    row.save()


def _tell_author(row, kind, **params) -> None:
    member = Membership.objects.filter(
        user_id=row.author_id, status=Membership.Status.ACTIVE
    ).first()
    if member:
        notifications.notify(member.pk, kind, name=row.name, **params)


def tell(row, kind, **params) -> None:
    """L'auteur et la direction."""
    _tell_author(row, kind, **params)
    for member in notifications.holders(APPROVE, row.establishment_id):
        if member.user_id != row.author_id:
            notifications.notify(member.pk, kind, name=row.name, **params)


def merged(keep, drop) -> None:
    """La fiche conservée reprend les messages ; une campagne ne lui écrit qu'une fois."""
    kept = Message.objects.filter(
        customer=keep, campaign=OuterRef("campaign"), occasion=OuterRef("occasion")
    )
    twice = Message.objects.filter(Exists(kept), customer=drop)
    ids = list(twice.values_list("pk", flat=True))
    rows = Message.objects.filter(pk__in=ids)
    rows.filter(status=Message.Status.QUEUED).update(
        status=Message.Status.SKIPPED, reason=audiences.TWIN, next_attempt_at=None
    )
    # Déjà partis deux fois : le bilan les garde, sans nom.
    rows.update(customer=None)
    Message.objects.filter(customer=drop).update(customer=keep)


def anonymised(customer) -> None:
    rows = Message.objects.filter(customer=customer)
    rows.filter(status=Message.Status.QUEUED).update(
        status=Message.Status.SKIPPED, reason=audiences.INACTIVE, next_attempt_at=None
    )
    rows.update(customer=None)


def _new_code() -> str:
    while True:
        code = "".join(secrets.choice(LETTERS) for _ in range(6))
        if not Campaign.objects.filter(code=code).exists():
            return code


# Préparer.


def _choices(held, establishment_id, data) -> dict:
    """Segment, liste et modèle que la personne peut lire, pour cet établissement."""
    segment = frozen = version = None
    if data.get("segment_id"):
        segment = segments.readable(held).get(pk=data["segment_id"])
        if segment.status != Segment.Status.ACTIVE:
            raise Refused("Ce segment n'est pas actif.", code="SEGMENT_INACTIF")
        if segment.establishment_id not in (None, establishment_id):
            raise Refused("Ce segment porte sur un autre établissement.", code="SEGMENT_AUTRE_LIEU")
        if data.get("list_id"):
            frozen = segment.lists.get(pk=data["list_id"])
    if data.get("template_version_id"):
        version = MailTemplateVersion.objects.get(pk=data["template_version_id"])
    chosen = {"segment": segment, "list": frozen, "template_version": version}
    if data.get("trigger"):
        chosen |= automations.chosen(data, establishment_id)
        chosen["list"] = None
        if data["trigger"] != Campaign.Trigger.RETURN:
            chosen["segment"] = None
    return chosen


def _offer(data) -> dict:
    offer, conditions = data.get("offer", "").strip(), data.get("offer_conditions", "").strip()
    until = data.get("offer_until")
    if any((offer, conditions, until)) and not all((offer, conditions, until)):
        raise Refused(
            "Un geste promis porte ses conditions et sa date de fin.", code="OFFRE_INCOMPLETE"
        )
    return {"offer": offer, "offer_conditions": conditions, "offer_until": until}


def _name(name) -> str:
    name = " ".join(name.split())
    if not name:
        raise Refused("Donnez un nom à la campagne.", code="NOM_OBLIGATOIRE")
    return name


def _purpose(data) -> str:
    """Un message automatique ne choisit pas l'accord qu'il demande : son déclencheur le dit."""
    return automations.PURPOSES[data["trigger"]] if data.get("trigger") else data["purpose"]


def create(held, establishment_id, data) -> Campaign:
    with transaction.atomic():
        user_id = current().user_id
        row = Campaign.objects.create(
            establishment_id=establishment_id,
            name=_name(data["name"]),
            purpose=_purpose(data),
            channel=data.get("channel", Channel.EMAIL),
            contents=letters.kept(data["contents"]),
            code=_new_code(),
            author_id=user_id,
            editors=[str(user_id)],
            **_choices(held, establishment_id, data),
            **_offer(data),
        )
        _changed(row, "create", name=row.name)
    return row


def _locked(pk, version=None) -> Campaign:
    row = Campaign.objects.select_for_update().get(pk=pk)
    if version is not None and row.version != version:
        raise VersionConflict
    return row


def _draft(pk, version) -> Campaign:
    row = _locked(pk, version)
    if row.status != Status.DRAFT:
        raise Refused(
            "Une campagne lancée ou programmée ne se modifie plus : arrêtez-la, puis copiez-la.",
            code="CAMPAGNE_FIGEE",
        )
    return row


def update(held, pk, version, data) -> Campaign:
    with transaction.atomic():
        row = _draft(pk, version)
        chosen = _choices(held, row.establishment_id, {**data, "trigger": row.trigger})
        values = {
            "name": _name(data["name"]),
            "purpose": _purpose({**data, "trigger": row.trigger}),
            "channel": data.get("channel", Channel.EMAIL),
            "contents": letters.kept(data["contents"]),
            **chosen,
            **_offer(data),
        }
        for field, value in values.items():
            setattr(row, field, value)
        row.editors = sorted({*row.editors, str(current().user_id)})
        row.note = ""
        _saved(row)
        _changed(row, "edit", name=row.name)
    return row


def discard(pk, version) -> None:
    """Un brouillon n'a écrit à personne."""
    with transaction.atomic():
        row = _draft(pk, version)
        _changed(row, "delete", name=row.name)
        row.delete()


def copy(held, pk) -> Campaign:
    """Une erreur se corrige par un arrêt, puis une copie (RG-CAM-04)."""
    row = Campaign.objects.select_related("segment").get(pk=pk)
    usable = (
        row.segment
        and row.segment.status == Segment.Status.ACTIVE
        and segments.readable(held).filter(pk=row.segment_id).exists()
    )
    return create(
        held,
        row.establishment_id,
        {
            "name": row.name,
            "purpose": row.purpose,
            "channel": row.channel,
            "trigger": row.trigger,
            "survey_id": row.survey_id,
            "repeat_days": row.repeat_days,
            "contents": row.contents,
            "segment_id": row.segment_id if usable else None,
            "list_id": row.list_id if usable else None,
            "template_version_id": row.template_version_id,
            "offer": row.offer,
            "offer_conditions": row.offer_conditions,
            "offer_until": row.offer_until,
        },
    )


def offer_of(row) -> letters.Offer | None:
    if not row.offer:
        return None
    return letters.Offer(row.offer, row.offer_conditions, row.offer_until, row.code)


def day_at(establishment, moment=None) -> datetime.date:
    zone = ZoneInfo(establishment.timezone or timezone.get_current_timezone_name())
    return (moment or timezone.now()).astimezone(zone).date()


def example(row, language, *, first_name="", inline=False, contents=None) -> letters.Letter:
    """Le message tel qu'une personne le lirait ; ses liens ne retirent rien."""
    return letters.write(
        contents or row.contents,
        language,
        values={
            "prenom": first_name,
            "etablissement": row.establishment.name,
            "dernier_passage": languages.day(day_at(row.establishment), language),
            "code": row.code,
            **loyalty.sample(language),
        },
        purpose=row.purpose,
        establishment=row.establishment,
        stop_url=f"{settings.FRONTEND_URL}/mes-preferences/exemple",
        offer=offer_of(row),
        extra=surveys.address("exemple", language) if _asks(row) else None,
        inline=inline,
    )


def _asks(row) -> bool:
    """Un message d'après séjour porte toujours le lien du questionnaire, même pas encore choisi."""
    return row.trigger in Campaign.AFTER


def sms_example(row, language, *, first_name="", contents=None) -> str:
    """Le SMS tel qu'il partirait, liens de la vraie longueur compris."""
    page = f"{settings.FRONTEND_URL}/mes-preferences/{texting.FAKE}"
    return letters.short(
        contents or row.contents,
        language,
        values={
            "prenom": first_name,
            "etablissement": row.establishment.name,
            "dernier_passage": languages.day(day_at(row.establishment), language),
            "code": row.code,
            **loyalty.sample(language),
        },
        establishment=row.establishment,
        stop=texting.stop(row.establishment_id, language, page),
        offer=offer_of(row),
        extra=surveys.address(texting.FAKE, language) if _asks(row) else None,
    )


def _try_sms(row, language, user, contents) -> str:
    if not user.phone:
        raise Refused("Votre compte n'a pas de numéro de téléphone.", code="NUMERO_ABSENT")
    name = texting.ready(row.establishment_id)
    text = sms_example(row, language, first_name=user.first_name, contents=contents)
    sms.answer(sms.Text(user.phone, name, text, "essai"))
    _changed(row, "test", language=language)
    return user.phone


def try_out(pk, language, user) -> str:
    """Un essai à soi-même, par le serveur ordinaire : ce n'est pas un message commercial."""
    row = Campaign.objects.select_related("establishment").get(pk=pk)
    contents = letters.checked(row.contents, row.channel)
    if language not in contents:
        raise Refused("Ce message n'existe pas dans cette langue.", code="CONTENU_VIDE")
    if row.channel == Channel.SMS:
        return _try_sms(row, language, user, contents)
    if not user.email:
        raise Refused("Votre compte n'a pas d'adresse e-mail.", code="ADRESSE_ABSENTE")
    letter = example(row, language, first_name=user.first_name, contents=contents)
    mail.message(user.email, f"[Essai] {letter.subject}", letter.text, letter.html)
    _changed(row, "test", language=language)
    return user.email


# Compter et soumettre.


def audience(pk) -> dict:
    row = Campaign.objects.select_related("segment", "establishment").get(pk=pk)
    if row.launched_at:
        return row.audience
    if row.segment is None:
        raise Refused("Choisissez un segment.", code="SEGMENT_OBLIGATOIRE")
    with transaction.atomic():
        if row.segment.status == Segment.Status.ACTIVE:
            _fresh(row)
        return _measured(row, example=True)[0]


def _measured(row, *, example=False) -> tuple[dict, list]:
    """Le décompte, et pour un SMS ce qu'il coûterait. Le prix du jour se fige au lancement."""
    size, people = audiences.count(row)
    if row.channel == Channel.SMS:
        try:
            contents = letters.checked(row.contents, row.channel)
        except Refused:
            return size, people  # Pas encore écrit : rien à compter.
        fallback = languages.code(row.establishment.language)
        size["sms"] = texting.estimate(
            people,
            row.establishment,
            lambda language, first_name: sms_example(
                row,
                language if language in contents else fallback,
                first_name=first_name,
                contents=contents,
            ),
        )
        if not example:  # Il porte un prénom : il se montre, il ne se garde pas.
            del size["sms"]["example"]
    return size, people


def approval_over(establishment_id) -> int:
    return parameters.get(OVER, establishment_id)


def _complete(row, starts_at) -> None:
    _channel_ready(row)
    row.contents = letters.checked(row.contents, row.channel)
    letters.needs_default(row.contents, row.establishment)
    if row.offer_until and row.offer_until < day_at(row.establishment, starts_at):
        raise Refused("L'offre finit avant l'envoi.", code="OFFRE_FINIE")
    if row.trigger:
        automations.complete(row)
    elif row.segment is None:
        raise Refused("Choisissez un segment.", code="SEGMENT_OBLIGATOIRE")
    if row.segment and row.segment.status != Segment.Status.ACTIVE:
        raise Refused("Ce segment n'est pas actif.", code="SEGMENT_INACTIF")


def _channel_ready(row) -> None:
    if row.channel == Channel.SMS:
        texting.ready(row.establishment_id)
    else:
        senders.ready(row.establishment_id)


def _fresh(row) -> None:
    """Le segment se recalcule à la demande avant une campagne (6.3)."""
    if row.list_id is None:
        row.segment = segments.recount(row.segment_id)


def submit(pk, *, version, scheduled_at=None) -> Campaign:
    """Programme l'envoi, ou demande d'abord l'accord d'une autre personne."""
    now = timezone.now()
    if scheduled_at is not None and scheduled_at <= now:
        raise Refused("Choisissez une date à venir.", code="DATE_PASSEE")
    with transaction.atomic():
        row = _draft(pk, version)
        _complete(row, scheduled_at or now)
        _fresh(row)
        size = _measured(row)[0]
        if not size["retenus"]:
            raise Refused(
                "Personne ne recevrait ce message : lisez le décompte.", code="AUDIENCE_VIDE"
            )
        row.scheduled_at, row.audience = scheduled_at or now, size
        row.note, row.approved_rule = "", None
        row.editors = sorted({*row.editors, str(current().user_id)})
        waits = size["retenus"] > approval_over(row.establishment_id)
        row.status = Status.WAITING if waits else Status.SCHEDULED
        _saved(row)
        if waits:
            approvals.submit(
                APPROVAL,
                establishment_id=row.establishment_id,
                object_id=row.pk,
                reference=row.code,
                title=row.name,
                amount=size["retenus"],
                currency="",
                authors=row.editors,
                version=row.version,
            )
        _changed(row, "submit", people=size["retenus"], at=row.scheduled_at.isoformat())
    return row


def decided(approval) -> None:
    row = _locked(approval.object_id)
    if row.status != Status.WAITING:
        return
    if approval.status == approvals.Status.APPROVED:
        row.status = Status.SCHEDULED
        row.approved_rule = Segment.objects.get(pk=row.segment_id).rule_version
    else:
        row.status, row.note = Status.DRAFT, "refusee"
    _saved(row)
    events.emit("crm.changed")


def reopen(pk, *, version) -> Campaign:
    """Encore annulable tant que rien n'est parti ; l'accord donné ne sert plus."""
    with transaction.atomic():
        row = _locked(pk, version)
        if row.status not in (Status.WAITING, Status.SCHEDULED):
            raise Refused("Cette campagne est déjà partie.", code="CAMPAGNE_FIGEE")
        if row.status == Status.WAITING:
            approvals.cancel(APPROVAL, row.pk)
        row.status, row.approved_rule, row.scheduled_at = Status.DRAFT, None, None
        _saved(row)
        _changed(row, "reopen")
    return row


# Lancer.


def _hold(row, why) -> None:
    """Elle ne part pas : l'auteur la retrouve en brouillon, avec la raison."""
    row.status, row.note, row.approved_rule, row.scheduled_at = Status.DRAFT, why, None, None
    _saved(row)
    _changed(row, "hold", reason=why)
    _tell_author(row, "campaign.held")


def launch(pk) -> None:
    """Fige l'audience et met les messages en file."""
    with transaction.atomic():
        row = _locked(pk)
        if row.status != Status.SCHEDULED or row.scheduled_at > timezone.now():
            return
        try:
            _channel_ready(row)
        except Refused:
            return _hold(row, "canal_ferme" if row.channel == Channel.SMS else "expediteur")
        if row.offer_until and row.offer_until < day_at(row.establishment):
            return _hold(row, "offre_finie")
        if row.trigger:
            return _start(row)
        if row.segment.status != Segment.Status.ACTIVE or (
            # Accord donné pour une règle, règle changée depuis : il ne vaut plus.
            row.approved_rule is not None and row.approved_rule != row.segment.rule_version
        ):
            return _hold(row, "segment_change")
        _fresh(row)
        size, people = _measured(row)
        if not people:
            return _hold(row, "audience_vide")
        if row.approved_rule is None and len(people) > approval_over(row.establishment_id):
            return _hold(row, "accord_requis")
        now = timezone.now()
        Message.objects.bulk_create(
            [
                Message(
                    organisation_id=row.organisation_id,
                    campaign=row,
                    customer_id=customer_id,
                    channel=row.channel,
                    next_attempt_at=now,
                )
                for customer_id in people
            ],
            batch_size=BATCH,
        )
        row.status, row.launched_at, row.audience = Status.RUNNING, now, size
        _saved(row)
        _changed(row, "launch", people=len(people))


def activate(pk, *, version, starts_at=None) -> Campaign:
    """Un message automatique : pas d'audience à approuver, une date de début (7.5)."""
    now = timezone.now()
    if starts_at is not None and starts_at <= now:
        raise Refused("Choisissez une date à venir.", code="DATE_PASSEE")
    with transaction.atomic():
        row = _draft(pk, version)
        _complete(row, starts_at or now)
        row.status, row.scheduled_at, row.note = Status.SCHEDULED, starts_at or now, ""
        _saved(row)
        _changed(row, "activate", trigger=row.trigger, at=row.scheduled_at.isoformat())
        if starts_at is None:
            _start(row)
    return row


def _start(row) -> None:
    """La nouvelle version écrit ; l'ancienne se tait. Ses destinataires en file seront repris."""
    try:
        automations.complete(row)
    except Refused:
        return _hold(row, "inutilisable")
    for old in automations.previous(row).select_for_update():
        end(old, Status.STOPPED, "remplacee")
    unit = texting.price(row.establishment_id) if row.channel == Channel.SMS else None
    row.status, row.launched_at = Status.RUNNING, timezone.now()
    row.audience = {"sms": {"price": str(unit) if unit else None}} if row.channel == "sms" else {}
    _saved(row)
    _changed(row, "launch", trigger=row.trigger)


def due() -> list:
    rows = Campaign.objects.filter(status=Status.SCHEDULED, scheduled_at__lte=timezone.now())
    return list(rows.order_by("scheduled_at").values_list("pk", flat=True))


# Suspendre, reprendre, arrêter.


def pause(pk, *, version=None, why="") -> Campaign:
    with transaction.atomic():
        row = _locked(pk, version)
        if row.status != Status.RUNNING:
            raise Refused("Cette campagne n'est pas en cours d'envoi.", code="CAMPAGNE_FIGEE")
        row.status, row.note = Status.PAUSED, why
        _saved(row)
        _changed(row, "pause", reason=why)
        if why:
            tell(row, "campaign.paused")
    return row


def resume(pk, *, version) -> Campaign:
    with transaction.atomic():
        row = _locked(pk, version)
        if row.status != Status.PAUSED:
            raise Refused("Cette campagne n'est pas suspendue.", code="CAMPAGNE_FIGEE")
        _channel_ready(row)
        row.status, row.note, row.outage_since, row.retry_at = Status.RUNNING, "", None, None
        _saved(row)
        _changed(row, "resume")
    return row


def stop(pk, *, version) -> Campaign:
    with transaction.atomic():
        row = _locked(pk, version)
        if row.status not in (Status.RUNNING, Status.PAUSED):
            raise Refused("Cette campagne n'est pas en cours d'envoi.", code="CAMPAGNE_FIGEE")
        end(row, Status.STOPPED, "arret")
    return row


def end(row, status, why="") -> None:
    """Le bilan est prêt ; ce qui reste en file ne partira pas. La campagne est verrouillée."""
    left = row.messages.filter(status=Message.Status.QUEUED)
    dropped = left.update(status=Message.Status.DROPPED, reason=why, next_attempt_at=None)
    row.status, row.finished_at, row.retry_at = status, timezone.now(), None
    if why == "panne":
        row.note = why
    _saved(row)
    _changed(row, "stop" if status == Status.STOPPED else "finish", dropped=dropped)
    domain_events.publish(
        "crm.campaign_completed", {"campaign_id": str(row.pk), "status": status}, producer="crm"
    )
    if status == Status.DONE:
        _tell_author(row, "campaign.dropped" if dropped else "campaign.finished", count=dropped)


def sender_lost(establishment_id) -> None:
    rows = Campaign.objects.filter(
        establishment=establishment_id, status=Status.RUNNING, channel=Channel.EMAIL
    )
    for pk in list(rows.values_list("pk", flat=True)):
        pause(pk, why="expediteur")


# Lire.


def listing(establishment_id, *, status=""):
    rows = Campaign.objects.filter(establishment=establishment_id, trigger="")
    if status:
        rows = rows.filter(status=status)
    return _counted(rows).order_by("-scheduled_at", "-created_at")


def _counted(rows):
    reached = Q(messages__status__in=[Message.Status.SENT, Message.Status.DELIVERED])
    return rows.select_related("establishment", "segment", "author").annotate(
        reached=Count("messages", filter=reached),
        waiting=Count("messages", filter=Q(messages__status=Message.Status.QUEUED)),
    )


def automatic(establishment_id) -> list:
    """Tous les messages automatiques d'un établissement, celui qui écrit en tête de chacun."""
    rows = Campaign.objects.filter(establishment=establishment_id).exclude(trigger="")
    return list(_counted(rows).select_related("list", "survey").order_by("trigger", "-created_at"))


def one(establishment_id, pk) -> Campaign:
    rows = _counted(Campaign.objects.filter(establishment=establishment_id))
    return rows.select_related(
        "establishment", "segment", "list", "author", "template_version__template", "survey"
    ).get(pk=pk)


def report(row) -> dict:
    """Bilan (7.6). « Remis » : accepté par la messagerie et pas rejeté depuis. Une règle interne
    ne dit jamais laquelle, ni pour qui."""
    rows = row.messages.all()
    states = dict(rows.values_list("status").order_by().annotate(n=Count("pk")))
    S = Message.Status
    delivered = states.get(S.SENT, 0) + states.get(S.DELIVERED, 0)
    skipped = rows.filter(status=S.SKIPPED).values_list("reason").order_by()
    marks = MessageEvent.objects.filter(message__campaign=row)
    seen = {
        kind: marks.filter(kind=kind).values("message").distinct().count()
        for kind in (MessageEvent.Kind.CLICK, MessageEvent.Kind.COMPLAINT)
    }
    left = ConsentEvent.objects.filter(
        contact_hash=OuterRef("contact_hash"),
        channel=OuterRef("channel"),
        purpose=row.purpose,
        legal_entity=row.establishment.legal_entity_id,
        decision=Decision.WITHDRAWN,
        occurred_at__gte=OuterRef("sent_at"),
        occurred_at__lte=OuterRef("sent_at") + WITHDRAWN_WITHIN,
    )
    return {
        "audience": row.audience,
        "sent": delivered + states.get(S.BOUNCED, 0),
        "delivered": delivered,
        "bounced": states.get(S.BOUNCED, 0),
        "queued": states.get(S.QUEUED, 0) + states.get(S.SENDING, 0),
        "dropped": states.get(S.DROPPED, 0),
        "skipped": [
            {"reason": reason, "count": n} for reason, n in skipped.annotate(n=Count("pk"))
        ],
        "clicks": seen[MessageEvent.Kind.CLICK],
        "complaints": seen[MessageEvent.Kind.COMPLAINT],
        "withdrawals": rows.filter(Exists(left), status__in=Message.LEFT).count(),
        "bookings": hotel.quoted(row.code),
        "sms": _spent(row),
    }


def _spent(row) -> dict | None:
    """SMS partis et leur coût, au prix saisi au lancement."""
    if row.channel != Channel.SMS:
        return None
    parts = row.messages.filter(status__in=Message.LEFT).aggregate(n=Sum("parts", default=0))["n"]
    unit = row.audience.get("sms", {}).get("price")
    return {"parts": parts, **texting.cost(parts, Decimal(unit) if unit else None)}


def by_code(code) -> Campaign | None:
    """Pour la réception : l'offre citée, ses conditions et sa date (RG-CAM-08)."""
    return (
        Campaign.objects.filter(code__iexact=code.strip(), launched_at__isnull=False)
        .select_related("establishment")
        .first()
    )


def pending(establishment_id) -> list[str]:
    count = Campaign.objects.filter(
        establishment=establishment_id, status__in=Campaign.LIVE
    ).count()
    return [f"{count} campagne(s) ou message(s) automatique(s) en cours."] if count else []


def coming(establishment_id) -> list:
    """Pour le tableau de bord : ce qui part, et ce qui attend."""
    rows = Campaign.objects.filter(
        establishment=establishment_id, status__in=Campaign.LIVE, trigger=""
    )
    return list(_counted(rows).order_by("scheduled_at")[:5])


def offered(held, establishment) -> dict:
    """De quoi composer une campagne ici."""
    rows = segments.readable(held).filter(
        Q(establishment=None) | Q(establishment=establishment), status=Segment.Status.ACTIVE
    )
    sender = senders.of(establishment.pk)
    return {
        "segments": [
            {
                "id": row.pk,
                "name": row.name,
                "size": row.size,
                "lists": list(row.lists.order_by("-created_at").values("id", "name", "size")),
            }
            for row in rows.order_by("name")
        ],
        "templates": [
            {
                "version_id": last.pk,
                "name": row.name,
                "purpose": row.purpose,
                "channel": row.channel,
                "contents": last.contents,
            }
            for row in published()
            for last in [templates.latest(row)]
        ],
        "replaceable": letters.FIELDS,
        "language": languages.code(establishment.language),
        "sender": sender.address if sender and sender.verified_at else "",
        "approval_over": approval_over(establishment.pk),
        "sms_sender": _open_sms(establishment.pk),
        "surveys": surveys.usable(establishment.pk),
    }


def _open_sms(establishment_id) -> str:
    try:
        return texting.ready(establishment_id)
    except Refused:
        return ""


def preview(
    place, user, *, purpose, language, content, code="", channel="email", trigger="", **offer
) -> dict:
    """Ce qui est en cours d'écriture, à l'écran ; une campagne pas encore gardée suffit."""
    row = Campaign(
        organisation_id=place.organisation_id,
        establishment=place,
        purpose=purpose,
        channel=channel,
        trigger=trigger,
        code=code or "XXXXXX",
        **offer,
    )
    contents = letters.kept({language: content})
    if not all((row.offer, row.offer_conditions, row.offer_until)):
        row.offer = ""
    if channel == Channel.SMS:
        # Un seul texte ; ce qui n'en est pas un ne partirait pas.
        words = " ".join(b["text"] for b in contents[language]["blocks"] if b["kind"] == "texte")
        contents[language]["blocks"] = [{"kind": "texte", "text": words}]
        text = sms_example(row, language, first_name=user.first_name, contents=contents)
        found = sms.size(text)
        return {
            "subject": "",
            "html": "",
            "sms": {
                "text": text,
                "characters": found.characters,
                "parts": found.parts,
                "limit": found.limit,
                "culprits": found.culprits,
            },
        }
    letter = example(row, language, first_name=user.first_name, inline=True, contents=contents)
    return {"subject": letter.subject, "html": letter.html, "sms": None}


def published() -> list[MailTemplate]:
    """Modèles dont on peut partir."""
    rows = MailTemplate.objects.filter(status=MailTemplate.Status.ACTIVE)
    return list(rows.filter(versions__isnull=False).distinct().order_by("name"))

"""Messages automatiques : un fait ajoute un destinataire (7.5).

C'est une campagne sans fin. Ses mots se figent à l'activation ; les changer, c'est activer une
nouvelle version, qui remplace la précédente. Les contrôles avant chaque envoi sont les mêmes.
"""

import datetime

from django.db.models import Q
from django.utils import timezone

from apps.core.errors_identity import Refused

from ..models import (
    Campaign,
    CustomerFact,
    CustomerProfile,
    Message,
    Purpose,
    SegmentMember,
    Survey,
)
from . import birthdays, consents

Trigger = Campaign.Trigger
PURPOSES = {
    **dict.fromkeys(Campaign.AFTER, Purpose.SURVEY),
    Trigger.BIRTHDAY: Purpose.BIRTHDAY,
    Trigger.RETURN: Purpose.OFFERS,
}
# Déclencheur → (fait, champ de la date).
FACTS = {
    Trigger.STAY: (CustomerFact.Kind.STAY, "ends_on"),
    Trigger.MEAL: (CustomerFact.Kind.VISIT, "occurred_on"),
    Trigger.EVENT: (CustomerFact.Kind.EVENT, "ends_on"),
}
DAY = datetime.timedelta(days=1)
AHEAD = 7 * DAY  # Un anniversaire se souhaite sept jours avant.
QUARTER = datetime.timedelta(days=90)  # RG-AVI-02.
# Un message lié à une date ne part plus une semaine après.
STALE = 7 * DAY
AGAIN = datetime.timedelta(hours=1)
MIN_REPEAT, MAX_REPEAT = 30, 730


def chosen(data, establishment_id) -> dict:
    """Ce que demande le déclencheur : un questionnaire, ou une limite."""
    trigger = data["trigger"]
    survey, repeat = None, None
    if trigger in Campaign.AFTER and data.get("survey_id"):
        survey = Survey.objects.get(pk=data["survey_id"], establishment=establishment_id)
        if survey.variant != trigger:
            raise Refused(
                "Ce questionnaire est prévu pour autre chose.", code="QUESTIONNAIRE_AUTRE"
            )
    if trigger == Trigger.RETURN:
        repeat = data.get("repeat_days")
    return {"trigger": trigger, "survey": survey, "repeat_days": repeat}


def complete(row) -> None:
    if row.trigger in Campaign.AFTER:
        if row.survey is None:
            raise Refused("Choisissez un questionnaire.", code="QUESTIONNAIRE_OBLIGATOIRE")
        if row.survey.status != Survey.Status.ACTIVE:
            raise Refused("Ce questionnaire n'est pas actif.", code="QUESTIONNAIRE_INACTIF")
    if row.trigger == Trigger.RETURN:
        if row.segment is None:
            raise Refused("Choisissez un segment.", code="SEGMENT_OBLIGATOIRE")
        if not row.repeat_days or not MIN_REPEAT <= row.repeat_days <= MAX_REPEAT:
            raise Refused(
                f"Dites combien de jours séparent deux messages, de {MIN_REPEAT} à {MAX_REPEAT}.",
                code="LIMITE_OBLIGATOIRE",
            )


def previous(row):
    """La version qui écrit aujourd'hui, à remplacer."""
    return Campaign.objects.filter(
        establishment=row.establishment_id,
        trigger=row.trigger,
        status__in=[Campaign.Status.RUNNING, Campaign.Status.PAUSED],
    ).exclude(pk=row.pk)


def number(row) -> int:
    """Rang de cette version ; un brouillon porte le numéro qu'il aurait."""
    rows = Campaign.objects.filter(
        establishment=row.establishment_id, trigger=row.trigger, launched_at__isnull=False
    )
    if row.launched_at:
        return rows.filter(launched_at__lte=row.launched_at).count()
    return rows.count() + 1


# Qui écrire.


def asked_lately(customer_ids, *, but=None) -> set:
    """Un questionnaire par trimestre au plus, dans tout le groupe (RG-AVI-02)."""
    rows = Message.objects.filter(customer__in=customer_ids, campaign__survey__isnull=False)
    waiting = Q(status__in=[Message.Status.QUEUED, Message.Status.SENDING])
    sent = Q(status__in=Message.LEFT, sent_at__gt=timezone.now() - QUARTER)
    return set(rows.filter(waiting | sent).exclude(pk=but).values_list("customer_id", flat=True))


def _after(row, today, since) -> list:
    kind, field = FACTS[row.trigger]
    rows = CustomerFact.objects.filter(
        establishment=row.establishment_id,
        kind=kind,
        done=True,
        profile__isnull=False,
        **{f"{field}__range": (max(since, today - STALE), today - DAY)},
    ).order_by(f"-{field}", "pk")
    found = [
        (customer_id, f"{module}:{ref}")
        for customer_id, module, ref in rows.values_list(
            "profile__customer", "source_module", "source_ref"
        )
    ]
    lately = asked_lately({customer_id for customer_id, _ in found})
    return [pair for pair in found if pair[0] not in lately]


def _birthdays(row, today, since) -> list:
    """Les clients de cet établissement ; un seul vœu par an dans le groupe."""
    days = [today + n * DAY for n in range(AHEAD.days + 1)]
    wanted = Q()
    for day in {(d.day, d.month) for d in days} | (
        # Né un 29 février, fêté le 28 les autres années.
        {(29, 2)} if any((d.day, d.month) == (28, 2) for d in days) else set()
    ):
        wanted |= Q(birthday_day=day[0], birthday_month=day[1])
    rows = CustomerProfile.objects.filter(wanted, metrics__establishment=row.establishment_id)
    return [
        (profile.customer_id, f"anniversaire:{day.year}")
        for profile in rows.distinct()
        for day in [birthdays.between(profile, today, today + AHEAD)]
        if day
    ]


def _returns(row, today, since) -> list:
    rows = SegmentMember.objects.filter(
        segment=row.segment_id, left_at=None, entered_at__gte=row.launched_at
    )
    found = [(customer, f"retour:{pk}") for customer, pk in rows.values_list("customer", "pk")]
    recent = Message.objects.filter(
        campaign__trigger=Trigger.RETURN,
        customer__in=[customer for customer, _ in found],
        created_at__gt=timezone.now() - row.repeat_days * DAY,
    ).exclude(status__in=[Message.Status.SKIPPED, Message.Status.DROPPED])
    lately = set(recent.values_list("customer_id", flat=True))
    return [pair for pair in found if pair[0] not in lately]


FINDERS = {
    **dict.fromkeys(Campaign.AFTER, _after),
    Trigger.BIRTHDAY: _birthdays,
    Trigger.RETURN: _returns,
}


def due_for(row, today, since) -> list:
    """[(client, fait)] : avec un accord, jamais déjà écrit pour ce fait, une fois chacun."""
    found = FINDERS[row.trigger](row, today, since)
    ids = list({customer_id for customer_id, _ in found})
    agreed = consents.reachable_at(
        ids, purpose=row.purpose, legal_entity_id=row.establishment.legal_entity_id
    )
    done = set(
        Message.objects.filter(customer__in=ids, occasion__in={occasion for _, occasion in found})
        .exclude(status=Message.Status.DROPPED, reason="remplacee")
        .values_list("customer_id", "occasion")
    )
    kept = {}
    for customer_id, occasion in found:
        if agreed.get(customer_id, {}).get(row.channel) and (customer_id, occasion) not in done:
            kept.setdefault(customer_id, occasion)
    return list(kept.items())


def fill(row, today, since, now) -> int:
    """Met en file les nouveaux destinataires, une fois par heure. La campagne est verrouillée."""
    if row.filled_at and row.filled_at > now - AGAIN:
        return 0
    found = due_for(row, today, since)
    Message.objects.bulk_create(
        [
            Message(
                organisation_id=row.organisation_id,
                campaign=row,
                customer_id=customer_id,
                channel=row.channel,
                occasion=occasion,
                next_attempt_at=now,
            )
            for customer_id, occasion in found
        ],
        ignore_conflicts=True,
    )
    row.filled_at = now
    row.save(update_fields=["filled_at", "updated_at"])
    return len(found)

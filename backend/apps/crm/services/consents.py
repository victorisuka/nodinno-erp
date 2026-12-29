"""Accords de contact : recueil, retrait, opposition, et la question « peut-on écrire ? » (5).

`can_contact` est le seul chemin vers un envoi commercial (13.1). Aucun rôle ne passe outre.
"""

import datetime
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, LegalEntity
from apps.core.services import audit, domain_events, files, notifications, parameters, uploads
from apps.socle.models import Customer, CustomerContact
from apps.socle.services import customers, languages

from ..models import (
    Channel,
    ConsentEvent,
    ConsentPaper,
    ConsentPass,
    CustomerMetric,
    Decision,
    Method,
    PreferenceLink,
    Purpose,
    Suppression,
)
from . import contacts, texts

RENEWAL = "crm.consent_renewal_months"
# États affichés, en plus des décisions du journal.
NONE, OPPOSED, STALE = "aucun", "oppose", "a_renouveler"
STATES = [NONE, *Decision.values, OPPOSED, STALE]
# Le client a la main : lui seul peut lever son opposition (décision 0104).
BY_CLIENT = (Method.TABLET, Method.LINK)
# Clients différents dont un employé enregistre l'accord en une heure (RG-ACC-03).
PER_HOUR = 20


@dataclass(frozen=True)
class Key:
    contact_hash: str
    channel: str
    purpose: str
    legal_entity_id: object


def key_of(row) -> Key:
    return Key(row.contact_hash, row.channel, row.purpose, row.legal_entity_id)


def latest(customer_ids, **filters) -> dict:
    """{clé: dernière ligne du journal} de ces fiches."""
    rows = ConsentEvent.objects.filter(customer_id__in=customer_ids, **filters)
    return {key_of(row): row for row in rows.order_by("occurred_at", "created_at", "id")}


def opposed(hashes, **filters) -> set:
    rows = Suppression.objects.filter(contact_hash__in=hashes, lifted_at=None, **filters)
    return {key_of(row) for row in rows}


def months_ago(months, now=None) -> datetime.datetime:
    now = now or timezone.now()
    years, month = divmod(now.year * 12 + now.month - 1 - months, 12)
    # Tous les mois ont un 28 : quelques jours de plus pour le client, jamais une date absente.
    return now.replace(year=years, month=month + 1, day=min(now.day, 28))


def _stale_before() -> datetime.datetime:
    return months_ago(parameters.get(RENEWAL))


def last_visits(customer_ids) -> dict:
    """{fiche: dernier passage dans le groupe}. Venir, c'est rester en contact (RG-ACC-07)."""
    rows = CustomerMetric.objects.filter(
        profile__customer__in=customer_ids, last_visit_on__isnull=False
    )
    found = rows.values_list("profile__customer").annotate(last=Max("last_visit_on"))
    return dict(found.order_by())


def _state(key, event, blocked, limit, visited=None) -> str:
    if key in blocked:
        return OPPOSED
    if event is None:
        return NONE
    if event.decision == Decision.GRANTED and event.occurred_at < limit:
        if visited is None or visited < limit.date():
            return STALE  # RG-ACC-07.
    return event.decision


def reachable_at(customer_ids, *, purpose, legal_entity_id) -> dict:
    """{client: {canal: contacts avec un accord en vigueur}}, pour une liste entière. Ce n'est pas
    un droit d'envoi : `can_contact` décide juste avant chaque message (K6)."""
    owner = {pk: pk for pk in customer_ids}
    parents = list(owner)
    while parents:  # Une fiche fusionnée garde ses lignes du journal.
        children = Customer.objects.filter(merged_into_id__in=parents)
        rows = dict(children.values_list("pk", "merged_into_id"))
        owner |= {pk: owner[parent] for pk, parent in rows.items()}
        parents = list(rows)
    events = ConsentEvent.objects.filter(
        customer_id__in=list(owner), purpose=purpose, legal_entity_id=legal_entity_id
    ).order_by("occurred_at", "created_at", "id")
    known = {(owner[row.customer_id], row.contact_hash, row.channel): row for row in events}
    hashes = {contact_hash for _, contact_hash, _ in known}
    blocked = opposed(hashes, purpose=purpose, legal_entity_id=legal_entity_id)
    limit, found = _stale_before(), {}
    visited = last_visits(list({pk for pk, _, _ in known}))
    rows = CustomerContact.objects.filter(customer_id__in={pk for pk, _, _ in known})
    for contact in rows.order_by("-is_primary", "created_at", "id"):
        contact_hash = contacts.digest(contact.value)
        for channel in contacts.CHANNELS[contact.channel]:
            event = known.get((contact.customer_id, contact_hash, channel))
            seen = visited.get(contact.customer_id)
            if event and _state(key_of(event), event, blocked, limit, seen) == Decision.GRANTED:
                found.setdefault(contact.customer_id, {}).setdefault(channel, []).append(
                    contact.value
                )
    return found


def can_contact(customer_id, value, *, channel, purpose, legal_entity_id) -> ConsentEvent:
    """L'accord en vigueur, preuve de l'envoi ; sinon, refus. À appeler juste avant d'écrire."""
    customer = customers.resolve(customer_id)
    key = Key(contacts.digest(value), channel, purpose, legal_entity_id)
    if customer.status != Customer.Status.ACTIVE:
        raise Refused("Cette fiche client n'est plus active.", code="ACCORD_ABSENT")
    event = latest(contacts.family(customer), contact_hash=key.contact_hash).get(key)
    visited = last_visits([customer.pk]).get(customer.pk)
    state = _state(key, event, opposed([key.contact_hash]), _stale_before(), visited)
    if state == Decision.GRANTED:
        return event
    if state in (OPPOSED, Decision.WITHDRAWN):
        raise Refused("Ce client a retiré son accord.", code="ACCORD_RETIRE")
    raise Refused("Ce client n'a pas donné son accord.", code="ACCORD_ABSENT")


# Lecture.


def overview(customer, establishment) -> list[dict]:
    """Par contact, l'état de chaque canal et de chaque usage pour la société de l'hôtel."""
    rows, entity = contacts.of(customer), establishment.legal_entity_id
    hashes = {row.pk: contacts.digest(row.value) for row in rows}
    events = latest(contacts.family(customer), legal_entity_id=entity)
    blocked, limit = opposed(hashes.values()), _stale_before()
    visited = last_visits([customer.pk]).get(customer.pk)
    shown = []
    for row in rows:
        lines = []
        for channel in contacts.CHANNELS[row.channel]:
            for purpose in Purpose.values:
                key = Key(hashes[row.pk], channel, purpose, entity)
                event = events.get(key)
                lines.append(
                    {
                        "channel": channel,
                        "purpose": purpose,
                        "state": _state(key, event, blocked, limit, visited),
                        "since": event.occurred_at if event else None,
                        "method": event.method if event else "",
                    }
                )
        shown.append({"contact_id": row.pk, "value": row.value, "lines": lines})
    return shown


def questions(customer, establishment, language, *, hide=()) -> list[dict]:
    """Ce qu'on peut demander : par usage, le texte exact et les contacts. Rien n'est coché."""
    presented = texts.for_client(establishment.legal_entity_id, language, establishment.language)
    known = overview(customer, establishment)
    found = []
    for purpose in Purpose.values:
        text = presented.get(purpose)
        choices = [
            {
                "contact_id": contact["contact_id"],
                "value": contact["value"],
                "channel": line["channel"],
                "state": line["state"],
            }
            for contact in known
            for line in contact["lines"]
            if line["purpose"] == purpose and line["state"] not in hide
        ]
        if text and choices:
            found.append(
                {
                    "purpose": purpose,
                    "text_id": text.pk,
                    "language": text.language,
                    "body": text.body,
                    "choices": choices,
                }
            )
    return found


def to_ask(customer, establishment, *, source_module="", source_ref="") -> bool:
    """Aucune réponse connue pour cette société, et la question n'a pas été passée ce jour-là."""
    ids = contacts.family(customer)
    if ConsentEvent.objects.filter(
        customer_id__in=ids, legal_entity_id=establishment.legal_entity_id
    ).exists():
        return False
    if (
        source_ref
        and ConsentPass.objects.filter(
            customer_id__in=ids, source_module=source_module, source_ref=source_ref
        ).exists()
    ):
        return False
    return bool(questions(customer, establishment, languages.of(customer, establishment)))


# Écriture.


def _tell(customer, changes) -> None:
    """Le message ne porte que des identifiants, jamais le contact (13.3)."""
    if changes:
        domain_events.publish(
            "crm.consent_changed",
            {
                "customer_id": str(customer.pk),
                "changes": [
                    {
                        "channel": row.channel,
                        "purpose": row.purpose,
                        "legal_entity_id": str(row.legal_entity_id),
                        "decision": row.decision,
                    }
                    for row in changes
                ],
            },
            producer="crm",
        )
        audit.record(
            "contact_consent.record",
            customer,
            after={
                "method": changes[0].method,
                "decisions": sorted({f"{r.channel}/{r.purpose}/{r.decision}" for r in changes}),
            },
        )
        texts.changed()


def _oppose(key, reason) -> None:
    # Déjà opposé : la première opposition suffit, même si deux demandes arrivent ensemble.
    Suppression.objects.bulk_create(
        [
            Suppression(
                organisation_id=current().organisation_id,
                contact_hash=key.contact_hash,
                channel=key.channel,
                purpose=key.purpose,
                legal_entity_id=key.legal_entity_id,
                reason=reason,
            )
        ],
        ignore_conflicts=True,
    )


def _collected(user_id) -> int:
    since = timezone.now() - datetime.timedelta(hours=1)
    rows = ConsentEvent.objects.filter(
        collected_by_id=user_id,
        decision=Decision.GRANTED,
        method__in=(Method.TABLET, Method.PAPER, Method.PHONE),
        created_at__gte=since,
    )
    return rows.values("customer_id").distinct().count()


def record(
    customer_id,
    *,
    establishment_id,
    answers,
    method,
    user_id=None,
    paper_id=None,
    received_on="",
) -> list[ConsentEvent]:
    """Ajoute une ligne par réponse et par société citée dans le texte présenté.

    `answers` : [{contact_id, text_id, channel, decision}], la décision étant accord ou refus.
    `received_on` : empreinte du contact qui a reçu le lien, pour lever une opposition.
    """
    with transaction.atomic():
        establishment = Establishment.objects.get(pk=establishment_id)
        customer = contacts.reachable(customer_id)
        # Deux gestes simultanés sur la même fiche s'écrivent l'un après l'autre.
        Customer.objects.select_for_update().get(pk=customer.pk)
        paper = _paper(customer, method, paper_id)
        known = {row.pk: row for row in contacts.of(customer)}
        presented = {row.pk: row for row in texts.presented(establishment.legal_entity_id).values()}
        now, before = timezone.now(), latest(contacts.family(customer))
        many = _collected(user_id) if user_id else 0
        made, seen = [], set()
        for answer in answers:
            contact, text = known.get(answer["contact_id"]), presented.get(answer["text_id"])
            channel, granted = answer["channel"], answer["decision"] == Decision.GRANTED
            if contact is None or channel not in contacts.CHANNELS[contact.channel]:
                raise Refused("Ce contact n'est plus celui du client.", code="CONTACT_INCONNU")
            if text is None:
                raise Refused(
                    "Le texte présenté a changé : posez la question à nouveau.",
                    code="TEXTE_ACCORD_MANQUANT",
                )
            if (contact.pk, channel, text.purpose) in seen:
                raise Refused("Une réponse est donnée deux fois.", code="REPONSE_DOUBLE")
            seen.add((contact.pk, channel, text.purpose))
            hashed = contacts.digest(contact.value)
            for sender in text.senders.all():
                key = Key(hashed, channel, text.purpose, sender.legal_entity_id)
                old = before.get(key)
                # Dire non après avoir dit oui, c'est se retirer.
                leaving = not granted and old is not None and old.decision == Decision.GRANTED
                event = ConsentEvent.objects.create(
                    customer=customer,
                    contact_hash=hashed,
                    channel=channel,
                    purpose=text.purpose,
                    legal_entity_id=sender.legal_entity_id,
                    decision=Decision.WITHDRAWN if leaving else answer["decision"],
                    text=text,
                    method=method,
                    establishment=establishment,
                    collected_by_id=user_id,
                    paper=paper,
                    occurred_at=now,
                )
                made.append(event)
                if leaving:
                    _oppose(key, method)
                elif granted:
                    _lift(key, event, received_on)
        if not made:
            raise Refused("Aucune réponse à enregistrer.", code="REPONSE_OBLIGATOIRE")
        granted = any(row.decision == Decision.GRANTED for row in made)
        if method == Method.PHONE and granted:
            from . import links

            links.confirm(customer, establishment)
        _tell(customer, made)
        if user_id and granted and many <= PER_HOUR < _collected(user_id):
            _warn(user_id, establishment_id)
    return made


def _lift(key, event, received_on) -> None:
    row = (
        Suppression.objects.select_for_update()
        .filter(
            contact_hash=key.contact_hash,
            channel=key.channel,
            purpose=key.purpose,
            legal_entity_id=key.legal_entity_id,
            lifted_at=None,
        )
        .first()
    )
    if row is None:
        return
    proven = event.method == Method.TABLET or (
        event.method == Method.LINK and received_on == key.contact_hash
    )
    if not proven:
        raise Refused(
            "Ce contact s'est opposé : seul le client peut redonner son accord, sur la tablette "
            "de la réception ou par le lien reçu à cette adresse.",
            code="CONTACT_OPPOSE",
        )
    row.lifted_at, row.lifted_by = timezone.now(), event
    row.save(update_fields=["lifted_at", "lifted_by", "updated_at"])


def _paper(customer, method, paper_id) -> ConsentPaper | None:
    if method != Method.PAPER:
        return None
    if paper_id is None:
        raise Refused("Joignez la fiche signée.", code="FICHE_SIGNEE_OBLIGATOIRE")
    return ConsentPaper.objects.get(pk=paper_id, customer=customer)


def _warn(user_id, establishment_id) -> None:
    from apps.core.models import User

    user = User.objects.get(pk=user_id)
    notifications.notify_holders(
        "crm_config.manage",
        establishment_id,
        "consent.many",
        name=f"{user.first_name} {user.last_name}".strip(),
        count=PER_HOUR,
    )


def add_paper(customer_id, content, *, user_id) -> ConsentPaper:
    with transaction.atomic():
        customer = contacts.reachable(customer_id)
        body, content_type, extension = uploads.checked(content)
        stored = files.store(body, name=f"accord.{extension}", content_type=content_type)
        return ConsentPaper.objects.create(customer=customer, file=stored, added_by_id=user_id)


def withdraw(
    customer_id, *, establishment_id, method, targets=None, user_id=None
) -> list[ConsentEvent]:
    """Retrait immédiat, sans motif (5.5). `targets` : [(contact_id, canal, usage)], ou tout.

    Il vaut pour chaque société qui détient un accord, et pour celle de l'hôtel. Il reste possible
    quand le module est inactif ou la fiche archivée.
    """
    with transaction.atomic():
        establishment = Establishment.objects.get(pk=establishment_id)
        customer = customers.resolve(customer_id)
        Customer.objects.select_for_update().get(pk=customer.pk)
        known = {row.pk: row for row in contacts.of(customer)}
        everything = [
            (row.pk, channel, purpose)
            for row in known.values()
            for channel in contacts.CHANNELS[row.channel]
            for purpose in Purpose.values
        ]
        wanted = everything if targets is None else list(dict.fromkeys(targets))
        if not wanted or set(wanted) - set(everything):
            raise Refused("Ce contact n'est plus celui du client.", code="CONTACT_INCONNU")
        before, now, made = latest(contacts.family(customer)), timezone.now(), []
        for contact_id, channel, purpose in wanted:
            hashed = contacts.digest(known[contact_id].value)
            entities = {establishment.legal_entity_id} | {
                key.legal_entity_id
                for key, row in before.items()
                if (key.contact_hash, key.channel, key.purpose) == (hashed, channel, purpose)
                and row.decision == Decision.GRANTED
            }
            for entity in sorted(entities, key=str):
                key = Key(hashed, channel, purpose, entity)
                old = before.get(key)
                _oppose(key, method)
                if old is not None and old.decision == Decision.WITHDRAWN:
                    continue  # Déjà retiré : le journal ne se répète pas.
                made.append(
                    ConsentEvent.objects.create(
                        customer=customer,
                        contact_hash=hashed,
                        channel=channel,
                        purpose=purpose,
                        legal_entity_id=entity,
                        decision=Decision.WITHDRAWN,
                        method=method,
                        establishment=establishment,
                        collected_by_id=user_id,
                        occurred_at=now,
                    )
                )
        _tell(customer, made)
        if method == Method.DESK and any(row.channel == Channel.EMAIL for row in made):
            from . import links

            links.acknowledge(customer, establishment)
    return made


def close_contact(row, *, channel, purposes, method) -> None:
    """Désinscription en un clic, ou STOP : ce contact, par ce canal, pour ces usages. Elle vaut
    même si le contact a quitté la fiche depuis. `row` : un lien personnel ou un message."""
    customer = customers.resolve(row.customer_id) if row.customer_id else None
    known = {contacts.digest(c.value): c.pk for c in contacts.of(customer)} if customer else {}
    if row.contact_hash in known:
        withdraw(
            customer.pk,
            establishment_id=row.establishment_id,
            method=method,
            targets=[(known[row.contact_hash], channel, purpose) for purpose in purposes],
        )
        return
    entity = Establishment.objects.get(pk=row.establishment_id).legal_entity_id
    for purpose in purposes:
        _oppose(Key(row.contact_hash, channel, purpose, entity), method)


def skip(customer_id, *, source_module, source_ref, user_id) -> None:
    ConsentPass.objects.get_or_create(
        customer=customers.resolve(customer_id),
        source_module=source_module,
        source_ref=source_ref,
        defaults={"passed_by_id": user_id},
    )


# Vie de la fiche client (RG-PRF-04, RG-PRF-05).


def merged(keep, drop) -> None:
    """Un même contact, deux décisions opposées : le refus l'emporte."""
    dropped = contacts.family(drop)
    ours = latest([pk for pk in contacts.family(keep) if pk not in set(dropped)])
    theirs, made = latest(dropped), []
    for key in ours.keys() & theirs.keys():
        decisions = {ours[key].decision, theirs[key].decision}
        if Decision.GRANTED in decisions and len(decisions) > 1:
            made.append(
                ConsentEvent.objects.create(
                    customer=keep,
                    contact_hash=key.contact_hash,
                    channel=key.channel,
                    purpose=key.purpose,
                    legal_entity_id=key.legal_entity_id,
                    decision=Decision.REFUSED,
                    method=Method.MERGE,
                    occurred_at=timezone.now(),
                )
            )
    _tell(keep, made)


def anonymised(customer) -> None:
    """Le journal garde ses empreintes ; les contacts passent en opposition, les liens se ferment.

    Appelée pendant que la fiche porte encore ses contacts : un import ne réinscrira pas la
    personne (RG-ACC-05).
    """
    known = {
        (contacts.digest(row.value), channel)
        for row in contacts.of(customer)
        for channel in contacts.CHANNELS[row.channel]
    }
    known |= {(key.contact_hash, key.channel) for key in latest([customer.pk])}
    entities = LegalEntity.objects.values_list("pk", flat=True)
    for hashed, channel in known:
        for purpose in Purpose.values:
            for entity in entities:
                _oppose(Key(hashed, channel, purpose, entity), Method.ERASURE)
    PreferenceLink.objects.filter(customer=customer, expires_at__gt=timezone.now()).update(
        expires_at=timezone.now()
    )

"""Pièces reçues des modules : réception, écriture, anomalies, regroupement et contrôle (7.6, 14.1).

Chaque événement donne au plus une pièce, et chaque pièce au plus une écriture (RG-IMA-01). Une
pièce qui ne peut pas se compter reste dans la file, avec son motif : elle n'est jamais perdue.
"""

import datetime
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import DomainEvent, Organisation
from apps.core.services import approvals, audit, domain_events, notifications, sequences

from ..models import DailyGroup, FiscalYear, Journal, Ledger, SourceDocument
from . import common, entries, integration, ledgers, posting

Status = SourceDocument.Status
ZERO = Decimal(0)
REPLAY = "source_document.replay"
MAX_BATCH = 200
GROUPS = {
    integration.GROUP_SALES: "Ventes de passage",
    integration.GROUP_PAYMENTS: "Encaissements de passage",
    integration.GROUP_STOCK: "Sorties de stock des ventes",
}
OLD = datetime.timedelta(days=2)  # Au-delà, une anomalie se signale (15.7).


# Réception.


def on_event(event) -> None:
    """Lecteur des événements du Socle et de l'hôtel. Sans dossier actif, rien : l'activation
    reprend ce qui date d'après le début de l'exercice tenu ici."""
    site = event.payload["establishment_id"]
    ledger = ledgers.of(site)
    if ledger is None or ledger.status != Ledger.Status.ACTIVE:
        return
    if site in {str(place.pk) for place in ledgers.covered(ledger.legal_entity_id)}:
        receive(ledger.pk, event)


def receive(ledger_id, event) -> SourceDocument | None:
    """Rejouable : un événement déjà reçu ne fait rien."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        if SourceDocument.objects.filter(event=event).exists():
            return None
        try:
            fact, refusal = integration.translate(event), None
            if fact is None:
                return None
        except Refused as error:
            fact, refusal = None, error
        document = SourceDocument(
            ledger=ledger,
            event=event,
            module=event.producer,
            kind=event.kind,
            status=Status.ANOMALY,
            reason="À traiter",
            **_heading(event, fact),
        )
        first = not SourceDocument.objects.filter(ledger=ledger, status=Status.ANOMALY).exists()
        _process(posting.Rules(ledger), document, fact, refusal)
        if document.status == Status.ANOMALY and first:
            _tell(ledger, "source_document.anomaly", reason=document.reason)
        _wake(ledger, document)
        common.changed()
    return document


def _heading(event, fact) -> dict:
    if fact is None:
        return integration.outline(event)
    return {
        "object_id": fact.object_id,
        "number": fact.number,
        "label": fact.label,
        "establishment_id": fact.establishment_id,
        "day": fact.day,
        "amount": fact.amount,
        "currency": fact.currency,
    }


def kept_from(ledger) -> datetime.date:
    return (
        FiscalYear.objects.filter(ledger=ledger)
        .order_by("starts_on")
        .values_list("kept_from", flat=True)
        .first()
    )


def _set(document, status, *, code="", reason="") -> None:
    document.status, document.code, document.reason = status, code, reason[:300]
    document.version += 1


def _process(rules, document, fact, refusal=None) -> None:
    """Décide du sort d'une pièce (14.1), puis l'enregistre."""
    ledger = rules.ledger
    start = kept_from(ledger)
    if document.day < start:
        # 18.3 : ce qui précède vient de la balance d'ouverture.
        _set(
            document,
            Status.DISCARDED,
            code="AVANT_REPRISE",
            reason=f"Antérieure au {start:%d/%m/%Y}, premier jour tenu ici.",
        )
    elif refusal is not None:
        _set(document, Status.ANOMALY, code=refusal.detail.code, reason=str(refusal.detail))
    elif _orphan(ledger, fact, start):
        _set(
            document,
            Status.ANOMALY,
            code="ORIGINE_ABSENTE",
            reason="La facture d'origine n'est pas encore arrivée ; cet avoir suivra.",
        )
    elif fact.group:
        _set(document, Status.WAITING)
    else:
        _book(rules, [(document, fact)], fact.label, fact.number)
        return
    document.save()


def _orphan(ledger, fact, start) -> bool:
    if not fact.original_id or fact.original_day < start:
        return False
    return not SourceDocument.objects.filter(
        ledger=ledger, kind="invoice.issued", object_id=fact.original_id
    ).exists()


def _book(rules, pairs, label, number, group=None) -> None:
    """Une écriture pour une pièce, ou pour toutes celles d'un groupe. Un refus laisse la pièce
    en anomalie, sans rien d'écrit."""
    ledger, fact = rules.ledger, pairs[0][1]
    documents = [document for document, _ in pairs]
    try:
        with transaction.atomic():
            made = posting.compute(
                rules,
                [element for _, item in pairs for element in item.elements],
                establishment_id=fact.establishment_id,
                day=fact.day,
                parts=[part for _, item in pairs for part in item.taxes],
            )
            entry = None
            if made.rows:
                entry = entries.post(
                    ledger,
                    journal=journal_for(ledger, fact.journal, made.rows),
                    day=fact.day,
                    label=label,
                    number=number,
                    rows=posting.contents(
                        ledger,
                        made.rows,
                        establishment_id=documents[0].establishment_id,
                        day=fact.day,
                        due_on=fact.due_on,
                    ),
                )
            if group is not None and entry is not None:
                group.entry = entry
                group.save()
    except Refused as error:
        for document in documents:
            _set(document, Status.ANOMALY, code=error.detail.code, reason=str(error.detail))
            document.save()
        return
    for document in documents:
        document.rule_versions = made.versions
        if entry is None:
            _set(
                document,
                Status.DISCARDED,
                code="SANS_EFFET",
                reason="Sans effet comptable, selon la règle.",
            )
        else:
            _set(document, Status.BOOKED)
            document.entry, document.group = entry, group
        document.save()


def journal_for(ledger, kind, rows=()) -> Journal:
    """Le journal de la caisse, de la banque ou de l'opérateur touché ; sinon les opérations
    diverses."""
    active = Journal.objects.filter(ledger=ledger, status=Journal.Status.ACTIVE).order_by("code")
    if kind == integration.TREASURY:
        touched = [row.account.pk for row in rows if row.from_method]
        if found := active.filter(account_id__in=touched).first():
            return found
        kind = Journal.Type.GENERAL
    found = active.filter(type=kind).first()
    if found is None:
        raise Refused(
            f"Aucun journal actif de type « {Journal.Type(kind).label} ».", code="JOURNAL_ABSENT"
        )
    return found


def _wake(ledger, document) -> None:
    """Un avoir arrivé avant sa facture se rejoue quand elle arrive (18.3)."""
    if document.kind != "invoice.issued":
        return
    waiting = SourceDocument.objects.filter(
        ledger=ledger,
        status=Status.ANOMALY,
        code="ORIGINE_ABSENTE",
        event__payload__original_invoice_id=str(document.object_id),
    ).select_related("event")
    rules = posting.Rules(ledger) if waiting else None
    for row in waiting:
        _again(rules, row)


# Regroupement des ventes et des encaissements de passage.


def group_due(ledger_id) -> int:
    """Écrit les groupes des journées terminées : une écriture par jour et point de vente."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        waiting = (
            SourceDocument.objects.select_related("event", "establishment")
            .filter(ledger=ledger, status=Status.WAITING)
            .order_by("day", "event__occurred_at")
        )
        batches, today = defaultdict(list), {}
        for document in waiting:
            place = document.establishment
            if place.pk not in today:
                today[place.pk] = sequences.operating_date(place)
            if document.day < today[place.pk]:
                fact = integration.translate(document.event)
                key = (place, document.day, fact.group, fact.outlet, document.currency)
                batches[key].append((document, fact))
        rules = posting.Rules(ledger) if batches else None
        for key, pairs in batches.items():
            _group(rules, key, pairs)
        if batches:
            common.changed()
    return len(batches)


def _group(rules, key, pairs) -> None:
    place, day, kind, outlet, currency = key
    good = []
    for document, fact in pairs:
        try:  # Une pièce sans règle n'arrête pas les autres.
            posting.compute(rules, fact.elements, establishment_id=place.pk, day=day)
            good.append((document, fact))
        except Refused as error:
            _set(document, Status.ANOMALY, code=error.detail.code, reason=str(error.detail))
            document.save()
    if not good:
        return
    group = DailyGroup(
        ledger=rules.ledger,
        establishment=place,
        business_date=day,
        kind=kind,
        outlet=outlet,
        currency=currency,
        count=len(good),
        total=sum((document.amount for document, _ in good), ZERO),
    )
    label = " · ".join(filter(None, (GROUPS[kind], outlet, place.name)))[:200]
    _book(rules, good, label, f"{day:%d/%m/%Y}", group)


def catch_up_all() -> int:
    """À l'activation d'un dossier : les pièces du début de l'exercice tenu ici."""
    return sum(catch_up(pk) for pk in _active())


def group_all() -> int:
    """Tâche planifiée."""
    return sum(group_due(pk) for pk in _active())


def _active():
    return list(Ledger.objects.filter(status=Ledger.Status.ACTIVE).values_list("pk", flat=True))


# Anomalies.


def _again(rules, document) -> None:
    try:
        fact, refusal = integration.translate(document.event), None
    except Refused as error:
        fact, refusal = None, error
    _process(rules, document, fact, refusal)


def replay(ledger_id, documents) -> dict:
    """RG-IMA-05 : après correction, sans le module d'origine. `documents` : une sélection."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        rows = documents.filter(
            Q(status=Status.ANOMALY) | Q(status=Status.DISCARDED, code="ECARTEE"), ledger=ledger
        )
        rows = (
            SourceDocument.objects.select_for_update(of=("self",))
            .select_related("event")
            .filter(pk__in=rows.values("pk"))
            .order_by("event__occurred_at")
        )
        found = list(rows[:MAX_BATCH])
        rules = posting.Rules(ledger)
        for document in found:
            _again(rules, document)
            audit.record(
                "source_document.replay",
                document,
                after={"number": document.number, "status": document.status},
            )
        group_due(ledger.pk)
        common.changed()
    done = SourceDocument.objects.filter(pk__in=[row.pk for row in found])
    failed = done.filter(status=Status.ANOMALY).count()
    return {"replayed": len(found), "booked": len(found) - failed, "failed": failed}


def discard(ledger_id, documents, *, reason) -> int:
    """Sans effet comptable, avec un motif. Une pièce écartée par erreur se rejoue."""
    if not reason.strip():
        raise Refused("Écarter une pièce exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        rows = list(
            SourceDocument.objects.select_for_update().filter(
                pk__in=documents.filter(status=Status.ANOMALY, ledger=ledger).values("pk")
            )
        )
        if not rows:
            raise Refused(
                "Seule une pièce en anomalie s'écarte : une écriture se corrige.",
                code="PIECE_TRAITEE",
            )
        for document in rows:
            before = {"code": document.code, "reason": document.reason}
            _set(document, Status.DISCARDED, code="ECARTEE", reason=reason.strip())
            document.save()
            audit.record(
                "source_document.discard",
                document,
                before=before,
                after={"number": document.number, "reason": document.reason},
            )
        common.changed()
    return len(rows)


def _tell(ledger, kind, **params) -> None:
    people = {
        member.pk
        for place in ledgers.places(ledger.legal_entity_id)
        for member in notifications.holders(REPLAY, place.pk)
    }
    for pk in people:
        notifications.notify(pk, kind, **params)


# Contrôles de chaque nuit.


def _published(ledger):
    """Événements que la comptabilité doit avoir reçus."""
    places = [str(place.pk) for place in ledgers.covered(ledger.legal_entity_id)]
    kept = datetime.datetime.combine(
        kept_from(ledger), datetime.time(), tzinfo=datetime.UTC
    ) - datetime.timedelta(days=1)
    return (
        DomainEvent.objects.filter(
            kind__in=integration.TRANSLATORS,
            occurred_at__gte=kept,
            payload__establishment_id__in=places,
        )
        .exclude(payload__contains={"direct": True})  # Clé souvent absente.
        .order_by("occurred_at")
    )


def catch_up(ledger_id) -> int:
    """Reçoit ce qui manque : pièces d'avant l'activation, ou livraison perdue."""
    ledger = Ledger.objects.get(pk=ledger_id)
    received = SourceDocument.objects.filter(event=OuterRef("pk"))
    missing = _published(ledger).filter(~Exists(received))
    return sum(receive(ledger_id, event) is not None for event in list(missing))


def control(ledger, sites, *, days=7) -> list[dict]:
    """RG-IMA-08 : nombre et total des pièces publiées et reçues, par module, jour et devise."""
    today = approvals.today()
    start = today - datetime.timedelta(days=days - 1)
    name = Organisation.objects.values_list("timezone", flat=True).get(pk=ledger.organisation_id)
    zone = ZoneInfo(name)
    since = datetime.datetime.combine(start, datetime.time(), tzinfo=zone)
    events = _published(ledger).filter(
        occurred_at__gte=since, payload__establishment_id__in=[str(site) for site in sites]
    )
    known = {
        row.event_id: row
        for row in SourceDocument.objects.filter(
            ledger=ledger, event__occurred_at__gte=since, establishment_id__in=sites
        )
    }
    found = {}
    for event in events:
        try:
            fact = integration.translate(event)
            if fact is None:
                continue
            amount, currency = fact.amount, fact.currency
        except Refused:
            outline = integration.outline(event)
            amount, currency = outline["amount"], outline["currency"]
        day = event.occurred_at.astimezone(zone).date()
        row = found.setdefault(
            (day, event.producer, currency),
            {
                "day": day,
                "module": event.producer,
                "currency": currency,
                "published": 0,
                "published_total": ZERO,
                "received": 0,
                "received_total": ZERO,
            },
        )
        row["published"] += 1
        row["published_total"] += amount
        if document := known.get(event.pk):
            row["received"] += 1
            row["received_total"] += document.amount
    return sorted(found.values(), key=lambda row: (row["day"], row["module"]), reverse=True)


def alert(ledger_id) -> int:
    """Signale une fois chaque anomalie de plus de deux jours (15.7)."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        now = timezone.now()
        rows = list(
            SourceDocument.objects.filter(
                ledger=ledger,
                status=Status.ANOMALY,
                alerted_at=None,
                created_at__lte=now - OLD,
            )
        )
        for document in rows:
            document.alerted_at = now
            document.save(update_fields=["alerted_at", "updated_at"])
            domain_events.publish(
                "accounting.document_rejected",
                {
                    "ledger_id": str(ledger.pk),
                    "document_id": str(document.pk),
                    "event_id": str(document.event_id),
                    "establishment_id": str(document.establishment_id),
                    "kind": document.kind,
                    "code": document.code,
                },
                producer="accounting",
            )
        if rows:
            _tell(ledger, "source_document.late", count=len(rows))
    return len(rows)


def check_all() -> int:
    """Tâche planifiée : rattrape, puis signale."""
    count = 0
    for pk in _active():
        count += catch_up(pk)
        alert(pk)
    return count

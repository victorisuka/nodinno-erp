"""Segments : écrire une règle, compter, suivre qui entre et qui sort (spécifications du CRM, 6).

Un segment désigne des clients et ne donne aucun droit de leur écrire (RG-SEG-01) ; rien n'en
découle, ni prix ni refus (RG-SEG-07). Il porte sur un établissement ou sur tout le groupe : on ne
le lit que si l'on a le droit sur tout ce qu'il compte (RG-SEG-03).
"""

import datetime
from decimal import Decimal

from django.db import connection, transaction
from django.db.models import Count, F, IntegerField, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, modules, notifications, parameters, spreadsheet
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import Customer
from apps.socle.services import history as pieces
from apps.socle.services import money

from ..models import (
    Campaign,
    Channel,
    CustomerFact,
    CustomerProfile,
    Segment,
    SegmentList,
    SegmentListEntry,
    SegmentMember,
)
from . import consents, criteria, profiles

VIEW, CREATE, EXPORT = (f"segment.{action}" for action in ("view", "create", "export"))
ASSESSED = "crm.impact_assessment_done"
Status = Segment.Status
SMALL = 5  # RG-SEG-04.
EXAMPLES = 5
YEAR = 12
TREND = datetime.timedelta(days=30)
BATCH = 2000


def _rule(*rows) -> dict:
    return {
        "match": "all",
        "groups": [{"match": "all", "exclude": False, "criteria": list(rows)}],
    }


def _stays(op, value) -> dict:
    return {"criterion": "stays", "op": op, "value": value}


# Segments fournis (6.2) : des points de départ, à copier et à adapter.
PROVIDED = {
    "regulars": _rule(_stays("at_least", 4)),
    "win_back": _rule(
        _stays("at_least", 2),
        {"criterion": "last_visit", "op": "older", "unit": "months", "value": 9},
    ),
    "first_stays": _rule(
        _stays("exactly", 1),
        {"criterion": "last_stay", "op": "within", "unit": "days", "value": 60},
    ),
    "restaurant_only": _rule(
        {"criterion": "visits", "op": "at_least", "value": 3}, _stays("exactly", 0)
    ),
    "weekend": _rule(
        {"criterion": "arrival_days", "op": "at_least", "value": 2, "choices": ["5", "6"]}
    ),
    "active_companies": _rule(
        {"criterion": "kind", "choices": ["societe"]},
        {"criterion": "sent_nights", "op": "at_least", "value": 10, "months": 12},
    ),
    "platforms": _rule({"criterion": "booking_source", "choices": ["plateforme"]}),
}


# Où porte un segment, et qui le lit.


def active_places() -> tuple:
    now = modules.situation()
    return tuple(pk for pk in now.places if now.state(pk, "crm") == modules.State.ACTIVE)


def places_of(establishment_id) -> tuple:
    known = active_places()
    return known if establishment_id is None else tuple(p for p in known if p == establishment_id)


def scope_of(establishment_id) -> criteria.Scope:
    return criteria.Scope(places_of(establishment_id), timezone.localdate())


def _covers(held, code) -> Q:
    mine = set(profiles.places(held, code))
    condition = Q(establishment__in=mine)
    # Le groupe entier ne se lit qu'avec le droit partout.
    return condition | Q(establishment=None) if mine >= set(active_places()) else condition


def readable(held, *more):
    """Segments que cette personne peut lire ; `more` : autres droits exigés au même endroit."""
    rows = Segment.objects.filter(Q(uses_amounts=False) | _covers(held, profiles.AMOUNTS))
    for code in (VIEW, *more):
        rows = rows.filter(_covers(held, code))
    return rows


def may(held, code, establishment_id) -> bool:
    mine = set(profiles.places(held, code))
    wanted = {establishment_id} if establishment_id else set(active_places())
    return bool(wanted) and mine >= wanted


def _sees(held, code, establishment_id) -> None:
    if not may(held, code, establishment_id):
        raise Refused(
            "Ce segment porte sur des établissements dont vous n'avez pas le droit.",
            code="PORTEE_REFUSEE",
        )


def checked(held, rule, establishment_id, *, kept=None) -> dict:
    """La règle relue ; les montants demandent leur propre droit (6.1)."""
    found = criteria.read(rule, places_of(establishment_id), kept=kept)
    if criteria.uses_amounts(found) and not may(held, profiles.AMOUNTS, establishment_id):
        raise Refused(
            "Un critère de montant demande le droit de voir les montants.",
            code="MONTANTS_REFUSES",
        )
    return found


# Compter.


def _roomy() -> None:
    """Les sous-requêtes de 100 000 clients tiennent en mémoire ; le temps de la transaction."""
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL work_mem = '64MB'")


def preview(held, rule, establishment_id) -> dict:
    _sees(held, CREATE, establishment_id)
    rule = checked(held, rule, establishment_id)
    with transaction.atomic():
        _roomy()
        rows = criteria.matching(rule, scope_of(establishment_id))
        size, names = rows.count(), []
        if size and may(held, profiles.VIEW, establishment_id):
            names = [row.customer for row in rows.select_related("customer")[:EXAMPLES]]
        found = {"size": size, "examples": names, "paid": None}
        if may(held, profiles.AMOUNTS, establishment_id):
            found["paid"] = _paid(rows, size, establishment_id)
    return found


def _paid(profile_rows, size, establishment_id) -> dict | None:
    """Payé sur douze mois, hors taxe ; rien pour moins de cinq personnes (RG-SEG-04)."""
    if size < SMALL:
        return None
    scope = scope_of(establishment_id)
    facts = CustomerFact.objects.filter(
        profile__in=profile_rows.order_by().values("pk"),
        establishment__in=scope.places,
        kind__in=[CustomerFact.Kind.INVOICE, CustomerFact.Kind.CREDIT_NOTE],
        occurred_on__gt=criteria.months_before(scope.today, YEAR),
    )
    total = facts.aggregate(n=Sum("base_amount", default=Decimal(0)))["n"]
    base = pieces.base_currency()
    return {
        "amount": str(money.quantize(total, base)),
        "currency": base,
        # Sans taux ce jour-là, une facture ne se convertit pas : l'écran le dit.
        "complete": not facts.filter(base_amount=None).exists(),
    }


def refresh(segment) -> Segment:
    """Qui entre et qui sort, depuis le dernier calcul. Le segment est verrouillé."""
    _roomy()
    rows = criteria.matching(segment.rule, scope_of(segment.establishment_id))
    now, wanted = timezone.now(), set(rows.values_list("customer_id", flat=True))
    here = segment.members.filter(left_at=None)
    known = set(here.values_list("customer_id", flat=True))
    gone, fresh = list(known - wanted), sorted(wanted - known)
    for start in range(0, len(gone), BATCH):
        here.filter(customer_id__in=gone[start : start + BATCH]).update(left_at=now)
    SegmentMember.objects.bulk_create(
        [
            SegmentMember(
                organisation_id=segment.organisation_id,
                segment=segment,
                customer_id=pk,
                entered_at=now,
            )
            for pk in fresh
        ],
        batch_size=BATCH,
    )
    segment.size, segment.counted_at = len(wanted), now
    segment.save(update_fields=["status", "size", "counted_at", "updated_at"])
    return segment


def recount(pk) -> Segment:
    with transaction.atomic():
        segment = _active(pk)
        # Sans établissement ouvert au module, on garde le dernier compte.
        if places_of(segment.establishment_id):
            refresh(segment)
            events.emit("crm.changed")
    return segment


def night() -> int:
    """Chaque nuit : « depuis 9 mois » change sans qu'aucun fait n'arrive (6.3)."""
    ids = list(Segment.objects.filter(status=Status.ACTIVE).values_list("pk", flat=True))
    for pk in ids:
        recount(pk)
    return len(ids)


# Vie d'un segment.


def _changed(segment, action, before=None, **after) -> None:
    audit.record(f"segment.{action}", segment, before=before, after=after)
    events.emit("crm.changed")


def _active(pk) -> Segment:
    segment = Segment.objects.select_for_update().get(pk=pk)
    if segment.status != Status.ACTIVE:
        raise Refused("Ce segment n'est pas actif.", code="SEGMENT_INACTIF")
    return segment


def _named(name, *, but=None) -> str:
    name = " ".join(name.split())
    if not name:
        raise Refused("Donnez un nom au segment.", code="NOM_OBLIGATOIRE")
    twins = Segment.objects.filter(name__iexact=name).exclude(status=Status.ARCHIVED)
    if twins.exclude(pk=but).exists():
        raise Refused("Un segment porte déjà ce nom.", code="NOM_EXISTANT")
    return name


def create(held, *, name, rule, establishment_id) -> Segment:
    _sees(held, CREATE, establishment_id)
    rule = checked(held, rule, establishment_id)
    with transaction.atomic():
        segment = Segment.objects.create(
            name=_named(name),
            rule=rule,
            uses_amounts=criteria.uses_amounts(rule),
            establishment_id=establishment_id,
        )
        _changed(segment, "create", name=segment.name, rule=rule)
    return segment


def update(held, pk, *, name, rule, expected_version) -> Segment:
    with transaction.atomic():
        segment = Segment.objects.select_for_update().get(pk=pk)
        _sees(held, CREATE, segment.establishment_id)
        if segment.status == Status.ARCHIVED:
            raise Refused("Un segment archivé ne change plus.", code="SEGMENT_INACTIF")
        if segment.version != expected_version:
            raise VersionConflict
        before = {"name": segment.name, "rule": segment.rule}
        rule = checked(held, rule, segment.establishment_id, kept=segment.rule)
        segment.name, changed = _named(name, but=pk), rule != segment.rule
        segment.rule, segment.uses_amounts = rule, criteria.uses_amounts(rule)
        segment.rule_version += changed
        segment.version += 1
        segment.save()
        if changed and segment.status == Status.ACTIVE:
            refresh(segment)
        _changed(segment, "update", before=before, name=segment.name, rule=rule)
    return segment


def activate(held, pk) -> Segment:
    """Trier des clients par une règle est un profilage : l'analyse d'impact vient avant (5.4)."""
    with transaction.atomic():
        segment = Segment.objects.select_for_update().get(pk=pk)
        _sees(held, CREATE, segment.establishment_id)
        if segment.status != Status.DRAFT:
            raise Refused("Ce segment n'est plus un brouillon.", code="SEGMENT_ACTIF")
        if not parameters.get(ASSESSED):
            raise Refused(
                "Faites d'abord l'analyse d'impact sur la vie privée, puis déclarez-la dans les "
                "paramètres de l'organisation.",
                code="ANALYSE_IMPACT_ABSENTE",
            )
        segment.status = Status.ACTIVE
        segment.version += 1
        refresh(segment)
        segment.save()
        _changed(segment, "activate", size=segment.size)
    return segment


def archive(held, pk) -> Segment:
    """Il ne se supprime pas : ses listes et ses usages doivent pouvoir le citer (RG-SEG-05)."""
    with transaction.atomic():
        segment = _active(pk)
        _sees(held, CREATE, segment.establishment_id)
        if Campaign.objects.filter(segment=segment, status__in=Campaign.LIVE).exists():
            raise Refused("Une campagne en attente s'en sert.", code="SEGMENT_UTILISE")
        now = timezone.now()
        segment.members.filter(left_at=None).update(left_at=now)
        segment.status, segment.archived_at = Status.ARCHIVED, now
        segment.version += 1
        segment.save()
        _changed(segment, "archive")
    return segment


def discard(held, pk) -> None:
    """Un brouillon n'a servi à personne."""
    with transaction.atomic():
        segment = Segment.objects.select_for_update().get(pk=pk)
        _sees(held, CREATE, segment.establishment_id)
        if segment.status != Status.DRAFT:
            raise Refused(
                "Un segment qui a servi s'archive, il ne se supprime pas.", code="SEGMENT_ACTIF"
            )
        _changed(segment, "delete", before={"name": segment.name})
        segment.delete()


def freeze(held, pk, *, name, user_id) -> SegmentList:
    """Liste datée : ceux d'aujourd'hui, et la règle qui les a choisis."""
    name = " ".join(name.split())
    if not name:
        raise Refused("Donnez un nom à la liste.", code="NOM_OBLIGATOIRE")
    with transaction.atomic():
        segment = _active(pk)
        _sees(held, CREATE, segment.establishment_id)
        refresh(segment)
        if not segment.size:
            raise Refused("Ce segment est vide.", code="SEGMENT_VIDE")
        kept = SegmentList.objects.create(
            segment=segment, name=name, rule=segment.rule, size=segment.size, author_id=user_id
        )
        people = segment.members.filter(left_at=None).values_list("customer_id", flat=True)
        SegmentListEntry.objects.bulk_create(
            [
                SegmentListEntry(
                    organisation_id=segment.organisation_id, list=kept, customer_id=customer_id
                )
                for customer_id in people
            ],
            batch_size=BATCH,
        )
        _changed(segment, "freeze", list=name, size=kept.size)
    return kept


# Lire.


def one(held, pk) -> Segment:
    """Avec ses chiffres et ses listes ; un segment archivé se lit encore."""
    segment = _measured(readable(held)).get(pk=pk)
    segment.shown_lists = segment.lists.select_related("author").order_by("-created_at")
    return segment


def listing(held, *, status=""):
    rows = _measured(readable(held)).order_by("name", "pk")
    return rows.filter(status=status) if status else rows.exclude(status=Status.ARCHIVED)


def _measured(rows):
    since = timezone.now() - TREND
    return rows.select_related("establishment").annotate(
        # Entrés et sortis sur trente jours ; un passage plus court ne compte pas.
        entered=_number(SegmentMember.objects.filter(entered_at__gt=since, left_at=None)),
        left=_number(SegmentMember.objects.filter(left_at__gt=since, entered_at__lte=since)),
        frozen=_number(SegmentList.objects.all()),
    )


def _number(rows):
    counted = rows.filter(segment=OuterRef("pk")).order_by().values("segment")
    counted = counted.annotate(n=Count("pk")).values("n")
    return Coalesce(Subquery(counted, output_field=IntegerField()), 0)


def total_paid(held, segment) -> dict | None:
    if segment.status != Status.ACTIVE or not may(held, profiles.AMOUNTS, segment.establishment_id):
        return None
    inside = segment.members.filter(left_at=None).values("customer")
    return _paid(
        CustomerProfile.objects.filter(customer__in=inside),
        segment.size,
        segment.establishment_id,
    )


def _still_there(prefix="customer__") -> Q:
    """Une fiche archivée ou anonymisée depuis le dernier calcul n'attend pas la nuit."""
    return Q(**{f"{prefix}status": Customer.Status.ACTIVE})


def members(segment, list_id=None):
    """Ceux d'aujourd'hui, ou ceux d'une liste figée."""
    if list_id:
        rows = segment.lists.get(pk=list_id).entries.filter(_still_there())
    else:
        rows = segment.members.filter(_still_there(), left_at=None)
    return rows.select_related("customer").order_by("customer__search_text", "pk")


def of_customer(held, customer) -> list[Segment]:
    inside = SegmentMember.objects.filter(customer=customer, left_at=None).values("segment")
    rows = readable(held, profiles.VIEW).filter(pk__in=inside, status=Status.ACTIVE)
    return list(rows.order_by("name"))


def why(segment, customer) -> dict:
    """« 5 séjours terminés, le dernier le 12 novembre » : ce qui le montre aujourd'hui."""
    profile, base = (
        CustomerProfile.objects.filter(customer=customer).first(),
        pieces.base_currency(),
    )
    found = []
    if profile is not None:
        found = criteria.explain(segment.rule, scope_of(segment.establishment_id), profile)
    for row in found:
        if row["amount"] is not None:
            row["amount"] = str(money.quantize(row["amount"], base))
    return {"labels": labels(segment), "currency": base, "reasons": found}


# Exporter (RG-SEG-06).


def export(held, pk, *, reason, purpose, place, list_id=None) -> tuple[str, bytes]:
    """Les personnes joignables pour cet usage par la société de l'établissement, et leurs seuls
    contacts avec un accord en vigueur."""
    reason = " ".join(reason.split())
    if not reason:
        raise Refused("Dites pourquoi vous exportez cette liste.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        segment = _active(pk)
        _sees(held, EXPORT, segment.establishment_id)
        frozen = segment.lists.get(pk=list_id) if list_id else None
        if frozen is None:
            refresh(segment)
            rows = segment.members.filter(left_at=None)
        else:
            rows = frozen.entries.all()
        people = Customer.objects.filter(
            _still_there(""), pk__in=rows.values("customer")
        ).select_related("company")
        if people.count() < SMALL:
            raise Refused(
                f"Moins de {SMALL} personnes : cette liste ne s'exporte pas.",
                code="SEGMENT_TROP_PETIT",
            )
        people = spreadsheet.limited(people.order_by("search_text", "pk"))
        reachable = consents.reachable_at(
            [row.pk for row in people], purpose=purpose, legal_entity_id=place.legal_entity_id
        )
        if not reachable:
            raise Refused(
                "Personne dans cette liste n'a donné son accord pour cet usage.",
                code="ACCORD_ABSENT",
            )
        name = frozen.name if frozen else segment.name
        content = spreadsheet.build([_sheet(name, people, reachable)])
        _changed(
            segment,
            "export",
            reason=reason,
            purpose=purpose,
            list=str(list_id or ""),
            people=len(reachable),
        )
        for establishment_id in places_of(segment.establishment_id):
            notifications.notify_holders(
                "crm_config.manage",
                establishment_id,
                "segment.exported",
                name=segment.name,
                count=len(reachable),
            )
    return f"segment-{timezone.localdate()}.xlsx", content


CHANNELS = {
    Channel.EMAIL: "E-mail",
    Channel.SMS: "SMS",
    Channel.MESSAGING: "Messagerie",
    Channel.CALL: "Appel",
}


def _sheet(name, people, reachable) -> spreadsheet.Sheet:
    text = spreadsheet.TEXT
    titles = ("Numéro", "Nom", "Société", "Langue", *CHANNELS.values())
    return spreadsheet.Sheet(
        name,
        [(title, text) for title in titles],
        [
            [
                row.number,
                row.display_name,
                row.company.display_name if row.company_id else "",
                row.language,
                *(", ".join(reachable[row.pk].get(channel, ())) for channel in CHANNELS),
            ]
            for row in people
            if row.pk in reachable
        ],
    )


# Fusion et anonymisation, dans la transaction du Socle.


def merged(keep, drop) -> None:
    """La fiche conservée prend la place de l'autre ; sa présence se revoit au prochain calcul."""
    for rows, field in (
        (SegmentMember.objects.filter(left_at=None), "segment"),
        (SegmentListEntry.objects.all(), "list"),
    ):
        ours = rows.filter(customer=keep).values(field)
        twice = rows.filter(customer=drop, **{f"{field}__in": ours})
        if field == "segment":
            _one_less(twice.values(field))
        twice.delete()
    SegmentMember.objects.filter(customer=drop).update(customer=keep)
    SegmentListEntry.objects.filter(customer=drop).update(customer=keep)


def _one_less(segments) -> None:
    Segment.objects.filter(pk__in=segments, size__gt=0).update(size=F("size") - 1)


def anonymised(customer) -> None:
    """Aucun segment, passé ou figé, ne garde la personne ; les listes gardent leur nombre."""
    _one_less(SegmentMember.objects.filter(customer=customer, left_at=None).values("segment"))
    SegmentMember.objects.filter(customer=customer).delete()
    SegmentListEntry.objects.filter(customer=customer).delete()


def offered(held, establishment_id) -> dict:
    """De quoi composer une règle pour cette portée."""
    _sees(held, CREATE, establishment_id)
    amounts = may(held, profiles.AMOUNTS, establishment_id)
    return {
        "choices": criteria.choices(places_of(establishment_id)),
        "criteria": [
            {"code": code, **{k: getattr(row, k) for k in SHAPE}}
            for code, row in criteria.CRITERIA.items()
            if amounts or not row.amounts
        ],
        "provided": [{"code": code, "rule": rule} for code, rule in PROVIDED.items()],
        "currency": pieces.base_currency(),
        "group": may(held, CREATE, None) and len(active_places()) > 1,
        "assessed": bool(parameters.get(ASSESSED)),
    }


SHAPE = ("family", "count", "since", "period", "choices", "optional")


def labels(segment) -> dict:
    """Noms des valeurs citées par la règle : {valeur: nom}, pour l'écrire en une phrase."""
    chosen = {
        value
        for group in segment.rule["groups"]
        for row in group["criteria"]
        for value in row.get("choices", ())
    }
    known = {}
    for rows in criteria.choices(places_of(segment.establishment_id)).values():
        known |= {value: label for value, label in rows.items() if label and value in chosen}
    rows = [
        row
        for group in segment.rule["groups"]
        for row in group["criteria"]
        if row["criterion"] == "company"
    ]
    return known | criteria.companies([pk for row in rows for pk in row["choices"]])

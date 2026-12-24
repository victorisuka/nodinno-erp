"""Immobilisations face aux comptes (RG-IMM-03), tableau exporté et inventaire physique (12.1)."""

from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import (
    Asset,
    AssetComponent,
    AssetCount,
    AssetSighting,
    Depreciation,
    Entry,
    EntryLine,
)
from . import assets, common, periods
from .assets import DEPRECIATED, TANGIBLE

ZERO, Status = Decimal(0), Asset.Status


def directory(establishment_id) -> list[dict]:
    """Fiches citées par un autre module : code et nom, sans valeur."""
    rows = Asset.objects.filter(establishment_id=establishment_id).exclude(status=Status.DISPOSED)
    return [{"id": row.pk, "code": row.code, "label": row.label} for row in rows.order_by("label")]


# Rapprochement avec les comptes.


def candidates(ledger, sites):
    """Débits validés d'un compte d'immobilisation que des fiches ne reprennent pas encore."""
    numbers = Q()
    for prefix in TANGIBLE:
        numbers |= Q(account__number__startswith=prefix)
    lines = (
        EntryLine.objects.filter(
            numbers,
            entry__ledger=ledger,
            entry__status=Entry.Status.VALIDATED,
            entry__origin__in=(Entry.Origin.MANUAL, Entry.Origin.EXACT, Entry.Origin.AUTOMATIC),
            establishment_id__in=sites,
            debit__gt=0,
        )
        .exclude(
            entry__in=Asset.objects.filter(ledger=ledger, service_entry__isnull=False).values(
                "service_entry"
            )
        )
        .select_related("account", "entry__journal", "entry__year", "establishment")
        .order_by("entry__entry_date", "position")
    )
    taken = assets.used_of([line.pk for line in lines])
    found = []
    for line in lines:
        if left := line.debit - taken.get(line.pk, ZERO):
            found.append((line, left))
    return found


def gaps(ledger, until) -> list[dict]:
    """Fiches contre comptes, compte par compte (RG-IMM-03) : seulement ceux qui diffèrent."""
    numbers = Q()
    for prefix in (*TANGIBLE, *DEPRECIATED):
        numbers |= Q(account__number__startswith=prefix)
    books = {
        row["account__number"]: row["debit"] - row["credit"]
        for row in EntryLine.objects.filter(
            numbers,
            entry__ledger=ledger,
            entry__status__in=Entry.BOOKED,
            entry__entry_date__lte=until,
        )
        .values("account__number")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    }
    cards = {}

    def add(number, amount):
        cards[number] = cards.get(number, ZERO) + amount

    held = Asset.objects.filter(ledger=ledger, acquired_on__lte=until).exclude(
        exit_on__lte=until, exit_entry__status__in=Entry.BOOKED
    )
    for asset in held.select_related("account", "service_entry").prefetch_related(
        "components__depreciation_account"
    ):
        number = asset.account.number
        entry = asset.service_entry
        if entry and (entry.entry_date > until or entry.status not in Entry.BOOKED):
            # Encore en cours à cette date.
            number = entry.lines.get(credit__gt=0).account.number
        add(number, asset.cost)
        for component in asset.components.all():
            if component.opening:
                add(component.depreciation_account.number, -component.opening)
    rows = Depreciation.objects.filter(
        active=True,
        component__asset__in=held,
        entry__entry_date__lte=until,
        entry__status__in=Entry.BOOKED,
    )
    for row in rows.values("component__depreciation_account__number").annotate(t=Sum("amount")):
        add(row["component__depreciation_account__number"], -row["t"])
    return [
        {
            "number": number,
            "books": books.get(number, ZERO),
            "cards": cards.get(number, ZERO),
            "gap": books.get(number, ZERO) - cards.get(number, ZERO),
        }
        for number in sorted({*books, *cards})
        if books.get(number, ZERO) != cards.get(number, ZERO)
    ]


def undepreciated(ledger, until) -> list[str]:
    """Biens dont la dotation manque à la fin de l'exercice."""
    return sorted({component.asset.code for component, _ in assets.due(ledger, until)})


# Tableau (export).


def _total(rows) -> Decimal:
    return rows.aggregate(total=Sum("amount"))["total"] or ZERO


def rows(ledger, start, end, sites, unit):
    """Tableau des immobilisations d'une période, un composant par ligne (12.1)."""
    found = (
        AssetComponent.objects.filter(
            asset__ledger=ledger, asset__establishment__in=sites, asset__acquired_on__lte=end
        )
        .exclude(asset__exit_on__lt=start)
        .select_related(
            "asset__family", "asset__account", "asset__establishment", "asset__department"
        )
        .order_by("asset__account__number", "asset__code", "position")
    )
    for component in found:
        asset = component.asset
        made = component.depreciations.filter(active=True, entry__status__in=Entry.BOOKED)

        before = component.opening + _total(made.filter(entry__entry_date__lt=start))
        during = _total(made.filter(entry__entry_date__range=(start, end)))
        gone = asset.exit_on and asset.exit_on <= end
        yield (
            asset.code, asset.label, component.label, asset.family.label, asset.account.number,
            asset.establishment.name, asset.department.label, asset.location,
            asset.serial_number, _day(asset.acquired_on), _day(asset.in_service_on),
            component.months, component.cost.quantize(unit), component.residual.quantize(unit),
            before.quantize(unit), during.quantize(unit), (before + during).quantize(unit),
            (ZERO if gone else component.cost - before - during).quantize(unit),
            _day(asset.exit_on) if gone else "",
        )  # fmt: skip


def _day(value) -> str:
    return f"{value:%d/%m/%Y}" if value else ""


# Inventaire physique.


def open_count(ledger, establishment_id) -> AssetCount | None:
    return AssetCount.objects.filter(
        ledger=ledger, establishment_id=establishment_id, closed_at__isnull=True
    ).first()


def start_count(ledger_id, establishment_id) -> AssetCount:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        if open_count(ledger, establishment_id):
            raise Refused("Un inventaire est déjà en cours ici.", code="INVENTAIRE_EN_COURS")
        row = AssetCount(
            ledger=ledger, establishment_id=establishment_id, started_on=periods.today()
        )
        row.save()
        common.changed()
    return row


def sight(ledger_id, count_id, *, code, state, location="", note="") -> AssetSighting:
    """Un bien vu, d'après son étiquette ; le revoir remplace la réponse."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        count = AssetCount.objects.get(pk=count_id, ledger=ledger)
        if count.closed_at:
            raise Refused("Cet inventaire est terminé.", code="INVENTAIRE_TERMINE")
        asset = Asset.objects.filter(ledger=ledger, code=code.strip().upper()).first()
        if asset is None:
            raise Refused(f"Aucun bien ne porte le code {code.strip()}.", code="BIEN_INCONNU")
        if asset.establishment_id != count.establishment_id:
            raise Refused(
                f"{asset.code} appartient à un autre établissement.", code="ETABLISSEMENT_FIXE"
            )
        assets.not_disposed(asset)
        row = AssetSighting.objects.filter(count=count, asset=asset).first()
        row = row or AssetSighting(count=count, asset=asset)
        row.state, row.location, row.note = state, location.strip(), note.strip()
        row.save()
        if row.location and state != AssetSighting.State.MISSING:
            asset.location = row.location
            asset.version += 1
            asset.save()
        common.changed()
    return row


def expected(count):
    """Biens que cet inventaire doit trouver."""
    return Asset.objects.filter(
        ledger=count.ledger_id,
        establishment_id=count.establishment_id,
        acquired_on__lte=count.started_on,
    ).exclude(status=Status.DISPOSED)


def close_count(ledger_id, count_id) -> AssetCount:
    """Termine l'inventaire ; les biens non vus restent à examiner, aucun ne sort tout seul."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        count = AssetCount.objects.select_for_update().get(pk=count_id, ledger=ledger)
        if count.closed_at:
            raise Refused("Cet inventaire est terminé.", code="INVENTAIRE_TERMINE")
        count.closed_at, count.closed_by_id = timezone.now(), current().user_id
        count.save()
        seen = count.sightings.count()
        audit.record(
            "fixed_asset.count",
            count,
            after={"seen": seen, "unseen": expected(count).exclude(sightings__count=count).count()},
        )
        common.changed()
    return count

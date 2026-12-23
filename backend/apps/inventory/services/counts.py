"""Inventaire physique : feuille de comptage, écarts, validation (EF-INV-06, RG-INV-04).

Ouvrir et clore verrouillent les articles de l'établissement, comme le fait chaque mouvement :
aucun ne se glisse entre la feuille et le verrou du dépôt.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, notifications

from ..models import StockCount, StockCountLine, StockItem, StockLevel
from . import common, items, movements, warehouses
from .units import PRECISION

Status = StockCount.Status
SOURCE = "stock_count"


def _freeze_items(establishment_id) -> None:
    rows = StockItem.objects.select_for_update().filter(establishment_id=establishment_id)
    list(rows.order_by("pk").values_list("pk", flat=True))


def open_count(*, establishment_id, warehouse_id) -> StockCount:
    """La feuille reprend les articles déjà passés par ce dépôt ; un autre s'ajoute en comptant."""
    with transaction.atomic():
        Establishment.objects.select_for_update().get(pk=establishment_id)
        _freeze_items(establishment_id)
        warehouse = warehouses.known(establishment_id, warehouse_id)
        if warehouse.counts.filter(status__in=StockCount.ONGOING).exists():
            raise Refused(
                f"Un inventaire est déjà en cours dans {warehouse.name}.", code="INVENTAIRE_OUVERT"
            )
        last = StockCount.objects.filter(establishment_id=establishment_id).aggregate(
            n=Max("number")
        )
        count = StockCount.objects.create(
            establishment_id=establishment_id,
            warehouse=warehouse,
            number=(last["n"] or 0) + 1,
            opened_by_id=current().user_id,
        )
        levels = StockLevel.objects.filter(warehouse=warehouse).exclude(
            item__status="archive", quantity=0
        )
        for level in levels:
            StockCountLine.objects.create(
                count=count, item_id=level.item_id, expected=level.quantity
            )
        audit.record("stock_count.open", count, after={"warehouse": warehouse.name})
        events.emit("stock.changed")
    return count


def _ongoing(count_id, status, expected_version=None) -> StockCount:
    count = StockCount.objects.select_for_update().get(pk=count_id)
    if expected_version is not None and count.version != expected_version:
        raise common.VersionConflict
    if count.status != status:
        raise Refused(
            "Cet inventaire n'est plus à cette étape. Rechargez la page.", code="INVENTAIRE_FIGE"
        )
    return count


def save_lines(count_id, lines) -> StockCount:
    """Enregistre ce qui est compté ; plusieurs personnes peuvent compter à la fois, la dernière
    saisie d'un article compte. `counted` vide : l'article redevient non compté."""
    ids = [str(row["item_id"]) for row in lines]
    if len(set(ids)) != len(ids):
        raise Refused("Un article est présent deux fois.", code="ARTICLE_EN_DOUBLE")
    with transaction.atomic():
        count = _ongoing(count_id, Status.OPEN)
        known = {str(row.item_id): row for row in count.lines.all()}
        added = [pk for pk in ids if pk not in known]
        items.known(count.establishment_id, added)
        for row in lines:
            pk, counted = str(row["item_id"]), row["counted"]
            if counted is not None:
                counted = Decimal(counted).quantize(PRECISION)
                if counted < 0:
                    raise Refused("On ne compte pas moins que zéro.", code="QUANTITE_INVALIDE")
            line = known.get(pk)
            if line is None:
                level = StockLevel.objects.filter(warehouse=count.warehouse_id, item=pk).first()
                line = StockCountLine(
                    count=count, item_id=pk, expected=level.quantity if level else 0
                )
            line.counted = counted
            line.note = row.get("note", line.note).strip()
            line.counted_by_id = current().user_id if counted is not None else None
            line.counted_at = timezone.now() if counted is not None else None
            line.save()
        events.emit("stock.changed")
    return count


def submit(count_id) -> StockCount:
    """Fin du comptage : les écarts s'affichent et un responsable est prévenu."""
    with transaction.atomic():
        count = _ongoing(count_id, Status.OPEN)
        if not count.lines.exclude(counted=None).exists():
            raise Refused("Comptez au moins un article.", code="COMPTAGE_VIDE")
        count.status, count.version = Status.SUBMITTED, count.version + 1
        count.submitted_at, count.submitted_by_id = timezone.now(), current().user_id
        count.save()
        audit.record("stock_count.submit", count)
        notifications.notify_holders(
            "stock_count.validate",
            count.establishment_id,
            "stock.count_ready",
            number=count.number,
            warehouse=count.warehouse.name,
        )
        events.emit("stock.changed")
    return count


def reopen(count_id, *, expected_version) -> StockCount:
    """Un responsable renvoie la feuille à recompter."""
    with transaction.atomic():
        count = _ongoing(count_id, Status.SUBMITTED, expected_version)
        count.status, count.version = Status.OPEN, count.version + 1
        count.save()
        audit.record("stock_count.reopen", count)
        events.emit("stock.changed")
    return count


def _close(count, status, reason="") -> None:
    count.status, count.version, count.reason = status, count.version + 1, reason
    count.closed_at, count.closed_by_id = timezone.now(), current().user_id
    count.save()


def validate(count_id, *, expected_version) -> StockCount:
    """Chaque écart devient un mouvement, au coût moyen ; puis sortent les ventes en attente."""
    with transaction.atomic():
        count = StockCount.objects.get(pk=count_id)
        _freeze_items(count.establishment_id)
        count = _ongoing(count_id, Status.SUBMITTED, expected_version)
        lines = list(count.lines.exclude(counted=None).select_related("item").order_by("item_id"))
        for line in lines:
            line.unit_cost = line.item.average_cost
            line.save(update_fields=["unit_cost"])
        _close(count, Status.VALIDATED)
        gaps = [line for line in lines if line.counted != line.expected]
        movements.adjust(
            count.establishment_id,
            count.warehouse,
            [(line.item, line.counted - line.expected, line.note) for line in gaps],
            reason=str(count),
            source_type=SOURCE,
            source_id=count.pk,
        )
        audit.record("stock_count.validate", count, after={"lines": len(lines), "gaps": len(gaps)})
        movements.release(count.establishment_id)
        events.emit("stock.changed")
    return count


def cancel(count_id, *, reason) -> StockCount:
    """Le stock reste tel qu'il était ; les ventes en attente sortent."""
    reason = reason.strip()
    if not reason:
        raise Refused("Indiquez pourquoi l'inventaire est annulé.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        count = StockCount.objects.get(pk=count_id)
        _freeze_items(count.establishment_id)
        count = StockCount.objects.select_for_update().get(pk=count_id)
        if count.status not in StockCount.ONGOING:
            raise Refused("Cet inventaire est déjà clos.", code="INVENTAIRE_FIGE")
        _close(count, Status.CANCELLED, reason)
        audit.record("stock_count.cancel", count, after={"reason": reason})
        movements.release(count.establishment_id)
        events.emit("stock.changed")
    return count

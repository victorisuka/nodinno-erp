"""Lots datés et péremption (EF-INV-01 et 07 ; RG-REC-05).

Un article suivi garde, dans chaque dépôt, ses lots avec leur date. La quantité du dépôt reste
celle de `StockLevel` : ce que les lots n'expliquent pas est « sans date » (stock d'avant le suivi,
surplus d'inventaire). Tout s'écrit sous le verrou de l'article, tenu par l'appelant.
"""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, notifications, parameters, sequences
from apps.core.services.legal_entities import VersionConflict

from ..models import (
    StockBatch,
    StockItem,
    StockLevel,
    StockMovementBatch,
    Warehouse,
)
from . import units
from .units import PRECISION

ZERO = Decimal(0)
EXPIRED, NEAR, GOOD, UNDATED = "perime", "proche", "bon", "sans_date"
ALERT_DAYS = "inventory.expiry_alert_days"


def alert_days(item) -> int:
    """Délai de l'article, sinon celui de l'établissement."""
    if item.expiry_alert_days is not None:
        return item.expiry_alert_days
    return parameters.get(ALERT_DAYS, item.establishment_id)


def state(expires_on, today, days) -> str:
    """Un produit est encore bon le jour de sa date."""
    if expires_on < today:
        return EXPIRED
    return NEAR if expires_on <= today + timedelta(days=days) else GOOD


def _present(item, warehouse):
    return StockBatch.objects.filter(item=item, warehouse=warehouse, quantity__gt=0)


def _dated(item, warehouse) -> Decimal:
    return _present(item, warehouse).aggregate(n=Sum("quantity", default=ZERO))["n"]


def _move(movement, batch, quantity) -> None:
    batch.quantity += quantity
    batch.version += 1
    batch.save(update_fields=["quantity", "version"])
    StockMovementBatch.objects.create(movement=movement, batch=batch, quantity=quantity)


def take(movement, item, warehouse, *, before, first=()) -> list[tuple]:
    """Sort des lots ce que le mouvement a retiré ; rend [(lot, date, quantité)].

    `first` : lots à prendre d'abord, [(id, quantité)]. Puis le stock sans date, arrivé avant le
    suivi, puis la date la plus proche. Un lot périmé ne sort qu'en dernier : il se retire en
    perte, et l'alerte ne doit pas disparaître parce qu'un plat a été vendu.
    """
    left = min(-movement.quantity, max(before, ZERO))
    rows = list(_present(item, warehouse).order_by("expires_on", "created_at", "pk"))
    undated = max(before, ZERO) - sum((row.quantity for row in rows), ZERO)
    known, taken = {row.pk: row for row in rows}, defaultdict(lambda: ZERO)
    for pk, quantity in first:
        if pk in known:
            part = min(quantity, known[pk].quantity - taken[pk], left)
            taken[pk] += part
            left -= part
    left -= min(left, undated)
    today = movement.business_date
    for row in sorted(rows, key=lambda r: r.expires_on < today):
        part = min(left, row.quantity - taken[row.pk])
        taken[row.pk] += part
        left -= part
    moved = []
    for row in rows:
        if taken[row.pk]:
            _move(movement, row, -taken[row.pk])
            moved.append((row.lot, row.expires_on, taken[row.pk]))
    return moved


def put(movement, item, warehouse, moved, *, after) -> None:
    """Range `moved` : [(lot, date, quantité)]. Un stock qui était négatif absorbe d'abord ce qui
    lui manquait : les lots ne dépassent jamais la quantité du dépôt."""
    room = max(after, ZERO) - _dated(item, warehouse)
    for lot, expires_on, quantity in moved:
        quantity = min(quantity, room)
        if quantity > 0:
            batch, _ = StockBatch.objects.get_or_create(
                item=item, warehouse=warehouse, lot=lot, expires_on=expires_on
            )
            _move(movement, batch, quantity)
            room -= quantity


def details(movement) -> list[tuple]:
    """Ce qu'un mouvement a pris ou rangé, lot par lot, quantités positives."""
    rows = StockMovementBatch.objects.filter(movement=movement).select_related("batch")
    return [(r.batch.lot, r.batch.expires_on, abs(r.quantity), r.batch_id) for r in rows]


def same(entry, warehouse, quantity) -> list[tuple]:
    """Les lots rangés par cette entrée, là où ils sont maintenant : un transfert les a suivis."""
    found = []
    for lot, expires_on, *_ in details(entry):
        batch = _present(entry.item, warehouse).filter(lot=lot, expires_on=expires_on).first()
        if batch:
            found.append((batch.pk, quantity))
    return found


def given_back(past, item, warehouse, quantity) -> list[tuple]:
    """Lots qu'une source avait pris, pour les lui rendre : la date la plus lointaine d'abord."""
    rows = (
        StockMovementBatch.objects.filter(movement__in=past.filter(item=item, warehouse=warehouse))
        .values("batch__lot", "batch__expires_on")
        .annotate(n=Sum("quantity"))
        .order_by("-batch__expires_on")
    )
    found = []
    for row in rows:
        part = min(-row["n"], quantity)
        if part > 0:
            found.append((row["batch__lot"], row["batch__expires_on"], part))
            quantity -= part
    return found


def arriving(stock, lines, today, *, confirmed) -> list[list[tuple]]:
    """Lots des lignes d'une entrée. Une date passée se refuse ; les dates proches se confirment
    toutes ensemble (RG-REC-05)."""
    found = [_arriving(item, row, today) for item, row in zip(stock, lines, strict=True)]
    near = [
        f"{item.name} ({lots[0][1].isoformat()})"
        for item, lots in zip(stock, found, strict=True)
        if lots and state(lots[0][1], today, alert_days(item)) == NEAR
    ]
    if near and not confirmed:
        raise Refused(
            f"Périme bientôt : {', '.join(near)}. Confirmez que vous l'acceptez.",
            code="PEREMPTION_PROCHE",
        )
    return found


def _arriving(item, row, today) -> list[tuple]:
    """[(lot, date)], vide pour un article sans suivi."""
    lot, expires_on = (row.get("lot") or "").strip(), row.get("expires_on")
    if not item.tracks_expiry:
        if lot or expires_on:
            raise Refused(
                f"{item.name} n'est pas suivi par date de péremption.", code="ARTICLE_SANS_SUIVI"
            )
        return []
    if not expires_on:
        raise Refused(
            f"Indiquez la date de péremption de {item.name}.", code="PEREMPTION_OBLIGATOIRE"
        )
    if expires_on < today:
        raise Refused(f"{item.name} est déjà périmé : refusez-le.", code="PEREMPTION_PASSEE")
    return [(lot, expires_on)]


def chosen(item, warehouse, batch_id, quantity) -> list[tuple]:
    """Lot désigné pour une sortie ; vide : le stock choisit."""
    if not batch_id:
        return []
    batch = StockBatch.objects.filter(pk=batch_id, item=item, warehouse=warehouse).first()
    if batch is None or not item.tracks_expiry:
        raise Refused(f"Ce lot de {item.name} n'est pas dans ce dépôt.", code="LOT_INCONNU")
    if batch.quantity < quantity:
        raise Refused(
            f"Il reste {units.plain(batch.quantity)} {units.label(item.unit)} de ce lot de "
            f"{item.name}.",
            code="LOT_INSUFFISANT",
        )
    return [(batch.pk, quantity)]


def forget(item) -> None:
    """Suivi arrêté : les dates ne se tiennent plus, l'historique garde les siennes."""
    StockBatch.objects.filter(item=item, quantity__gt=0).update(quantity=ZERO)


def _locked_item(establishment_id, pk) -> StockItem:
    item = StockItem.objects.select_for_update().get(pk=pk, establishment_id=establishment_id)
    if not item.tracks_expiry:
        raise Refused(
            f"{item.name} n'est pas suivi par date de péremption.", code="ARTICLE_SANS_SUIVI"
        )
    return item


def _facts(batch, quantity) -> dict:
    return {
        "warehouse": batch.warehouse.name,
        "lot": batch.lot,
        "expires_on": batch.expires_on.isoformat(),
        "quantity": str(quantity),
    }


def date_stock(
    *, establishment_id, item_id, warehouse_id, expires_on, quantity, lot=""
) -> StockBatch:
    """Date une partie du stock sans date. La quantité du dépôt ne bouge pas."""
    quantity = Decimal(quantity).quantize(PRECISION)
    with transaction.atomic():
        warehouse = Warehouse.objects.get(pk=warehouse_id, establishment_id=establishment_id)
        item = _locked_item(establishment_id, item_id)
        level = StockLevel.objects.filter(item=item, warehouse=warehouse).first()
        undated = max(level.quantity if level else ZERO, ZERO) - _dated(item, warehouse)
        if quantity <= 0:
            raise Refused("Une quantité est plus grande que zéro.", code="QUANTITE_INVALIDE")
        if quantity > undated:
            raise Refused(
                f"Il reste {units.plain(undated)} {units.label(item.unit)} de {item.name} "
                f"sans date dans {warehouse.name}.",
                code="STOCK_INSUFFISANT",
            )
        batch, _ = StockBatch.objects.get_or_create(
            item=item, warehouse=warehouse, lot=lot.strip(), expires_on=expires_on
        )
        batch.quantity += quantity
        batch.version += 1
        batch.save()
        audit.record("stock_batch.date", item, after=_facts(batch, quantity))
        events.emit("stock.changed")
    return batch


def correct(batch_id, *, expected_version, expires_on, lot="") -> StockBatch:
    """Date ou numéro mal saisis. Si le lot corrigé existe déjà dans ce dépôt, ils se rejoignent."""
    lot = lot.strip()
    with transaction.atomic():
        asked = StockBatch.objects.select_related("item", "warehouse").get(pk=batch_id)
        item = _locked_item(asked.item.establishment_id, asked.item_id)
        batch = StockBatch.objects.select_related("warehouse").get(pk=batch_id)
        if batch.version != expected_version:
            raise VersionConflict
        if (batch.lot, batch.expires_on) == (lot, expires_on):
            return batch
        before, quantity = _facts(batch, batch.quantity), batch.quantity
        twin = StockBatch.objects.filter(
            item=item, warehouse=batch.warehouse, lot=lot, expires_on=expires_on
        ).first()
        if twin:
            batch.quantity, batch.version = ZERO, batch.version + 1
            batch.save()
            batch = twin
            batch.quantity += quantity
        else:
            batch.lot, batch.expires_on = lot, expires_on
            batch.warned = ""  # Une autre date : l'alerte peut revenir.
        batch.version += 1
        batch.save()
        audit.record("stock_batch.edit", item, before=before, after=_facts(batch, quantity))
        events.emit("stock.changed")
    return batch


def today_of(establishment_id):
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id))


def _rows(establishment_id):
    return (
        StockBatch.objects.filter(
            item__establishment_id=establishment_id, item__tracks_expiry=True, quantity__gt=0
        )
        .select_related("item", "warehouse")
        .order_by("expires_on", "item__name", "pk")
    )


def soonest(establishment_id) -> dict:
    """{article: (première date, état)} pour l'écran du stock."""
    today, found = today_of(establishment_id), {}
    default = parameters.get(ALERT_DAYS, establishment_id)
    for row in _rows(establishment_id):
        if row.item_id not in found:
            days = row.item.expiry_alert_days
            found[row.item_id] = (
                row.expires_on,
                state(row.expires_on, today, default if days is None else days),
            )
    return found


def listing(establishment_id) -> dict:
    """Tout ce qui est suivi et présent : les lots par date, puis ce qui reste à dater."""
    place = Establishment.objects.get(pk=establishment_id)
    today = sequences.operating_date(place)
    default = parameters.get(ALERT_DAYS, establishment_id)
    found, dated = [], defaultdict(lambda: ZERO)
    for row in _rows(establishment_id):
        days = row.item.expiry_alert_days
        dated[row.item_id, row.warehouse_id] += row.quantity
        found.append(
            {
                "id": row.pk,
                "item": row.item,
                "warehouse": row.warehouse,
                "lot": row.lot,
                "expires_on": row.expires_on,
                "quantity": row.quantity,
                "state": state(row.expires_on, today, default if days is None else days),
                "version": row.version,
            }
        )
    levels = StockLevel.objects.filter(
        item__establishment_id=establishment_id, item__tracks_expiry=True, quantity__gt=0
    )
    for level in levels.select_related("item", "warehouse").order_by("item__name", "pk"):
        left = level.quantity - dated[level.item_id, level.warehouse_id]
        if left > 0:
            found.append(
                {
                    "id": None,
                    "item": level.item,
                    "warehouse": level.warehouse,
                    "lot": "",
                    "expires_on": None,
                    "quantity": left,
                    "state": UNDATED,
                    "version": None,
                }
            )
    return {"currency": place.main_currency, "today": today, "rows": found}


def remind() -> int:
    """Un message par établissement quand des lots approchent de leur date, un autre quand ils
    la dépassent ; chaque lot n'est annoncé qu'une fois à chaque étape (EF-INV-07)."""
    count = 0
    places = StockItem.objects.filter(tracks_expiry=True).values_list("establishment_id", flat=True)
    for establishment_id in set(places.order_by()):
        with transaction.atomic():
            news = defaultdict(list)
            content = listing(establishment_id)
            for row in content["rows"]:
                if row["state"] in (NEAR, EXPIRED):
                    news[row["state"]].append(row)
            for step, rows in news.items():
                ids = [row["id"] for row in rows]
                fresh = (
                    StockBatch.objects.select_for_update().filter(pk__in=ids).exclude(warned=step)
                )
                new = set(fresh.values_list("pk", flat=True))
                if not new:
                    continue
                names = sorted({row["item"].name for row in rows if row["id"] in new})
                notifications.notify_holders(
                    "stock_movement.create",
                    establishment_id,
                    "stock.expired" if step == EXPIRED else "stock.expiring",
                    items=", ".join(names[:5]) + (f" (+{len(names) - 5})" if names[5:] else ""),
                    place=rows[0]["item"].establishment.name,
                )
                StockBatch.objects.filter(pk__in=new).update(warned=step)
                count += len(new)
    return count


def of_movements(rows) -> dict:
    """{mouvement: [détails]} pour l'historique."""
    found = defaultdict(list)
    details = StockMovementBatch.objects.filter(movement__in=[row.pk for row in rows])
    for row in details.select_related("batch").order_by("batch__expires_on", "pk"):
        found[row.movement_id].append(
            {
                "lot": row.batch.lot,
                "expires_on": row.batch.expires_on,
                "quantity": abs(row.quantity),
            }
        )
    return found

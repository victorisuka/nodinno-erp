"""Mouvements de stock et coût moyen pondéré (EF-INV-03, 05 et 08 ; RG-INV-01, 02 et 05).

Chaque écriture verrouille les articles dans l'ordre de leur identifiant, puis tient la quantité
du dépôt et le coût moyen de l'article sur tout l'établissement.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, notifications, parameters, sequences

from ..models import PendingSettlement, StockCount, StockItem, StockLevel, StockMovement
from . import batches, items, published, units, warehouses
from .units import PRECISION, plain

Kind = StockMovement.Kind
MANUAL = (Kind.ENTRY, Kind.EXIT, Kind.LOSS, Kind.TRANSFER)
ZERO = Decimal(0)


@dataclass
class Book:
    """Ce qui est commun aux écritures d'une même demande."""

    establishment_id: object
    kind: str
    values: dict

    def __post_init__(self):
        self.negative = parameters.get("inventory.allow_negative", self.establishment_id)
        # Lu une fois les articles verrouillés : aucun inventaire ne s'ouvre entre-temps.
        self.counting = _counting(self.establishment_id)

    def write(
        self, item, warehouse, quantity, *, cost=None, revalue=False, first=(), dated=(), **extra
    ):
        """`quantity` négative : une sortie, au coût moyen si `cost` est vide. `revalue` : le coût
        entre dans la moyenne, ou en ressort. `first` : lots à prendre d'abord ; `dated` : lots à
        ranger. Le mouvement rendu porte `moved`, les lots qu'il a pris."""
        if warehouse.pk in self.counting:
            raise Refused(
                f"Un inventaire est en cours dans {warehouse.name} : ses mouvements attendent "
                "qu'il soit validé.",
                code="DEPOT_EN_INVENTAIRE",
            )
        level, _ = StockLevel.objects.get_or_create(item=item, warehouse=warehouse)
        before = items.total(item)
        level.quantity += quantity
        if quantity < 0 and level.quantity < 0 and not self.negative:
            raise Refused(
                f"Stock insuffisant : il reste {plain(level.quantity - quantity)} "
                f"{units.label(item.unit)} de {item.name} dans {warehouse.name}.",
                code="STOCK_INSUFFISANT",
            )
        level.save(update_fields=["quantity"])
        cost = item.average_cost if cost is None else cost
        if revalue and cost is not None:
            _revalue(item, before, quantity, cost)
        row = StockMovement.objects.create(
            establishment_id=self.establishment_id,
            item=item,
            warehouse=warehouse,
            kind=self.kind,
            quantity=quantity,
            unit_cost=cost,
            balance=level.quantity,
            average_cost=item.average_cost,
            **{**self.values, **extra},
        )
        row.moved = []
        if item.tracks_expiry and quantity < 0:
            row.moved = batches.take(
                row, item, warehouse, before=level.quantity - quantity, first=first
            )
        elif item.tracks_expiry and dated:
            batches.put(row, item, warehouse, dated, after=level.quantity)
        return row


def _counting(establishment_id) -> set:
    rows = StockCount.objects.filter(
        establishment_id=establishment_id, status__in=StockCount.ONGOING
    )
    return set(rows.values_list("warehouse_id", flat=True))


def _revalue(item, before, quantity, cost) -> None:
    """Moyenne pondérée. Un stock nul ou négatif n'a plus de valeur : le nouveau coût la donne."""
    after = before + quantity
    if quantity > 0 and (before <= 0 or item.average_cost is None):
        average = cost
    elif after > 0:
        average = (before * item.average_cost + quantity * cost) / after
    else:
        return  # Tout ressort : la dernière moyenne connue reste.
    item.average_cost = max(average, ZERO).quantize(PRECISION)
    item.save(update_fields=["average_cost"])


def _locked(ids) -> dict:
    found = StockItem.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    return {str(row.pk): row for row in found}


def day_of(establishment_id, at=None):
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id), at)


def _warn(item, before) -> None:
    """Une fois, quand le seuil est franchi ou que l'article vient à manquer (EF-INV-07)."""
    after = items.total(item)
    low = items.is_low(item, after) and not items.is_low(item, before)
    if low or (before > 0 >= after):
        notifications.notify_holders(
            "stock_movement.create",
            item.establishment_id,
            "stock.low" if after > 0 else "stock.missing",
            item=item.name,
            quantity=plain(after),
            unit=units.label(item.unit),
        )


def _quantity(item, row) -> Decimal:
    quantity = Decimal(row["quantity"])
    if row.get("packaged"):
        if not item.purchase_factor:
            raise Refused(f"{item.name} n'a pas d'unité d'achat.", code="CONVERSION_INVALIDE")
        quantity *= item.purchase_factor
    quantity = quantity.quantize(PRECISION)
    if quantity <= 0:
        raise Refused("Une quantité est plus grande que zéro.", code="QUANTITE_INVALIDE")
    return quantity


def _costs(rows, quantities, fees) -> list[Decimal]:
    """Coût par unité de stock, frais d'approche répartis selon la valeur (RG-INV-05)."""
    if any(row.get("unit_price") is None for row in rows):
        raise Refused("Indiquez le prix d'achat de chaque article.", code="PRIX_INVALIDE")
    values = [Decimal(row["quantity"]) * Decimal(row["unit_price"]) for row in rows]
    total = sum(values, ZERO)
    if fees and not total:
        raise Refused(
            "Des frais se répartissent sur des articles qui ont un prix.", code="PRIX_INVALIDE"
        )
    return [
        ((value + (fees * value / total if fees else ZERO)) / quantity).quantize(PRECISION)
        for value, quantity in zip(values, quantities, strict=True)
    ]


def _already(operation_id, establishment_id):
    rows = StockMovement.objects.filter(
        operation_id=operation_id, establishment_id=establishment_id
    )
    return list(rows.order_by("position", "quantity"))


def record(
    *,
    establishment_id,
    operation_id,
    kind,
    warehouse_id,
    lines,
    target_id=None,
    reason="",
    reference="",
    fees=ZERO,
    confirm_expiry=False,
) -> list[StockMovement]:
    """Geste du magasinier. `lines` : [{"item_id", "quantity", "packaged", "unit_price"}], avec
    "lot" et "expires_on" pour l'entrée d'un article daté, "batch_id" pour sortir un lot précis.
    `confirm_expiry` : une date proche est acceptée en connaissance de cause.

    Tout réussit ensemble, ou rien ; le même envoi reçu deux fois ne compte qu'une fois.
    """
    kind, reason, fees = Kind(kind), reason.strip(), Decimal(fees or 0)
    if kind not in MANUAL:
        raise Refused("Ce mouvement ne se saisit pas.", code="MOUVEMENT_INVALIDE")
    if kind in (Kind.EXIT, Kind.LOSS) and not reason:
        raise Refused("Indiquez le motif de la sortie.", code="MOTIF_OBLIGATOIRE")
    if not lines:
        raise Refused("Ajoutez au moins un article.", code="MOUVEMENT_INVALIDE")
    ids = [str(row["item_id"]) for row in lines]
    # Un article revient seulement avec un autre lot.
    marks = ("lot", "expires_on") if kind == Kind.ENTRY else ("batch_id",)
    if len({(row["item_id"], *(row.get(m) or "" for m in marks)) for row in lines}) != len(ids):
        raise Refused("Un article est présent deux fois.", code="ARTICLE_EN_DOUBLE")
    with transaction.atomic():
        warehouse = warehouses.known(establishment_id, warehouse_id)
        target = None
        if kind == Kind.TRANSFER:
            target = warehouses.known(establishment_id, target_id)
            if target.pk == warehouse.pk:
                raise Refused("Choisissez deux dépôts différents.", code="DEPOT_INCONNU")
        items.known(establishment_id, ids)
        locked = _locked(ids)
        done = _already(operation_id, establishment_id)
        if done:
            return done
        stock = [locked[pk] for pk in ids]
        quantities = [_quantity(item, row) for item, row in zip(stock, lines, strict=True)]
        costs = _costs(lines, quantities, fees) if kind == Kind.ENTRY else [None] * len(lines)
        today = day_of(establishment_id)
        book = Book(
            establishment_id,
            kind,
            {
                "reason": reason,
                "reference": reference.strip(),
                "business_date": today,
                "operation_id": operation_id,
                "created_by_id": current().user_id,
            },
        )
        dates = [()] * len(lines)
        if kind == Kind.ENTRY:
            dates = batches.arriving(stock, lines, today, confirmed=confirm_expiry)
        written = []
        for position, (item, line, quantity, cost, dated) in enumerate(
            zip(stock, lines, quantities, costs, dates, strict=True)
        ):
            before = items.total(item)
            if kind == Kind.ENTRY:
                written.append(
                    book.write(
                        item,
                        warehouse,
                        quantity,
                        cost=cost,
                        revalue=True,
                        dated=[(*lot, quantity) for lot in dated],
                        position=position,
                    )
                )
                continue
            first = batches.chosen(item, warehouse, line.get("batch_id"), quantity)
            out = book.write(item, warehouse, -quantity, first=first, position=position)
            written.append(out)
            if target:
                # Les lots suivent la marchandise.
                written.append(
                    book.write(item, target, quantity, dated=out.moved, position=position)
                )
            else:
                _warn(item, before)
        _done(written)
        return written


def _done(written, *, automatic=False) -> None:
    published.moved(written, automatic=automatic)
    events.emit("stock.changed")


def receive(
    *,
    establishment_id,
    source_type,
    source_id,
    lines,
    business_date,
    reference="",
    confirm_expiry=False,
) -> list[StockMovement]:
    """Entrée demandée par un autre module, au coût qu'il a calculé, dans sa transaction.

    `lines` : [{"item_id", "warehouse", "quantity", "cost", "lot", "expires_on"}], en unité de
    stock. Un article archivé depuis la commande entre quand même. La source sert de clé : la base
    refuse une seconde entrée pour la même.
    """
    if not lines:
        return []
    with transaction.atomic():
        locked = _locked({str(row["item_id"]) for row in lines})
        stock = [locked[str(row["item_id"])] for row in lines]
        for row in lines:
            warehouses.known(establishment_id, row["warehouse"].pk)
        dates = batches.arriving(stock, lines, day_of(establishment_id), confirmed=confirm_expiry)
        book = Book(
            establishment_id,
            Kind.ENTRY,
            {
                "reference": reference,
                "business_date": business_date,
                "operation_id": source_id,
                "created_by_id": current().user_id,
                "source_type": source_type,
                "source_id": source_id,
            },
        )
        written = [
            book.write(
                item,
                row["warehouse"],
                Decimal(row["quantity"]).quantize(PRECISION),
                cost=row["cost"],
                revalue=True,
                dated=[(*lot, Decimal(row["quantity"]).quantize(PRECISION)) for lot in dated],
                position=position,
            )
            for position, (item, row, dated) in enumerate(zip(stock, lines, dates, strict=True))
        ]
        _done(written)
        return written


def send_back(
    *, establishment_id, source_type, source_id, lines, business_date, reference=""
) -> list[StockMovement]:
    """Rend une partie d'une entrée, à son coût : la valeur du stock revient à ce qu'elle était.

    `lines` : [{"entry", "warehouse", "quantity", "reason"}] ; `entry` : le mouvement d'entrée.
    Jamais plus que ce que le dépôt contient, même là où le stock peut passer sous zéro.
    """
    with transaction.atomic():
        locked = _locked({str(row["entry"].item_id) for row in lines})
        before = {pk: items.total(item) for pk, item in locked.items()}
        book = Book(
            establishment_id,
            Kind.ENTRY,
            {
                "reference": reference,
                "business_date": business_date,
                "operation_id": source_id,
                "created_by_id": current().user_id,
                "source_type": source_type,
                "source_id": source_id,
            },
        )
        book.negative, written = False, []
        for position, row in enumerate(lines):
            entry, place = row["entry"], row["warehouse"]
            warehouses.known(establishment_id, place.pk)
            item = locked[str(entry.item_id)]
            written.append(
                book.write(
                    item,
                    place,
                    -row["quantity"],
                    cost=entry.unit_cost,
                    revalue=True,
                    first=batches.same(entry, place, row["quantity"]),
                    position=position,
                    reason=row["reason"],
                )
            )
        for pk, item in locked.items():
            _warn(item, before[pk])
        _done(written)
        return written


def withdraw(*, establishment_id, source_type, source_id, reason) -> list[StockMovement]:
    """Annule l'entrée d'une source, ou ce qui en avait été rendu : même quantité, même coût,
    mêmes lots."""
    with transaction.atomic():
        rows = StockMovement.objects.filter(
            establishment_id=establishment_id,
            source_type=source_type,
            source_id=source_id,
            reverses=None,
        ).select_related("warehouse")
        locked = _locked({str(pk) for pk in rows.values_list("item_id", flat=True)})
        before = {pk: items.total(item) for pk, item in locked.items()}
        book = Book(
            establishment_id,
            Kind.ENTRY,
            {
                "reason": reason,
                "business_date": day_of(establishment_id),
                "created_by_id": current().user_id,
                "source_type": source_type,
                "source_id": source_id,
            },
        )
        written = []
        for row in rows.order_by("position"):
            lots = batches.details(row)
            written.append(
                book.write(
                    locked[str(row.item_id)],
                    row.warehouse,
                    -row.quantity,
                    cost=row.unit_cost,
                    revalue=True,
                    first=[(pk, quantity) for *_, quantity, pk in lots],
                    dated=[lot[:3] for lot in lots],
                    reference=row.reference,
                    reverses=row,
                )
            )
        for pk, item in locked.items():
            _warn(item, before[pk])
        if written:
            _done(written)
        return written


def reverse(movement_id, *, reason) -> list[StockMovement]:
    """Mouvement inverse, au même coût ; un transfert se corrige des deux côtés (RG-INV-02)."""
    reason = reason.strip()
    if not reason:
        raise Refused("Indiquez pourquoi ce mouvement est corrigé.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        asked = StockMovement.objects.get(pk=movement_id)
        item = _locked([asked.item_id])[str(asked.item_id)]
        if asked.kind not in MANUAL or asked.reverses_id or asked.source_type:
            raise Refused("Ce mouvement ne se corrige pas ici.", code="MOUVEMENT_INVALIDE")
        rows = StockMovement.objects.filter(
            operation_id=asked.operation_id, position=asked.position
        ).select_related("warehouse")
        if StockMovement.objects.filter(reverses__in=rows).exists():
            raise Refused("Ce mouvement est déjà corrigé.", code="MOUVEMENT_CORRIGE")
        book = Book(
            asked.establishment_id,
            asked.kind,
            {
                "reason": reason,
                "reference": asked.reference,
                "business_date": day_of(asked.establishment_id),
                "created_by_id": current().user_id,
            },
        )
        before = items.total(item)
        # Un transfert reprend d'abord là où la marchandise est arrivée.
        written, moved = [], None
        for row in rows.order_by("-quantity"):
            lots = batches.details(row)
            done = book.write(
                item,
                row.warehouse,
                -row.quantity,
                cost=row.unit_cost,
                revalue=asked.kind != Kind.TRANSFER,
                first=[(pk, quantity) for *_, quantity, pk in lots],
                # Un transfert ramène ce que l'autre dépôt a rendu ; une sortie, ce qu'elle a pris.
                dated=[lot[:3] for lot in lots] if moved is None else moved,
                reverses=row,
            )
            written.append(done)
            moved = done.moved
        audit.record("stock_movement.reverse", asked, after={"reason": reason})
        _warn(item, before)
        _done(written)
        return written


def sourced(source_type, source_id) -> bool:
    """Vrai aussi quand la sortie attend la fin d'un inventaire."""
    source = {"source_type": source_type, "source_id": source_id}
    return any(m.objects.filter(**source).exists() for m in (StockMovement, PendingSettlement))


def issue(
    *,
    establishment_id,
    source_type,
    source_id,
    item_id,
    warehouse_id,
    quantity,
    reason,
    reference="",
) -> StockMovement:
    """Sortie d'un article pour un autre module, au coût du moment, que le mouvement rendu porte.

    Une seule par source : rejouée, elle ne sort rien de plus. Refusée si le stock manque ou si le
    dépôt est en inventaire, comme un geste du magasinier.
    """
    with transaction.atomic():
        warehouse = warehouses.known(establishment_id, warehouse_id)
        items.known(establishment_id, [item_id])
        item = _locked([str(item_id)])[str(item_id)]
        source = {"source_type": source_type, "source_id": source_id}
        done = StockMovement.objects.filter(
            establishment_id=establishment_id, kind=Kind.EXIT, **source
        ).first()
        if done is not None:
            return done
        quantity = _quantity(item, {"quantity": quantity})
        before = items.total(item)
        book = Book(
            establishment_id,
            Kind.EXIT,
            {
                "reason": reason[:300],
                "reference": reference,
                "business_date": day_of(establishment_id),
                "created_by_id": current().user_id,
                **source,
            },
        )
        row = book.write(item, warehouse, -quantity)
        _warn(item, before)
        _done([row])
        return row


def give_back(*, establishment_id, source_type, source_id, quantity, reason) -> StockMovement:
    """Rend au dépôt une part de ce qu'`issue` a sorti, au même coût et avec les mêmes lots."""
    with transaction.atomic():
        past = StockMovement.objects.filter(
            establishment_id=establishment_id, source_type=source_type, source_id=source_id
        )
        out = past.select_related("warehouse").get(kind=Kind.EXIT)
        item = _locked([str(out.item_id)])[str(out.item_id)]
        quantity = _quantity(item, {"quantity": quantity})
        if quantity > -past.aggregate(n=Sum("quantity"))["n"]:
            raise Refused("On ne rend pas plus que ce qui est sorti.", code="QUANTITE_INVALIDE")
        book = Book(
            establishment_id,
            Kind.RETURN,
            {
                "reason": reason[:300],
                "reference": out.reference,
                "business_date": day_of(establishment_id),
                "created_by_id": current().user_id,
                "source_type": source_type,
                "source_id": source_id,
            },
        )
        row = book.write(
            item,
            out.warehouse,
            quantity,
            cost=out.unit_cost,
            revalue=out.unit_cost is not None,
            dated=batches.given_back(past, item, out.warehouse, quantity),
        )
        _done([row])
        return row


def settle(
    *, establishment_id, source_type, source_id, wanted, kind=Kind.SALE, reason="", at=None
) -> list[StockMovement]:
    """Amène ce que `source` a sorti du stock à `wanted` : {article: (dépôt ou None, quantité)}.

    Seul l'écart bouge : rejouée, la demande n'a pas d'autre effet (EF-INV-08). Une vente n'est
    jamais refusée : ce qui manque est noté sur le mouvement. Une quantité négative rend au stock.
    Si l'un des dépôts est en inventaire, la demande attend sa clôture (RG-INV-04).
    """
    past = StockMovement.objects.filter(
        establishment_id=establishment_id, source_type=source_type, source_id=source_id
    )
    wanted = {str(pk): row for pk, row in wanted.items()}
    ids = set(wanted) | {str(pk) for pk in past.values_list("item_id", flat=True)}
    written = []
    with transaction.atomic():
        gaps = []
        for pk, item in _locked(ids).items():
            place, quantity = wanted.get(pk, (None, ZERO))
            sums = past.filter(item=item).aggregate(
                out=Sum("quantity", default=ZERO), short=Sum("shortage", default=ZERO)
            )
            gap = Decimal(quantity).quantize(PRECISION) + sums["out"] - sums["short"]
            if not gap:
                continue
            if place is None and pk not in wanted:
                place = past.filter(item=item).values_list("warehouse_id", flat=True).first()
            gaps.append((item, gap, warehouses.serving(establishment_id, place), sums["short"]))
        source = {"source_type": source_type, "source_id": source_id}
        counting = _counting(establishment_id)
        if any(warehouse.pk in counting for _, _, warehouse, _ in gaps):
            PendingSettlement.objects.update_or_create(
                **source,
                defaults={
                    "establishment_id": establishment_id,
                    "kind": kind,
                    "reason": reason[:300],
                    "occurred_at": at,
                    "wanted": {
                        pk: [str(place) if place else None, str(quantity)]
                        for pk, (place, quantity) in wanted.items()
                    },
                },
            )
            return []
        PendingSettlement.objects.filter(**source).delete()
        for item, gap, warehouse, short in gaps:
            book = Book(
                establishment_id,
                kind if gap > 0 else Kind.RETURN,
                {
                    "reason": reason[:300],
                    "business_date": day_of(establishment_id, at),
                    "source_type": source_type,
                    "source_id": source_id,
                },
            )
            before = items.total(item)
            if gap > 0:
                level = StockLevel.objects.filter(item=item, warehouse=warehouse).first()
                there = max(level.quantity, ZERO) if level else ZERO
                taken = gap if book.negative else min(there, gap)
                missing = gap - taken
            else:
                # Ce qui n'était pas sorti n'est pas rendu.
                missing = max(gap, -short)
                taken = gap - missing
            # Ce qui revient reprend les dates des lots que cette source avait pris.
            dated = batches.given_back(past, item, warehouse, -taken) if taken < 0 else ()
            written.append(book.write(item, warehouse, -taken, shortage=missing, dated=dated))
            _warn(item, before)
        if written:
            _done(written, automatic=True)
    return written


def release(establishment_id) -> None:
    """Sort ce qui attendait la fin d'un inventaire ; attend encore si un autre dépôt en a un."""
    for row in PendingSettlement.objects.filter(establishment_id=establishment_id).order_by(
        "created_at"
    ):
        settle(
            establishment_id=establishment_id,
            source_type=row.source_type,
            source_id=row.source_id,
            kind=row.kind,
            reason=row.reason,
            at=row.occurred_at,
            wanted={pk: (place, Decimal(n)) for pk, (place, n) in row.wanted.items()},
        )


def adjust(establishment_id, warehouse, gaps, *, reason, **source) -> None:
    """Écarts d'inventaire : [(article verrouillé, quantité signée, remarque)]."""
    book = Book(
        establishment_id,
        Kind.COUNT,
        {
            "business_date": day_of(establishment_id),
            "created_by_id": current().user_id,
            **source,
        },
    )
    written = []
    for item, quantity, note in gaps:
        before = items.total(item)
        text = f"{reason} : {note}" if note else reason
        written.append(book.write(item, warehouse, quantity, reason=text[:300]))
        _warn(item, before)
    published.moved(written)

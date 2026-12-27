"""Recettes, coût matière et sorties de stock (EF-POS-06, EF-INV-08 et EF-INV-12 ; lot V-L10).

Le module Stock tient les quantités et les coûts ; ce module sait ce que contient un plat. Rien
n'est lu ni sorti tant que le Stock n'est pas actif. La vente publie un événement et n'attend
rien : le stock sort ensuite, et un échec se rejoue (décision V9).
"""

from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from django.db import transaction
from django.db.models import Prefetch

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, modules, parameters
from apps.socle.services import money, taxes

from ..models import (
    MenuItem,
    Option,
    OptionGroup,
    Order,
    OrderLine,
    RecipeLine,
    RecordStatus,
    Station,
)
from . import common
from .clock import today

ZERO = Decimal(0)
HUNDRED = Decimal(100)
SALE, LOSS, REFUND = "order_line", "cancellation", "refund"


def _stock():
    from apps.inventory.services import items, movements, units, warehouses

    return items, movements, units, warehouses


def _state(establishment_id):
    return modules.situation().state(UUID(str(establishment_id)), "inventory")


def readable(establishment_id) -> bool:
    return _state(establishment_id) in modules.LIVE


def _require(establishment_id) -> None:
    if _state(establishment_id) != modules.State.ACTIVE:
        raise Refused("Activez d'abord le module Stock ici.", code="STOCK_INACTIF")


def places(establishment_id) -> list:
    """Dépôts où un poste de préparation peut se servir."""
    return list(_stock()[3].active(establishment_id)) if readable(establishment_id) else []


def check_place(establishment_id, warehouse_id) -> None:
    if warehouse_id:
        _require(establishment_id)
        _stock()[3].known(establishment_id, warehouse_id)


# Écriture.


def _checked(establishment_id, rows, *, removal=False) -> list[dict]:
    items, _, units, _ = _stock()
    known = items.known(establishment_id, [row["stock_item_id"] for row in rows])
    if len(known) != len(rows):
        raise Refused("Un ingrédient est présent deux fois.", code="ARTICLE_EN_DOUBLE")
    result = []
    for row in rows:
        article = known[str(row["stock_item_id"])]
        if removal:
            result.append({"stock_item_id": article.pk, "quantity": None, "unit": ""})
            continue
        quantity, unit = row.get("quantity"), row.get("unit") or article.unit
        if not quantity or quantity <= 0:
            raise Refused(f"Indiquez la quantité de {article.name}.", code="QUANTITE_INVALIDE")
        if unit not in units.compatible(article.unit):
            raise Refused(
                f"{article.name} se compte en {units.label(article.unit)} : "
                f"« {units.label(unit) if unit in units.SCALES else unit} » ne se convertit pas.",
                code="UNITE_INVALIDE",
            )
        result.append({"stock_item_id": article.pk, "quantity": quantity, "unit": unit})
    return result


def _journal(rows) -> list[dict]:
    return [
        {
            "stock_item_id": str(row.stock_item_id),
            "quantity": str(row.quantity) if row.quantity is not None else None,
            "unit": row.unit,
        }
        for row in rows
    ]


def _replace(owner, rows, **link) -> None:
    before = _journal(owner.recipe.order_by("position"))
    owner.recipe.all().delete()
    for position, row in enumerate(rows):
        RecipeLine.objects.create(position=position, **link, **row)
    audit.record(
        "recipe.edit",
        owner,
        before={"lines": before},
        after={"lines": _journal(owner.recipe.order_by("position"))},
    )
    events.emit("menu.changed")


def set_item(item_id, *, expected_version, lines) -> None:
    """La liste reçue remplace la recette ; vide, l'article ne sort plus rien du stock."""
    with transaction.atomic():
        item = common.locked(MenuItem, item_id, expected_version)
        _require(item.establishment_id)
        if item.is_menu:
            raise Refused(
                "Un menu n'a pas de recette : ce sont ses plats qui en ont une.",
                code="RECETTE_IMPOSSIBLE",
            )
        rows = _checked(item.establishment_id, lines)
        item.version += 1
        item.save(update_fields=["version"])
        _replace(item, rows, item=item)


def set_option(option_id, *, expected_version, lines) -> None:
    """Ce qu'un choix ajoute au plat, ou l'ingrédient qu'un retrait enlève."""
    with transaction.atomic():
        option = Option.objects.select_related("group").get(pk=option_id)
        group = common.locked(OptionGroup, option.group_id, expected_version)
        _require(group.establishment_id)
        removal = group.kind == OptionGroup.Kind.REMOVAL
        rows = _checked(group.establishment_id, lines, removal=removal)
        group.version += 1
        group.save(update_fields=["version"])
        _replace(option, rows, option=option)


# Lecture : coût matière et marge.


def _cost(rows, articles) -> tuple[Decimal, bool]:
    """Coût d'une portion au coût moyen du jour, et s'il est complet."""
    units, total, complete = _stock()[2], ZERO, True
    for row in rows:
        article = articles.get(row.stock_item_id)
        if article is None or article.average_cost is None or row.quantity is None:
            complete = False
            continue
        total += units.convert(row.quantity, row.unit, article.unit) * article.average_cost
    return total, complete


def _net_price(item, place, currency, included, day) -> Decimal | None:
    """Prix de la carte hors taxes, comme sur une addition."""
    if not item.price:
        return None
    result = taxes.calculate(
        [taxes.Line(1, item.price, item.category.sales_family)],
        establishment_id=place,
        currency=currency,
        on_date=day,
        prices_include_tax=included,
    )
    return result["lines"][0]["total_ht"]


def _ordered():
    return Prefetch("recipe", RecipeLine.objects.order_by("position"))


def book(establishment_id) -> dict:
    """Toutes les recettes d'un établissement, avec leur coût du moment (EF-INV-12)."""
    place = Establishment.objects.get(pk=establishment_id)
    currency = place.main_currency
    if not readable(establishment_id):
        return {
            "active": False,
            "currency": currency,
            "stock_items": [],
            "items": [],
            "options": [],
        }
    items, _, units, _ = _stock()
    stock = list(items.rows(establishment_id))
    articles = {row.pk: row for row in stock}
    included = parameters.get("pos.prices_include_tax", establishment_id)
    day = today(establishment_id)
    rows = []
    dishes = MenuItem.objects.filter(
        establishment_id=establishment_id, status=RecordStatus.ACTIVE, is_menu=False
    )
    for item in dishes.select_related("category").prefetch_related(_ordered()).order_by("name"):
        lines = list(item.recipe.all())
        cost, complete = _cost(lines, articles)
        net = _net_price(item, establishment_id, currency, included, day)
        row = {
            "id": item.pk,
            "name": item.name,
            "category_name": item.category.name,
            "version": item.version,
            "lines": lines,
            "price_ht": net,
            "cost": None,
            "complete": complete,
            "margin": None,
            "ratio": None,
        }
        if lines:
            row["cost"] = money.quantize(cost, currency)
            if net and complete:
                row["margin"] = net - row["cost"]
                row["ratio"] = (cost * HUNDRED / net).quantize(Decimal("0.1"), ROUND_HALF_UP)
        rows.append(row)
    choices = Option.objects.filter(
        group__establishment_id=establishment_id,
        group__status=RecordStatus.ACTIVE,
        status=RecordStatus.ACTIVE,
    )
    options = []
    for option in (
        choices.select_related("group")
        .prefetch_related(_ordered())
        .order_by("group__name", "position")
    ):
        lines = list(option.recipe.all())
        cost, complete = _cost(lines, articles)
        removal = option.group.kind == OptionGroup.Kind.REMOVAL
        options.append(
            {
                "id": option.pk,
                "name": option.name,
                "group_name": option.group.name,
                "removal": removal,
                "version": option.group.version,
                "lines": lines,
                "cost": money.quantize(cost, currency) if lines and not removal else None,
                "complete": removal or complete,
            }
        )
    return {
        "active": True,
        "currency": currency,
        "stock_items": [
            {
                "id": row.pk,
                "code": row.code,
                "name": row.name,
                "unit": row.unit,
                "units": units.compatible(row.unit),
                "average_cost": row.average_cost,
                "active": row.status == "actif",
            }
            for row in stock
        ],
        "items": rows,
        "options": options,
    }


# Sorties de stock, à la livraison des événements du point de vente.


def _place(line):
    """Dépôt du poste qui a préparé ; sans poste, celui par défaut."""
    if line.ticket_id:
        return line.ticket.station.warehouse_id
    if not line.item.prepared:
        return None
    station = line.item.station or line.item.category.station
    return station.warehouse_id if station else None


def _contents(line) -> list:
    """Lignes de recette d'une portion, options et retraits compris."""
    options = list(line.options.all())
    rows = list(RecipeLine.objects.filter(item=line.item_id))
    extra = RecipeLine.objects.filter(option__in=[o.option_id for o in options])
    removed = {o.option_id for o in options if o.kind == OptionGroup.Kind.REMOVAL}
    without = {row.stock_item_id for row in extra if row.option_id in removed}
    # « Sans oignon » enlève l'oignon du plat, pas celui d'un supplément choisi exprès.
    rows = [row for row in rows if row.stock_item_id not in without]
    return rows + [row for row in extra if row.option_id not in removed and row.quantity]


def cost_of(line, quantity, currency) -> Decimal | None:
    """Coût matière de ces portions au coût moyen du jour ; None s'il n'est pas connu en entier.
    Une vente ne dépend jamais du stock : rien n'est refusé ici."""
    place = line.order.establishment_id
    if not readable(place):
        return None
    items, _, units, _ = _stock()
    rows = _contents(line)
    ids = {row.stock_item_id for row in rows}
    stock = {row.pk: row for row in items.rows(place).filter(pk__in=ids)}
    if not rows or any(
        row.stock_item_id not in stock
        or row.unit not in units.compatible(stock[row.stock_item_id].unit)
        for row in rows
    ):
        return None
    cost, complete = _cost(rows, stock)
    if not complete:
        return None
    main = Establishment.objects.get(pk=place).main_currency
    try:
        return money.convert(cost * Decimal(quantity), main, currency)["amount"]
    except Refused:
        return None  # Aucun taux saisi.


def ingredients(line, portions) -> dict:
    """{article de stock: (dépôt, quantité)} pour ces portions."""
    items, _, units, _ = _stock()
    rows = _contents(line)
    stock = {
        row.pk: row
        for row in items.rows(line.order.establishment_id).filter(
            pk__in={row.stock_item_id for row in rows}
        )
    }
    place, result = _place(line), {}
    for row in rows:
        article = stock.get(row.stock_item_id)
        if article is None or row.unit not in units.compatible(article.unit):
            continue  # Recette devenue illisible : rejouer n'y changerait rien.
        used = units.convert(row.quantity, row.unit, article.unit) * Decimal(portions)
        result[article.pk] = (place, result.get(article.pk, (place, ZERO))[1] + used)
    return result


def _lines():
    return OrderLine.objects.select_related(
        "order", "ticket__station", "item__station", "item__category__station"
    ).prefetch_related("options")


def _sold(line, at) -> None:
    """Ce que la ligne a finalement servi, y compris offert ou compris dans un séjour."""
    _stock()[1].settle(
        establishment_id=line.order.establishment_id,
        source_type=SALE,
        source_id=line.pk,
        wanted=ingredients(line, line.active_quantity),
        reason=f"Commande n° {line.order.number}",
        at=at,
    )


def _closed(event) -> None:
    order = Order.objects.get(pk=event.payload["order_id"])
    lines = _lines().filter(order=order).exclude(status=OrderLine.Status.ENTERED)
    for line in lines.order_by("pk"):
        _sold(line, event.occurred_at)


def _cancelled(event) -> None:
    movements = _stock()[1]
    line = _lines().get(pk=event.payload["line_id"])
    if event.payload["prepared"]:
        movements.settle(
            establishment_id=line.order.establishment_id,
            source_type=LOSS,
            source_id=event.pk,
            kind=movements.Kind.LOSS,
            wanted=ingredients(line, event.payload["quantity"]),
            reason=f"Annulation après préparation, commande n° {line.order.number}",
            at=event.occurred_at,
        )
    # Déjà sortie, puis rouverte par l'annulation d'une imputation : la ligne se réajuste.
    if movements.sourced(SALE, line.pk):
        _sold(line, event.occurred_at)


def _refunded(event) -> None:
    if not event.payload["restock"]:
        return
    wanted = {}
    for row in event.payload["items"]:
        if not row.get("order_line_id"):
            continue  # Publié avant ce lot.
        line = _lines().get(pk=row["order_line_id"])
        for pk, (place, quantity) in ingredients(line, row["quantity"]).items():
            first, total = wanted.get(pk, (place, ZERO))
            wanted[pk] = (first, total - quantity)
    movements = _stock()[1]
    movements.settle(
        establishment_id=event.payload["establishment_id"],
        source_type=REFUND,
        source_id=event.pk,
        wanted=wanted,
        reason="Remboursement avec retour en stock",
        at=event.occurred_at,
    )


FOLLOW = {
    "order.closed": _closed,
    "order_line.cancelled": _cancelled,
    "bill.refunded": _refunded,
}


def follow(event) -> None:
    """Lecteur « pos.stock ». Peut se rejouer : chaque source n'est réglée que de son écart."""
    if _state(event.payload["establishment_id"]) == modules.State.ACTIVE:
        FOLLOW[event.kind](event)


# Ce qui empêche le Stock d'archiver un article ou un dépôt.


def item_uses(article) -> list[str]:
    rows = RecipeLine.objects.filter(stock_item_id=article.pk).select_related("item", "option")
    dishes = [row.item for row in rows if row.item_id]
    choices = [
        row.option for row in rows if row.option_id and row.option.status == RecordStatus.ACTIVE
    ]
    owners = sorted([*dishes, *choices], key=str)
    return [f"dans la recette de {common.names(owners)}"] if owners else []


def place_uses(warehouse) -> list[str]:
    rows = Station.objects.filter(warehouse_id=warehouse.pk, status=RecordStatus.ACTIVE)
    return [f"dépôt du poste {common.names(rows.order_by('name'))}"] if rows else []

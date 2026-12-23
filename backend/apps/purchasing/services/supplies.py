"""Articles vendus par un fournisseur et prix convenus (spécifications, 3.3 à 3.5)."""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.inventory.models import StockStatus
from apps.inventory.services import items as stock_items
from apps.inventory.services import movements
from apps.socle.services import money

from ..models import ListStatus, Supplier, SupplierItem, SupplierPrice
from . import common, suppliers

FIELDS = {
    "reference",
    "purchase_unit",
    "factor",
    "minimum",
    "multiple",
    "lead_time_days",
    "is_weighed",
    "is_cold",
    "is_preferred",
}
FIGURES = ("minimum", "multiple")
ZERO, PRECISION = Decimal(0), Decimal("0.000001")
DAY = datetime.timedelta(days=1)
DUPLICATE = "Ce fournisseur vend déjà cet article."


def unit_uses(item) -> list[str]:
    """Un conditionnement se compte dans l'unité de stock : elle ne change plus sous lui."""
    sold = SupplierItem.objects.filter(stock_item=item).exists()
    return ["un fournisseur le vend"] if sold else []


# Prix.


def _alike(line, other) -> bool:
    """Même article et même conditionnement, dans deux établissements (prix du groupe)."""
    return (
        line.supplier_id == other.supplier_id
        and line.stock_item.code == other.stock_item.code
        and line.stock_item.unit == other.stock_item.unit
        and line.purchase_unit.casefold() == other.purchase_unit.casefold()
        and line.factor == other.factor
    )


def running(price, on) -> bool:
    return price.starts_on <= on and (price.ends_on is None or price.ends_on >= on)


def best(line, quantity, on, currency=None) -> SupplierPrice | None:
    """Celui de l'établissement, sinon celui du groupe ; au plus haut palier atteint (3.4)."""
    found = [
        price
        for price in line.known_prices
        if running(price, on)
        and price.from_quantity <= quantity
        and (currency is None or price.currency == currency)
    ]
    return max(found, key=lambda p: (not p.everywhere, p.from_quantity), default=None)


def attach(lines) -> list:
    """Donne à chaque ligne ses prix : les siens, et ceux que le groupe partage."""
    lines = list(lines)
    prices = (
        SupplierPrice.objects.filter(supply__supplier_id__in={line.supplier_id for line in lines})
        .select_related("supply__stock_item")
        .order_by("-starts_on", "from_quantity", "pk")
    )
    by_line, shared = {}, []
    for price in prices:
        if price.everywhere:
            shared.append(price)
        else:
            by_line.setdefault(price.supply_id, []).append(price)
    for line in lines:
        line.known_prices = [
            *by_line.get(line.pk, []),
            *(price for price in shared if _alike(line, price.supply)),
        ]
    return lines


def rows(establishment_id, *, supplier_id=None, archived=False):
    found = SupplierItem.objects.filter(
        stock_item__establishment_id=establishment_id
    ).select_related("supplier", "stock_item")
    if supplier_id:
        found = found.filter(supplier_id=supplier_id)
    if not archived:
        found = found.filter(
            status=ListStatus.ACTIVE,
            stock_item__status=StockStatus.ACTIVE,
            supplier__status__in=(Supplier.Status.ACTIVE, Supplier.Status.BLOCKED),
        )
    return attach(found.order_by("stock_item__name", "supplier__name", "pk"))


def get(line_id) -> SupplierItem:
    return attach(SupplierItem.objects.select_related("supplier", "stock_item").filter(pk=line_id))[
        0
    ]


def _locked_line(line_id, expected_version=None) -> SupplierItem:
    # Le fournisseur d'abord : deux prix du groupe ne s'écrivent pas en même temps.
    supplier_id = SupplierItem.objects.values_list("supplier_id", flat=True).get(pk=line_id)
    common.locked(Supplier, supplier_id)
    return common.locked(SupplierItem, line_id, expected_version)


def _period(price) -> dict:
    return {
        "price": f"{price.price:f}",
        "currency": price.currency,
        "from_quantity": f"{price.from_quantity:f}",
        "starts_on": str(price.starts_on),
        "ends_on": str(price.ends_on) if price.ends_on else None,
        "everywhere": price.everywhere,
    }


def add_price(
    line_id, *, price, currency, starts_on, ends_on=None, from_quantity=ZERO, everywhere=False
) -> SupplierItem:
    """Un prix sans fin en vigueur s'arrête la veille ; tout autre chevauchement est refusé
    (RG-FOU-04). Aucune commande passée ne change (RG-FOU-05)."""
    if price <= 0 or from_quantity < 0:
        raise Refused("Un prix est plus grand que zéro.", code="PRIX_INVALIDE")
    if ends_on and ends_on < starts_on:
        raise Refused("La période est inversée.", code="PERIODE_INVALIDE")
    currency = money.currency(currency).code
    with transaction.atomic():
        line = _locked_line(line_id)
        suppliers.available(line.stock_item.establishment_id, line.supplier_id)
        if line.status != ListStatus.ACTIVE:
            raise Refused("Cet article est archivé chez ce fournisseur.", code="ARTICLE_INCONNU")
        same = SupplierPrice.objects.filter(
            currency=currency, from_quantity=from_quantity, everywhere=everywhere
        ).select_related("supply__stock_item")
        if everywhere:
            same = [
                row
                for row in same.filter(supply__supplier_id=line.supplier_id)
                if _alike(line, row.supply)
            ]
        else:
            same = same.filter(supply=line)
        for row in same:
            if row.ends_on is None and row.starts_on < starts_on:
                before = _period(row)
                row.ends_on = starts_on - DAY
                row.save()
                audit.record("supplier_price.end", row, before=before, after=_period(row))
            elif (ends_on is None or row.starts_on <= ends_on) and (
                row.ends_on is None or row.ends_on >= starts_on
            ):
                raise Refused(
                    f"Un prix existe déjà à partir du {row.starts_on:%d/%m/%Y} pour cette "
                    "quantité.",
                    code="PRIX_CHEVAUCHANT",
                )
        try:
            with transaction.atomic():
                row = SupplierPrice.objects.create(
                    supply=line,
                    price=price,
                    currency=currency,
                    from_quantity=from_quantity,
                    starts_on=starts_on,
                    ends_on=ends_on,
                    everywhere=everywhere,
                )
        except IntegrityError:
            raise Refused(
                "Un prix existe déjà pour cette période.", code="PRIX_CHEVAUCHANT"
            ) from None
        audit.record("supplier_price.create", row, after=_period(row))
        common.changed()
    return get(line_id)


def end_price(price_id, *, on) -> SupplierItem:
    """Dernier jour d'un prix. Un prix pas encore commencé disparaît s'il s'arrête avant."""
    with transaction.atomic():
        line_id = SupplierPrice.objects.values_list("supply_id", flat=True).get(pk=price_id)
        line = _locked_line(line_id)
        row = SupplierPrice.objects.select_for_update().get(pk=price_id)
        before = _period(row)
        today = movements.day_of(line.stock_item.establishment_id)
        if on < row.starts_on and row.starts_on > today:
            audit.record("supplier_price.end", row, before=before, after=None)
            row.delete()
        elif on < row.starts_on or (row.ends_on and on > row.ends_on):
            raise Refused(
                "Choisissez un jour compris dans la période du prix.", code="PERIODE_INVALIDE"
            )
        else:
            row.ends_on = on
            row.save()
            audit.record("supplier_price.end", row, before=before, after=_period(row))
        common.changed()
    return get(line_id)


# Articles.


def _clean(values) -> dict:
    for field in ("reference", "purchase_unit"):
        if field in values:
            values[field] = values[field].strip()
    if "purchase_unit" in values and not values["purchase_unit"]:
        values["factor"] = Decimal(1)
    if values.get("purchase_unit") and not (values.get("factor") or 0) > 0:
        raise Refused(
            "Indiquez combien d'unités de stock contient l'unité d'achat.",
            code="CONVERSION_INVALIDE",
        )
    if any(values.get(field) is not None and values[field] <= 0 for field in FIGURES):
        raise Refused("Une quantité est plus grande que zéro.", code="QUANTITE_INVALIDE")
    return values


def _prefer(line) -> None:
    """Un seul fournisseur préféré par article."""
    SupplierItem.objects.filter(stock_item_id=line.stock_item_id, is_preferred=True).exclude(
        pk=line.pk
    ).update(is_preferred=False)


def create(*, establishment_id, supplier_id, stock_item_id, **values) -> SupplierItem:
    """Sans conditionnement indiqué, celui de la fiche de stock (adaptation D2)."""
    with transaction.atomic():
        suppliers.available(establishment_id, supplier_id)
        item = stock_items.known(establishment_id, [stock_item_id])[str(stock_item_id)]
        if "purchase_unit" not in values and item.purchase_unit:
            values.update(purchase_unit=item.purchase_unit, factor=item.purchase_factor)
        line = SupplierItem(supplier_id=supplier_id, stock_item=item, **_clean(values))
        if line.is_preferred:
            _prefer(line)
        common.save(line, DUPLICATE)
        audit.record(
            "supplier_item.create",
            line,
            after={"supplier": str(supplier_id), "item": item.code, "factor": f"{line.factor:f}"},
        )
        common.changed()
    return get(line.pk)


def update(line_id, *, expected_version, **changes) -> SupplierItem:
    unknown = set(changes) - FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        line = _locked_line(line_id, expected_version)
        if line.status != ListStatus.ACTIVE:
            raise Refused("Cet article est archivé chez ce fournisseur.", code="ARTICLE_INCONNU")
        if {"purchase_unit", "factor"} & set(changes):
            changes = {"purchase_unit": line.purchase_unit, "factor": line.factor, **changes}
        changes = _clean(changes)
        repacked = any(
            changes.get(field, getattr(line, field)) != getattr(line, field)
            for field in ("purchase_unit", "factor")
        )
        today = movements.day_of(line.stock_item.establishment_id)
        if repacked and any(p.ends_on is None or p.ends_on >= today for p in line.prices.all()):
            raise Refused(
                "Un prix convenu porte sur ce conditionnement : arrêtez-le d'abord.",
                code="CONVERSION_UTILISEE",
            )
        if changes.get("is_preferred"):
            suppliers.available(line.stock_item.establishment_id, line.supplier_id)
            _prefer(line)
        common.apply(line, changes, action="supplier_item.edit", duplicate=DUPLICATE)
    return get(line_id)


def set_archived(line_id, archived: bool) -> SupplierItem:
    with transaction.atomic():
        line = _locked_line(line_id)
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        if line.status != status:
            changes = {"status": status}
            if archived:
                changes["is_preferred"] = False
            action = "supplier_item.archive" if archived else "supplier_item.reactivate"
            common.apply(line, changes, action=action)
    return get(line_id)


def per_stock_unit(line, price) -> Decimal:
    """Prix ramené à l'unité de stock : la seule comparaison juste entre deux fournisseurs."""
    return (price.price / line.factor).quantize(PRECISION)


def plain(value) -> str:
    """1.500000 → 1.5 : le même nombre, sans zéros inutiles."""
    text = f"{Decimal(value):f}"
    return text.rstrip("0").rstrip(".") if "." in text else text

"""Articles tenus en stock (EF-INV-01) et ce qu'il en reste (EF-INV-04)."""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.core.errors_identity import Refused
from apps.core.services import audit, events

from ..models import StockCount, StockCountLine, StockItem, StockLevel, StockStatus
from . import batches, common

FIELDS = {
    "name",
    "family",
    "unit",
    "purchase_unit",
    "purchase_factor",
    "alert_threshold",
    "tracks_expiry",
    "expiry_alert_days",
}
ZERO = Decimal(0)
# Un module qui utilise des articles dit ici ce qui empêche d'en archiver un ou d'en changer
# l'unité : fonction(article) -> liste de textes.
USES = []
# Même forme, mais n'empêche que de changer l'unité : l'article s'archive quand même.
UNIT_USES = []


def _duplicate(code) -> str:
    return f"L'article {code} existe déjà."


def _clean(values) -> dict:
    for field in ("name", "family", "purchase_unit"):
        if field in values:
            values[field] = values[field].strip()
    if "purchase_unit" in values and not values["purchase_unit"]:
        values["purchase_factor"] = None
    if values.get("purchase_unit") and not (values.get("purchase_factor") or 0) > 0:
        raise Refused(
            "Indiquez combien d'unités de stock contient l'unité d'achat.",
            code="CONVERSION_INVALIDE",
        )
    if (values.get("alert_threshold") or 0) < 0:
        raise Refused("Le seuil d'alerte n'est pas négatif.", code="QUANTITE_INVALIDE")
    if values.get("tracks_expiry") is False:
        values["expiry_alert_days"] = None
    return values


def rows(establishment_id):
    return (
        StockItem.objects.filter(establishment_id=establishment_id)
        .annotate(total=Sum("levels__quantity", default=ZERO))
        .prefetch_related("levels__warehouse")
        .order_by("name")
    )


def get(item_id) -> StockItem:
    return rows(StockItem.objects.values_list("establishment_id", flat=True).get(pk=item_id)).get(
        pk=item_id
    )


def total(item) -> Decimal:
    return StockLevel.objects.filter(item=item).aggregate(n=Sum("quantity", default=ZERO))["n"]


def is_low(item, quantity) -> bool:
    return item.alert_threshold is not None and quantity <= item.alert_threshold


def known(establishment_id, ids) -> dict:
    """{identifiant: article} ; refuse un article inconnu, archivé ou d'un autre établissement."""
    ids = {str(pk) for pk in ids}
    found = StockItem.objects.filter(
        pk__in=ids, establishment_id=establishment_id, status=StockStatus.ACTIVE
    )
    result = {str(row.pk): row for row in found}
    if len(result) != len(ids):
        raise Refused("Article de stock inconnu ou archivé.", code="ARTICLE_INCONNU")
    return result


def create(*, establishment_id, code, **values) -> StockItem:
    with transaction.atomic():
        item = StockItem(
            establishment_id=establishment_id, code=code.strip().upper(), **_clean(values)
        )
        common.save(item, _duplicate(item.code))
        audit.record(
            "stock_item.create",
            item,
            after={"code": item.code, "name": item.name, "unit": item.unit},
        )
        events.emit("stock.changed")
    return get(item.pk)


def _uses(item) -> list[str]:
    found = [text for uses in USES for text in uses(item)]
    counting = StockCountLine.objects.filter(item=item, count__status__in=StockCount.ONGOING)
    return [*found, "un inventaire en cours le compte"] if counting.exists() else found


def update(item_id, *, expected_version, **changes) -> StockItem:
    """Le code ne change pas. L'unité non plus dès qu'une quantité ou une recette s'y réfère."""
    unknown = set(changes) - FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        item = common.locked(StockItem, item_id, expected_version)
        # Les deux champs vont ensemble, même si un seul change.
        if {"purchase_unit", "purchase_factor"} & set(changes):
            changes = {
                "purchase_unit": item.purchase_unit,
                "purchase_factor": item.purchase_factor,
                **changes,
            }
        if changes.get("unit", item.unit) != item.unit:
            if item.movements.exists() or _uses(item) or any(uses(item) for uses in UNIT_USES):
                raise Refused(
                    "L'unité ne change plus : l'article a des mouvements, une recette, un "
                    "fournisseur ou un inventaire en cours.",
                    code="UNITE_UTILISEE",
                )
        if item.tracks_expiry and changes.get("tracks_expiry") is False:
            batches.forget(item)
        common.apply(
            item, _clean(changes), action="stock_item.edit", duplicate=_duplicate(item.code)
        )
    return get(item.pk)


def set_archived(item_id, archived: bool) -> StockItem:
    """Jamais supprimé (RG-INV-03)."""
    with transaction.atomic():
        item = StockItem.objects.select_for_update().get(pk=item_id)
        status = StockStatus.ARCHIVED if archived else StockStatus.ACTIVE
        if item.status != status:
            found = _uses(item) if archived else []
            if archived and item.levels.exclude(quantity=0).exists():
                found.insert(0, "il en reste en stock")
            if found:
                raise Refused(
                    f"Archivage impossible : {' ; '.join(found)}.", code="ELEMENT_UTILISE"
                )
            action = "stock_item.archive" if archived else "stock_item.reactivate"
            common.apply(item, {"status": status}, action=action, duplicate=_duplicate(item.code))
    return get(item.pk)

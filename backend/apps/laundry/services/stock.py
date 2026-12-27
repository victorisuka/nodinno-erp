"""Le Stock vu de la blanchisserie : linge neuf et produits de lavage (6.1, 6.5).

Le module est facultatif : arrêté, le linge entre à la main et les produits se notent seulement.
"""

from decimal import Decimal

from apps.core.errors_identity import Refused

from . import common

INVENTORY = "inventory"
LINEN, PRODUCT = "linen_movement", "laundry_product"
PIECE = "piece"
# Unités d'une dose, celles du Stock.
UNITS = ("kg", "g", "l", "cl", "ml", PIECE)


def active(establishment_id) -> bool:
    return common.active(establishment_id, INVENTORY)


def choices(establishment_id) -> list[dict]:
    """Articles actifs, avec ce que tient chaque dépôt ; sans aucun coût."""
    if not active(establishment_id):
        return []
    from apps.inventory.services import items, units

    return [
        {
            "id": item.pk,
            "name": item.name,
            "unit": item.unit,
            "units": units.compatible(item.unit),
            "places": [
                {
                    "warehouse_id": level.warehouse_id,
                    "name": level.warehouse.name,
                    "quantity": units.plain(level.quantity),
                }
                for level in sorted(item.levels.all(), key=lambda row: row.warehouse.name)
                if level.warehouse.status == "actif" and level.quantity > 0
            ],
        }
        for item in items.rows(establishment_id).filter(status="actif")
    ]


def item(establishment_id, item_id):
    """Article actif de cet établissement."""
    from apps.inventory.services import items

    return items.known(establishment_id, [item_id])[str(item_id)]


def linkable(establishment_id, item_id):
    """Le linge se compte à la pièce : son article aussi."""
    found = item(establishment_id, item_id)
    if found.unit != PIECE:
        raise Refused(
            f"« {found.name} » ne se compte pas à la pièce dans le Stock.", code="UNITE_INVALIDE"
        )
    return found


def issue(
    establishment_id, *, source_type, source_id, item_id, warehouse_id, quantity, reason, unit=None
):
    """Sort du stock, une seule fois par source. `unit` : celle de la quantité donnée."""
    if warehouse_id is None:
        raise Refused("Choisissez le dépôt d'où sort l'article.", code="DEPOT_OBLIGATOIRE")
    from apps.inventory.services import movements, units

    if unit is not None:
        quantity = units.convert(quantity, unit, item(establishment_id, item_id).unit)
    return movements.issue(
        establishment_id=establishment_id,
        source_type=source_type,
        source_id=source_id,
        item_id=item_id,
        warehouse_id=warehouse_id,
        quantity=Decimal(quantity),
        reason=reason,
    )


def give_back(establishment_id, *, source_type, source_id, quantity, reason) -> None:
    if not active(establishment_id):
        raise Refused(
            "Le module Stock est arrêté : ce linge ne peut pas y revenir.", code="STOCK_INACTIF"
        )
    from apps.inventory.services import movements

    movements.give_back(
        establishment_id=establishment_id,
        source_type=source_type,
        source_id=source_id,
        quantity=Decimal(quantity),
        reason=reason,
    )

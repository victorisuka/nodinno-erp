"""Dépôts d'un établissement (EF-INV-02)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, events

from ..models import StockCount, StockStatus, Warehouse
from . import common

DEFAULT = "Réserve"
DUPLICATE = "Un dépôt actif porte déjà ce nom."
# Un module qui se sert dans un dépôt dit ici ce qui empêche de l'archiver :
# fonction(dépôt) -> liste de textes. Le stock n'importe aucun autre module.
USES = []


def defaults(establishment_id) -> None:
    """Un dépôt de départ, à l'activation du module ; rejouable."""
    if not Warehouse.objects.filter(establishment_id=establishment_id).exists():
        Warehouse.objects.create(establishment_id=establishment_id, name=DEFAULT, is_default=True)


def discard(establishment_id) -> None:
    """Un brouillon supprimé n'a que le dépôt de `defaults` : aucune route ne l'ouvre."""
    Warehouse.objects.filter(establishment_id=establishment_id).delete()


def active(establishment_id):
    return Warehouse.objects.filter(
        establishment_id=establishment_id, status=StockStatus.ACTIVE
    ).order_by("name")


def known(establishment_id, pk) -> Warehouse:
    found = active(establishment_id).filter(pk=pk).first()
    if found is None:
        raise Refused("Dépôt inconnu ou archivé.", code="DEPOT_INCONNU")
    return found


def serving(establishment_id, pk=None) -> Warehouse:
    """Dépôt demandé s'il sert encore, sinon celui par défaut : une vente ne se refuse pas."""
    rows = active(establishment_id)
    found = rows.filter(pk=pk).first() if pk else None
    if found is None:
        defaults(establishment_id)  # Module activé avant l'existence des dépôts.
        found = rows.get(is_default=True)
    return found


def create(*, establishment_id, name, location="") -> Warehouse:
    with transaction.atomic():
        row = Warehouse(
            establishment_id=establishment_id,
            name=name.strip(),
            location=location.strip(),
            is_default=not Warehouse.objects.filter(
                establishment_id=establishment_id, is_default=True
            ).exists(),
        )
        common.save(row, DUPLICATE)
        audit.record("warehouse.create", row, after={"name": row.name})
        events.emit("stock.changed")
    return row


def update(warehouse_id, *, expected_version, is_default=False, **changes) -> Warehouse:
    """`is_default` : ce dépôt remplace celui par défaut. On ne le retire pas, on en choisit un
    autre : il en faut toujours un."""
    with transaction.atomic():
        row = common.locked(Warehouse, warehouse_id, expected_version)
        changes = {
            field: changes[field].strip() for field in ("name", "location") if field in changes
        }
        if is_default and not row.is_default:
            if row.status != StockStatus.ACTIVE:
                raise Refused("Ce dépôt est archivé.", code="DEPOT_INCONNU")
            others = Warehouse.objects.filter(establishment_id=row.establishment_id)
            others.filter(is_default=True).update(is_default=False)
            changes["is_default"] = True
        common.apply(row, changes, action="warehouse.edit", duplicate=DUPLICATE)
    return row


def _in_use(row) -> list[str]:
    found = ["c'est le dépôt par défaut"] if row.is_default else []
    if row.levels.exclude(quantity=0).exists():
        found.append("il contient encore des articles")
    if row.counts.filter(status__in=StockCount.ONGOING).exists():
        found.append("un inventaire y est en cours")
    for uses in USES:
        found += uses(row)
    return found


def set_archived(warehouse_id, archived: bool) -> Warehouse:
    with transaction.atomic():
        row = Warehouse.objects.select_for_update().get(pk=warehouse_id)
        status = StockStatus.ARCHIVED if archived else StockStatus.ACTIVE
        if row.status == status:
            return row
        found = _in_use(row) if archived else []
        if found:
            raise Refused(f"Archivage impossible : {' ; '.join(found)}.", code="ELEMENT_UTILISE")
        action = "warehouse.archive" if archived else "warehouse.reactivate"
        common.apply(row, {"status": status}, action=action, duplicate=DUPLICATE)
    return row

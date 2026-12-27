"""Programmes de lavage et produits consommés (EF-LAU-04, 6.5)."""

from decimal import Decimal
from uuid import uuid4

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.services import money

from ..models import BatchProduct, DoseBasis, ListStatus, Program, ProgramProduct
from . import common, stock

DUPLICATE = "Un programme actif porte déjà ce nom."
PRECISION = Decimal("0.0001")


def _write(program, rows) -> None:
    """`rows` : [{item_id, name, unit, dose}]. Sans article, le produit porte son nom."""
    kept = {row.item_ref: row for row in program.products.all() if row.item_ref}
    program.products.all().delete()
    seen = set()
    for position, row in enumerate(rows, start=1):
        ref, name, unit = row.get("item_id"), common.text(row.get("name")), row["unit"]
        if ref is not None:
            if stock.active(program.establishment_id):
                name = _checked(program.establishment_id, ref, unit)
            elif ref in kept:  # Stock arrêté depuis : le programme garde son produit.
                name, unit = kept[ref].name, kept[ref].unit
            else:
                raise Refused("Le module Stock n'est pas actif ici.", code="STOCK_INACTIF")
        name = common.needed(name, "Nommez le produit.", "NOM_OBLIGATOIRE")
        if (ref or name.lower()) in seen:
            raise Refused(f"« {name} » est présent deux fois.", code="ELEMENT_EN_DOUBLE")
        seen.add(ref or name.lower())
        ProgramProduct.objects.create(
            program=program, position=position, item_ref=ref, name=name, unit=unit, dose=row["dose"]
        )


def _checked(establishment_id, item_id, unit) -> str:
    from apps.inventory.services import units

    item = stock.item(establishment_id, item_id)
    if unit not in units.compatible(item.unit):
        raise Refused(
            f"« {item.name} » ne se compte pas en « {units.label(unit)} ».", code="UNITE_INVALIDE"
        )
    return item.name


def _trace(program) -> list[str]:
    return [f"{p.name} : {p.dose:f} {p.unit}" for p in program.products.order_by("position")]


def create(establishment_id, *, name, basis, products) -> Program:
    with transaction.atomic():
        row = Program(
            establishment_id=establishment_id,
            name=common.needed(name, "Donnez un nom au programme.", "NOM_OBLIGATOIRE"),
            basis=basis,
        )
        common.save(row, DUPLICATE)
        _write(row, products)
        audit.record(
            "laundry_program.create",
            row,
            after={"name": row.name, "basis": basis, "products": _trace(row)},
        )
        common.changed()
    return row


def update(program_id, *, expected_version, name, basis, products) -> Program:
    """Les lots déjà clos gardent leurs quantités."""
    with transaction.atomic():
        row = common.locked(Program, program_id, expected_version)
        before = _trace(row)
        _write(row, products)
        after = _trace(row)
        if before != after:
            audit.record(
                "laundry_program.products",
                row,
                before={"products": before},
                after={"products": after},
            )
        name = common.needed(name, "Donnez un nom au programme.", "NOM_OBLIGATOIRE")
        common.apply(
            row, {"name": name, "basis": basis}, action="laundry_program.edit", duplicate=DUPLICATE
        )
    return row


def set_archived(program_id, *, expected_version, archived) -> Program:
    with transaction.atomic():
        row = common.locked(Program, program_id, expected_version)
        common.apply(
            row,
            {"status": ListStatus.ARCHIVED if archived else ListStatus.ACTIVE},
            action="laundry_program.archive" if archived else "laundry_program.reactivate",
            duplicate=DUPLICATE,
        )
    return row


def consume(batch, program_id, *, cycles=None, warehouse_id=None, products=()) -> None:
    """À la clôture : la dose prévue, la quantité vraiment versée, et sa sortie du stock.

    `products` : [{product_id, used}] ; un produit non cité a reçu sa dose prévue. Le lot est
    verrouillé et sera enregistré par l'appelant."""
    if batch.provider_name:
        raise Refused(
            "Ce lot a été lavé par un prestataire : ses produits ne viennent pas de l'hôtel.",
            code="PROGRAMME_INTERNE",
        )
    here = batch.establishment_id
    program = common.known(Program, here, program_id, "Programme")
    if program.basis == DoseBasis.KILO:
        cycles, base = None, batch.weight
        if base is None:
            raise Refused(
                f"« {program} » se dose au kilo : indiquez le poids du lot.",
                code="POIDS_OBLIGATOIRE",
            )
    else:
        base = cycles
        if not base:
            raise Refused("Indiquez le nombre de cycles.", code="CYCLES_OBLIGATOIRES")
    rows = list(program.products.order_by("position"))
    real = {row["product_id"]: row["used"] for row in products}
    if set(real) - {row.pk for row in rows}:
        raise Refused(
            "Les produits de ce programme ont changé. Rechargez la page.", code="ELEMENT_INCONNU"
        )
    batch.program, batch.program_name, batch.cycles = program, program.name, cycles
    in_stock = stock.active(here)
    currency = batch.establishment.main_currency
    for row in rows:
        planned = (row.dose * base).quantize(PRECISION)
        used = real.get(row.pk, planned)
        line = BatchProduct(
            id=uuid4(),
            batch=batch,
            position=row.position,
            item_ref=row.item_ref,
            name=row.name,
            unit=row.unit,
            planned=planned,
            used=used,
        )
        if row.item_ref and in_stock and used:
            moved = stock.issue(
                here,
                source_type=stock.PRODUCT,
                source_id=line.pk,
                item_id=row.item_ref,
                warehouse_id=warehouse_id,
                quantity=used,
                unit=row.unit,
                reason=f"Lavage, lot {batch.number}",
            )
            line.warehouse_name = moved.warehouse.name
            if moved.unit_cost is not None:
                line.cost = money.quantize(-moved.quantity * moved.unit_cost, currency)
        line.save()

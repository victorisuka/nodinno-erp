"""Contrats d'entretien : prestataire, équipements couverts, montant et échéance (EF-MNT-07)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import approvals, audit, files, uploads

from ..models import Contract, ContractEquipment, Equipment, ListStatus
from . import common, equipment


def of_place(establishment_id):
    return Contract.objects.filter(establishment_id=establishment_id)


def _clean(establishment_id, values, row=None) -> dict:
    starts_on, ends_on = values["starts_on"], values.get("ends_on")
    if ends_on and ends_on < starts_on:
        raise Refused("Le contrat finit avant de commencer.", code="DATES_INVALIDES")
    clean = {
        "name": common.needed(values.get("name"), "Donnez un nom au contrat.", "NOM_OBLIGATOIRE"),
        "reference": common.text(values.get("reference")),
        "contact": common.text(values.get("contact")),
        "note": common.text(values.get("note")),
        "starts_on": starts_on,
        "ends_on": ends_on,
        "tacit_renewal": bool(ends_on and values.get("tacit_renewal")),
        "visits_per_year": values.get("visits_per_year"),
        "response_hours": values.get("response_hours"),
    }
    supplier_id = values.get("supplier_id")
    # Une référence déjà enregistrée reste, même si la fiche a disparu de la liste.
    if row is None or supplier_id is None or row.supplier_ref != supplier_id:
        ref, name = equipment.supplier(establishment_id, supplier_id, values.get("supplier_name"))
        clean["supplier_ref"] = ref
        clean["supplier_name"] = common.needed(
            name, "Nommez le prestataire.", "FOURNISSEUR_INCONNU"
        )[:150]
    amount = values.get("amount")
    if amount is None:
        clean["amount"], clean["currency"] = None, ""
    else:
        from apps.socle.services import money

        code = (row.currency if row else "") or approvals.currency_of(establishment_id)
        clean["amount"], clean["currency"] = money.quantize(amount, code), code
    return clean


def _cover(row, equipment_ids) -> None:
    wanted = set(equipment_ids or ())
    present = set(row.covered.values_list("equipment_id", flat=True))
    new = wanted - present
    for item_id in new:
        equipment.usable(row.establishment_id, item_id)
    if wanted == present:
        return
    row.covered.exclude(equipment_id__in=wanted).delete()
    for item_id in new:
        ContractEquipment.objects.create(contract=row, equipment_id=item_id)
    audit.record(
        "maintenance_contract.cover",
        row,
        before={"equipment": sorted(map(str, present))},
        after={"equipment": sorted(map(str, wanted))},
    )


def create(establishment_id, *, equipment_ids=(), **values) -> Contract:
    with transaction.atomic():
        row = Contract.objects.create(
            establishment_id=establishment_id, **_clean(establishment_id, values)
        )
        audit.record(
            "maintenance_contract.create",
            row,
            after={"name": row.name, "supplier": row.supplier_name},
        )
        _cover(row, equipment_ids)
        common.changed()
    return row


def update(contract_id, *, expected_version, equipment_ids=(), **values) -> Contract:
    """Renouveler, c'est écrire la nouvelle date de fin : Nodinno ne le fait pas à votre place."""
    with transaction.atomic():
        row = common.locked(Contract, contract_id, expected_version)
        common.apply(
            row, _clean(row.establishment_id, values, row), action="maintenance_contract.edit"
        )
        _cover(row, equipment_ids)
    return row


def archive(contract_id, *, expected_version, archived) -> Contract:
    with transaction.atomic():
        row = common.locked(Contract, contract_id, expected_version)
        if archived and row.plans.filter(status=ListStatus.ACTIVE).exists():
            raise Refused(
                "Un plan d'entretien confie son travail à ce contrat : changez-le d'abord.",
                code="ELEMENT_UTILISE",
            )
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(row, {"status": status}, action="maintenance_contract.status")
    return row


def attach(contract_id, content) -> Contract:
    """Contrat signé, en PDF ou en photo ; le nouveau remplace l'ancien."""
    body, content_type, extension = uploads.checked(content)
    with transaction.atomic():
        row = common.locked(Contract, contract_id)
        old = row.file
        row.file = files.store(body, name=f"contrat.{extension}", content_type=content_type)
        row.version += 1
        row.save()
        if old:
            files.remove(old)
        audit.record("maintenance_contract.file", row, after={"file": row.file.name})
        common.changed()
    return row


def covering(item: Equipment) -> list[Contract]:
    """Contrats en cours sur cet équipement."""
    today = common.today(item.establishment_id)
    rows = Contract.objects.filter(
        covered__equipment=item, status=ListStatus.ACTIVE, starts_on__lte=today
    )
    return [row for row in rows.order_by("name") if row.ends_on is None or row.ends_on >= today]

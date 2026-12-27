"""Facture du prestataire de lavage, rapprochée de ses lots clos (6.3).

La facture naît et se paie dans les Achats. Ici, on lui compare ce que ses lots devaient coûter au
prix convenu ; un écart se voit, il ne bloque rien.
"""

from collections import defaultdict
from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit

from ..models import Batch
from . import batches, common

BILL = "laundry_batch.bill"


def _need_purchasing(establishment_id):
    if not common.active(establishment_id, "purchasing"):
        raise Refused("Le module Achats n'est pas actif ici.", code="ACHATS_INACTIF")
    from apps.purchasing.services import charges

    return charges


def _closed(establishment_id):
    return Batch.objects.filter(
        establishment_id=establishment_id, status=Batch.Status.CLOSED, provider_ref__isnull=False
    )


def providers(establishment_id) -> list[dict]:
    """Prestataires qui ont des lots clos, avec ce qui attend une facture."""
    found = {}
    rows = _closed(establishment_id).order_by("closed_at")
    for ref, name, invoice in rows.values_list("provider_ref", "provider_name", "invoice_ref"):
        row = found.setdefault(ref, {"id": ref, "waiting": 0})
        row["name"] = name
        row["waiting"] += invoice is None
    return sorted(found.values(), key=lambda r: r["name"].lower())


def of(establishment_id, provider_id) -> dict:
    """Lots à facturer d'un prestataire, et ses factures avec les lots déjà rapprochés."""
    charges = _need_purchasing(establishment_id)
    currency = Establishment.objects.get(pk=establishment_id).main_currency
    rows = _closed(establishment_id).filter(provider_ref=provider_id)
    rows = rows.prefetch_related("lines").order_by("closed_at", "number")
    waiting, taken = [], defaultdict(list)
    for batch in rows:
        item = {
            "id": batch.pk,
            "number": batch.number,
            "sent_at": batch.sent_at,
            "pieces": sum(line.sent for line in batch.lines.all()),
            "weight": batch.weight,
            "expected": batches.expected_cost(batch, currency),
        }
        if batch.invoice_ref is None:
            waiting.append(item)
        else:
            taken[batch.invoice_ref].append(item)
    invoices = charges.listing(establishment_id, supplier_id=provider_id)
    for invoice in invoices:
        invoice["batches"] = taken[invoice["id"]]
        costs = [item["expected"] for item in invoice["batches"]]
        known = bool(costs) and None not in costs
        invoice["expected"] = sum(costs, Decimal(0)) if known else None
        invoice["gap"] = invoice["amount"] - invoice["expected"] if known else None
    return {"batches": waiting, "invoices": invoices, "currency": currency}


def match(establishment_id, *, invoice_id, batch_ids) -> None:
    """Une facture couvre plusieurs lots ; un lot n'est que sur une facture."""
    charges = _need_purchasing(establishment_id)
    wanted = set(batch_ids)
    with transaction.atomic():
        rows = _closed(establishment_id).filter(pk__in=wanted).select_for_update().order_by("pk")
        found = list(rows)
        if not wanted or len(found) != len(wanted):
            raise Refused("Choisissez des lots clos de ce prestataire.", code="LOT_INCONNU")
        for batch in found:
            if batch.invoice_ref is not None:
                raise Refused(
                    f"Le lot {batch} est déjà sur {batch.invoice_label}.", code="LOT_DEJA_FACTURE"
                )
            invoice = charges.locked(establishment_id, invoice_id, supplier_id=batch.provider_ref)
            if invoice is None:
                raise Refused(
                    f"Aucune facture bonne à payer de « {batch.provider_name} » ne correspond.",
                    code="FACTURE_INCONNUE",
                )
            batch.invoice_ref = invoice_id
            batch.invoice_label = f"{invoice['supplier']}, facture {invoice['number']}"[:200]
            batch.version += 1
            batch.save()
            audit.record("laundry_batch.bill", batch, after={"invoice": batch.invoice_label})
        common.changed()


def unmatch(batch_id) -> Batch:
    with transaction.atomic():
        batch = Batch.objects.select_for_update().get(pk=batch_id)
        if batch.invoice_ref is None:
            raise Refused("Ce lot n'est sur aucune facture.", code="LOT_NON_FACTURE")
        before = {"invoice": batch.invoice_label}
        batch.invoice_ref, batch.invoice_label = None, ""
        batch.version += 1
        batch.save()
        audit.record("laundry_batch.unbill", batch, before=before)
        common.changed()
    return batch

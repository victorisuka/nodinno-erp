"""Avoirs reçus des fournisseurs (spécifications, 9.2 ; RG-RET-03, 04 et 06).

Un avoir se rattache à une facture contrôlée et prend sa devise. Verrous : la facture, puis le
retour ou l'avoir.
"""

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files
from apps.inventory.services import movements
from apps.socle.services import money

from ..models import PurchaseCreditNote, PurchaseInvoice, PurchaseReturn, PurchaseReturnCredit
from . import booked, common, papers

Status, Kind = PurchaseCreditNote.Status, PurchaseCreditNote.Kind
FIELDS = {"supplier_number", "credited_on", "total", "total_tax", "note"}
ZERO = Decimal(0)


def of_place(establishment_id):
    return PurchaseCreditNote.objects.filter(establishment_id=establishment_id)


def merged(keep, drop) -> None:
    """L'historique suit la fiche gardée (RG-FOU-07), sauf si un numéro existe des deux côtés."""
    rows = PurchaseCreditNote.objects.filter(supplier=drop)
    twice = rows.filter(
        supplier_number__in=PurchaseCreditNote.objects.filter(supplier=keep).values(
            "supplier_number"
        )
    ).values_list("supplier_number", flat=True)
    if twice:
        raise Refused(
            f"Les deux fiches ont un avoir de même numéro : {', '.join(twice)}.",
            code="AVOIR_EN_DOUBLE",
        )
    rows.update(supplier=keep, version=F("version") + 1)


def _open(note_id, expected_version=None) -> PurchaseCreditNote:
    """La facture se verrouille d'abord : le total de ses avoirs ne change plus."""
    invoice_id = PurchaseCreditNote.objects.get(pk=note_id).invoice_id
    common.locked(PurchaseInvoice, invoice_id)
    note = common.locked(PurchaseCreditNote, note_id, expected_version)
    if note.status != Status.ENTERED:
        raise Refused("Un avoir contrôlé est définitif.", code="AVOIR_FIGE")
    return note


def _apply(note, values) -> None:
    unknown = set(values) - FIELDS
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    if "supplier_number" in values:
        values["supplier_number"] = " ".join(values["supplier_number"].split()).upper()
        if not values["supplier_number"]:
            raise Refused("Écrivez le numéro de l'avoir.", code="NUMERO_OBLIGATOIRE")
    for name in ("total", "total_tax"):
        if name in values:
            values[name] = money.quantize(values[name], note.invoice.currency)
    for name, value in values.items():
        setattr(note, name, value)
    if note.total <= 0 or not 0 <= note.total_tax <= note.total:
        raise Refused("Le total de l'avoir n'est pas possible.", code="MONTANT_INVALIDE")
    if note.credited_on > movements.day_of(note.establishment_id):
        raise Refused("L'avoir ne peut pas être à venir.", code="DATE_INVALIDE")
    if note.credited_on < note.invoice.invoiced_on:
        raise Refused("L'avoir ne précède pas la facture.", code="DATE_INVALIDE")
    _fits(note)


def _fits(note) -> None:
    """RG-RET-03 ; un avoir saisi compte déjà, même pas encore contrôlé."""
    others = note.invoice.credit_notes.exclude(pk=note.pk)
    left = note.invoice.total - others.aggregate(n=Sum("total", default=ZERO))["n"]
    if note.total > left:
        raise Refused(
            f"Les avoirs dépasseraient la facture : il reste "
            f"{money.quantize(left, note.invoice.currency)} {note.invoice.currency}.",
            code="AVOIR_SUPERIEUR_FACTURE",
        )


def _save(note) -> None:
    try:
        with transaction.atomic():
            note.save()
    except IntegrityError as error:
        if "purchasing_credit_note_number" not in str(error):
            raise
        raise Refused(
            "Cet avoir de ce fournisseur est déjà saisi.", code="AVOIR_EN_DOUBLE"
        ) from None


def _source(invoice, kind, return_id) -> PurchaseReturn | None:
    if kind == Kind.GAP and not invoice.disputed:
        raise Refused("Cette facture n'attend pas d'avoir pour un écart.", code="CHOIX_INCONNU")
    if kind != Kind.RETURN:
        return None
    # Verrouillé : le retour ne se contrepasse pas pendant la saisie.
    source = PurchaseReturn.objects.select_for_update().filter(pk=return_id).first()
    linked = source and PurchaseReturnCredit.objects.filter(
        return_line__purchase_return=source, invoice_line__invoice=invoice
    )
    if not linked or source.status != PurchaseReturn.Status.VALIDATED or not linked.exists():
        raise Refused("Ce retour n'attend pas d'avoir sur cette facture.", code="CHOIX_INCONNU")
    return source


def _trace(note) -> dict:
    return {
        "number": note.supplier_number,
        "invoice": note.invoice.supplier_number,
        "kind": note.kind,
        "total": str(note.total),
        "currency": note.invoice.currency,
    }


def create(*, establishment_id, invoice_id, kind, return_id=None, **values) -> PurchaseCreditNote:
    with transaction.atomic():
        PurchaseInvoice.objects.get(pk=invoice_id, establishment_id=establishment_id)
        invoice = common.locked(PurchaseInvoice, invoice_id)
        if invoice.status not in PurchaseInvoice.SETTLED:
            raise Refused(
                "Contrôlez d'abord la facture : l'avoir vient ensuite.",
                code="FACTURE_NON_CONTROLEE",
            )
        note = PurchaseCreditNote(
            establishment_id=establishment_id,
            supplier_id=invoice.supplier_id,
            invoice=invoice,
            kind=kind,
            purchase_return=_source(invoice, kind, return_id),
        )
        _apply(note, values)
        _save(note)
        audit.record("supplier_credit_note.create", note, after=_trace(note))
        common.changed()
    return note


def update(note_id, *, expected_version, **values) -> PurchaseCreditNote:
    with transaction.atomic():
        note = _open(note_id, expected_version)
        before = _trace(note)
        _apply(note, values)
        note.version += 1
        _save(note)
        audit.record("supplier_credit_note.edit", note, before=before, after=_trace(note))
        common.changed()
    return note


def delete(note_id) -> None:
    with transaction.atomic():
        note = _open(note_id)
        audit.record("supplier_credit_note.delete", note, before=_trace(note))
        stored = note.file
        note.delete()
        if stored:
            files.remove(stored)
        common.changed()


def attach(note_id, content) -> PurchaseCreditNote:
    """Le document reçu, en PDF ou en photo ; il remplace le précédent."""
    body, content_type, extension = papers.checked(content)
    with transaction.atomic():
        note = _open(note_id)
        old = note.file
        note.file = files.store(
            body, name=f"avoir-fournisseur.{extension}", content_type=content_type
        )
        note.version += 1
        note.save()
        if old:
            files.remove(old)
        audit.record("supplier_credit_note.attach", note, after={"number": note.supplier_number})
        common.changed()
    return note


def approve(note_id, *, expected_version) -> PurchaseCreditNote:
    """Contrôlé, l'avoir est définitif et diminue ce qui est dû (RG-RET-06)."""
    with transaction.atomic():
        note = _open(note_id, expected_version)
        _fits(note)
        invoice = note.invoice
        note.exchange_rate, note.base_currency = common.rate_on(
            note.establishment, invoice.currency, note.credited_on
        )
        facts = booked.credit_note(note)
        note.status, note.approved_at = Status.APPROVED, timezone.now()
        note.approved_by_id = current().user_id
        note.version += 1
        note.save()
        audit.record("supplier_credit_note.approve", note, after=_trace(note))
        booked.publish(
            "supplier_credit_note_approved",
            {
                "credit_note_id": str(note.pk),
                "number": note.supplier_number,
                "establishment_id": str(note.establishment_id),
                **booked.supplier(note.supplier),
                "invoice_id": str(invoice.pk),
                "return_id": str(note.purchase_return_id) if note.purchase_return_id else None,
                "kind": note.kind,
                "credited_on": note.credited_on.isoformat(),
                "total": str(money.quantize(note.total, invoice.currency)),
                "total_tax": str(money.quantize(note.total_tax, invoice.currency)),
                "currency": invoice.currency,
                "exchange_rate": str(note.exchange_rate),
                "base_currency": note.base_currency,
                **facts,
            },
        )
        common.changed()
    return note

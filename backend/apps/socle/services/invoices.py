"""Factures : brouillon, émission, numérotation et figement (spécifications du Socle, 5 et 9.1).

L'émission se fait dans une seule transaction : numéro, copie figée, état et événement.
Si elle échoue, ni le numéro ni l'événement ne subsistent (RG-FAC-07, S8).
"""

import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import IntegrityError, models, transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, LegalEntity
from apps.core.services import audit, books, events, parameters, sequences
from apps.core.services.legal_entities import VersionConflict

from .. import certification
from ..models import (
    ApprovalRequest,
    BillingGroup,
    Currency,
    Customer,
    DocumentTemplate,
    Invoice,
    InvoiceLine,
    InvoiceLineTax,
    Tax,
)
from . import customers, languages, money, published, taxes

Status = Invoice.Status
HUNDRED = Decimal(100)
LINE_FIELDS = (
    "label",
    "quantity",
    "unit",
    "unit_price",
    "discount_percent",
    "discount_amount",
    "family",
)
DISCOUNT = "invoice_discount"
# f(facture numérotée) -> points consommés ; appelée quand la pièce porte une remise de fidélité,
# dans la transaction de l'émission. Un refus annule tout.
LOYALTY_HANDLERS = []


def _locked(invoice_id, expected_version=None) -> Invoice:
    invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
    if expected_version is not None and invoice.version != expected_version:
        raise VersionConflict
    return invoice


def _draft(invoice):
    if invoice.status != Status.DRAFT:
        raise Refused(
            "Une facture émise ne change plus : corrigez-la par un avoir.",
            code="FACTURE_IMMUABLE",
        )


def _customer(customer_id) -> Customer:
    customer = customers.resolve(customer_id)
    if customer.status == Customer.Status.ANONYMISED:
        raise Refused("Ce client est anonymisé.", code="CLIENT_INACTIF")
    return customer


def _currency(establishment, code) -> str:
    code = (code or establishment.main_currency).upper()
    money.currency(code)
    accepted = establishment.accepted_currencies or [establishment.main_currency]
    if code not in accepted:
        raise Refused(
            f"L'établissement n'accepte pas la devise {code}.", code="DEVISE_NON_ACCEPTEE"
        )
    return code


def _lines(raw_lines):
    lines = []
    for index, raw in enumerate(raw_lines):
        if not str(raw.get("label", "")).strip():
            raise Refused(f"La ligne {index + 1} n'a pas de libellé.")
        lines.append({name: raw.get(name) for name in LINE_FIELDS if raw.get(name) is not None})
    return lines


def _write_lines(invoice, lines) -> None:
    InvoiceLineTax.objects.filter(line__invoice=invoice).delete()
    InvoiceLine.objects.filter(invoice=invoice).delete()
    for position, line in enumerate(lines, start=1):
        InvoiceLine.objects.create(invoice=invoice, position=position, **line)


def _compute(invoice, on_date) -> None:
    """Totaux et taxes de chaque ligne, par le service de calcul unique (risque 16.2)."""
    rows = list(invoice.lines.order_by("position"))
    InvoiceLineTax.objects.filter(line__invoice=invoice).delete()
    if not rows:
        invoice.total_ht = invoice.total_tax = invoice.total = Decimal(0)
        return
    result = taxes.calculate(
        [
            taxes.Line(
                quantity=row.quantity,
                unit_price=row.unit_price,
                family=row.family,
                discount_percent=row.discount_percent,
                discount_amount=row.discount_amount,
                label=row.label,
            )
            for row in rows
        ],
        establishment_id=invoice.establishment_id,
        currency=invoice.currency,
        on_date=on_date,
        customer_id=invoice.customer_id,
    )
    for row, computed in zip(rows, result["lines"], strict=True):
        row.total_ht = computed["total_ht"]
        row.total = computed["total"]
        row.total_tax = computed["total"] - computed["total_ht"]
        row.save(update_fields=["total_ht", "total_tax", "total", "updated_at"])
        for tax in computed["taxes"]:
            InvoiceLineTax.objects.create(
                line=row,
                tax_code=tax["code"],
                tax_name=tax["name"],
                kind=tax["kind"],
                mode=tax["mode"],
                rate=tax["rate"],
                amount=tax["amount"],
            )
    invoice.total_ht = result["total_ht"]
    invoice.total_tax = result["total_tax"]
    invoice.total = result["total"]


def _today(establishment) -> datetime.date:
    return sequences.operating_date(establishment)


def create_draft(
    *,
    establishment_id,
    customer_id,
    currency="",
    lines=(),
    language="",
    origin_type="",
    origin_id="",
    internal_notes="",
) -> Invoice:
    """Brouillon sans numéro ; une origine (séjour, addition) ne se facture qu'une fois."""
    establishment = Establishment.objects.get(pk=establishment_id)
    customer = _customer(customer_id)
    if origin_type and _origin_in_group(origin_type, origin_id):
        raise Refused(
            "Cet objet a déjà une facture en cours ou émise.", code="ORIGINE_DEJA_FACTUREE"
        )
    with transaction.atomic():
        invoice = Invoice(
            establishment=establishment,
            legal_entity_id=establishment.legal_entity_id,
            customer=customer,
            currency=_currency(establishment, currency),
            language=languages.code(language)
            if language
            else languages.of(customer, establishment),
            origin_type=origin_type,
            origin_id=str(origin_id or ""),
            internal_notes=internal_notes,
        )
        try:
            with transaction.atomic():
                invoice.save()
        except IntegrityError:
            raise Refused(
                "Cet objet a déjà une facture en cours ou émise.", code="ORIGINE_DEJA_FACTUREE"
            ) from None
        _write_lines(invoice, _lines(lines))
        _compute(invoice, _today(establishment))
        invoice.save()
        audit.record("invoice.create", invoice, after={"customer": customer.number})
    return invoice


def create_from_lines(
    *,
    establishment_id,
    customer_id,
    currency,
    lines,
    origin_type,
    origin_id,
    language="",
    receipt_reference="",
    charges_posted=False,
    sales_point="",
    loyalty_ref="",
) -> Invoice:
    """Brouillon depuis des lignes déjà calculées par un module (décision B4).

    Chaque ligne porte libellé, quantité, prix unitaire hors taxe, famille, totaux et
    taxes ({code, name, kind, mode, rate, amount}). Le Socle les copie telles quelles et ne
    recalcule rien à l'émission : la facture reprend exactement le folio.
    """
    invoice = create_draft(
        establishment_id=establishment_id,
        customer_id=customer_id,
        currency=currency,
        language=language,
        origin_type=origin_type,
        origin_id=origin_id,
    )
    with transaction.atomic():
        code = invoice.currency
        total_ht = total = Decimal(0)
        for position, raw in enumerate(lines, start=1):
            if not str(raw.get("label", "")).strip():
                raise Refused(f"La ligne {position} n'a pas de libellé.")
            line_ht = money.quantize(Decimal(raw["total_ht"]), code)
            line_total = money.quantize(Decimal(raw["total"]), code)
            line = InvoiceLine.objects.create(
                invoice=invoice,
                position=position,
                label=raw["label"],
                quantity=Decimal(raw["quantity"]),
                unit_price=Decimal(raw["unit_price"]),
                family=raw.get("family", ""),
                # Déjà déduite du total : elle se lit sur la facture.
                discount_amount=Decimal(raw.get("discount_amount") or 0),
                loyalty_amount=Decimal(raw.get("loyalty_amount") or 0),
                total_ht=line_ht,
                total_tax=line_total - line_ht,
                total=line_total,
            )
            for tax in raw.get("taxes", []):
                InvoiceLineTax.objects.create(
                    line=line,
                    tax_code=tax["code"],
                    tax_name=tax["name"],
                    kind=tax.get("kind", Tax.Kind.PERCENT),
                    mode=tax.get("mode", Tax.Mode.ADDED),
                    rate=Decimal(str(tax["rate"])),
                    amount=Decimal(str(tax["amount"])),
                )
            total_ht += line_ht
            total += line_total
        invoice.precomputed = True
        invoice.receipt_reference = receipt_reference
        invoice.charges_posted, invoice.sales_point = charges_posted, sales_point
        invoice.loyalty_ref = loyalty_ref
        invoice.total_ht, invoice.total, invoice.total_tax = total_ht, total, total - total_ht
        invoice.save()
    return invoice


def update_draft(invoice_id, *, expected_version, lines=None, **changes) -> Invoice:
    allowed = {"customer_id", "currency", "language", "internal_notes"}
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        invoice = _locked(invoice_id, expected_version)
        if set(changes) - {"internal_notes"} or lines is not None:
            _draft(invoice)
            if invoice.precomputed:
                raise Refused(
                    "Cette facture reprend un folio : corrigez le folio, pas la facture.",
                    code="FACTURE_PRECALCULEE",
                )
        if "customer_id" in changes:
            invoice.customer = _customer(changes.pop("customer_id"))
        if "currency" in changes:
            invoice.currency = _currency(invoice.establishment, changes.pop("currency"))
        if "language" in changes:
            invoice.language = languages.code(changes.pop("language"))
        for name, value in changes.items():
            setattr(invoice, name, value)
        if lines is not None:
            _write_lines(invoice, _lines(lines))
        if invoice.status == Status.DRAFT:
            _compute(invoice, _today(invoice.establishment))
        invoice.version += 1
        invoice.save()
    return invoice


def delete_draft(invoice_id) -> None:
    """Un brouillon supprimé ne consomme aucun numéro (RG-FAC-07)."""
    with transaction.atomic():
        invoice = _locked(invoice_id)
        _draft(invoice)
        audit.record("invoice.delete", invoice, before={"total": str(invoice.total)})
        InvoiceLineTax.objects.filter(line__invoice=invoice).delete()
        InvoiceLine.objects.filter(invoice=invoice).delete()
        ApprovalRequest.objects.filter(object_id=invoice.pk).delete()
        invoice.delete()


# Remises et approbation (RG-FAC-02, décision A4).


def required_discount(invoice) -> Decimal:
    """Plus forte remise de la facture, en pourcentage du montant brut d'une ligne."""
    highest = Decimal(0)
    for line in invoice.lines.all():
        gross = line.quantity * line.unit_price
        if gross <= 0:
            continue
        discount = line.discount_amount + gross * line.discount_percent / HUNDRED
        highest = max(highest, discount * HUNDRED / gross)
    return highest.quantize(Decimal("0.01"))


def discount_cap(held, establishment_id):
    """Plafond de remise de la personne ; None : sans plafond, 0 : aucune remise seule."""
    try:
        return held.limit("invoice.discount", establishment_id)
    except KeyError:
        return Decimal(0)


def _approved(invoice, needed) -> ApprovalRequest | None:
    return (
        ApprovalRequest.objects.filter(
            kind=DISCOUNT,
            object_id=invoice.pk,
            status=ApprovalRequest.Status.APPROVED,
            value__gte=needed,
        )
        .order_by("-decided_at")
        .first()
    )


def request_approval(invoice_id, *, user_id, held, reason="") -> ApprovalRequest:
    with transaction.atomic():
        invoice = _locked(invoice_id)
        _draft(invoice)
        needed = required_discount(invoice)
        cap = discount_cap(held, invoice.establishment_id)
        if needed == 0 or cap is None or needed <= cap:
            raise Refused("Cette remise ne demande aucune approbation.")
        if ApprovalRequest.objects.filter(
            kind=DISCOUNT, object_id=invoice.pk, status=ApprovalRequest.Status.PENDING
        ).exists():
            raise Refused("Une demande est déjà en attente.")
        request = ApprovalRequest.objects.create(
            kind=DISCOUNT,
            object_id=invoice.pk,
            requested_by_id=user_id,
            value=needed,
            reason=reason,
        )
        audit.record("approval.request", request, after={"value": str(needed)})
    return request


def decide(request_id, *, user_id, held, approve: bool, note="") -> ApprovalRequest:
    with transaction.atomic():
        request = ApprovalRequest.objects.select_for_update().get(pk=request_id)
        if request.status != ApprovalRequest.Status.PENDING:
            raise Refused("Cette demande a déjà été traitée.")
        if str(request.requested_by_id) == str(user_id):
            raise Refused(
                "Vous ne pouvez pas approuver votre propre demande.", code="SEPARATION_DES_TACHES"
            )
        invoice = Invoice.objects.get(pk=request.object_id)
        cap = discount_cap(held, invoice.establishment_id)
        if approve and cap is not None and request.value > cap:
            raise Refused(
                "Cette remise dépasse aussi votre plafond.", code="REMISE_AU_DELA_PLAFOND"
            )
        before = {"status": request.status}
        request.status = (
            ApprovalRequest.Status.APPROVED if approve else ApprovalRequest.Status.REFUSED
        )
        request.decided_by_id = user_id
        request.decided_at = timezone.now()
        request.note = note
        request.save()
        audit.record("approval.decide", request, before=before, after={"status": request.status})
    return request


# Émission.


def _snapshot_customer(customer) -> dict:
    billing = customer.addresses.filter(kind="facturation").first() or customer.addresses.first()
    primary = {c.channel: c.value for c in customer.contacts.filter(is_primary=True)}
    return {
        "number": customer.number,
        "name": customer.display_name,
        "kind": customer.kind,
        "address": None
        if billing is None
        else {
            "lines": billing.lines,
            "city": billing.city,
            "postal_code": billing.postal_code,
            "country": billing.country,
        },
        "tax_identifiers": customer.tax_identifiers,
        "email": primary.get("email"),
        "phone": primary.get("telephone"),
    }


def _snapshot_entity(entity) -> dict:
    return {
        "legal_name": entity.legal_name,
        "legal_form": entity.legal_form,
        "identifiers": entity.legal_identifiers,
        "address": entity.head_office_address,
        "accounting_currency": entity.accounting_currency,
    }


def _issue_date(invoice, requested, reason, may_backdate) -> datetime.date:
    """Date du jour de l'établissement ; antidater exige le droit, un motif, et l'ordre."""
    today = _today(invoice.establishment)
    if requested is None or requested == today:
        return today
    if requested > today:
        raise Refused("Une facture ne s'émet pas à une date future.")
    if not may_backdate:
        raise Refused(
            "Antidater une facture exige le droit correspondant.", code="ANTIDATAGE_REFUSE"
        )
    if not reason.strip():
        raise Refused("Antidater exige un motif.", code="MOTIF_OBLIGATOIRE")
    books.check(invoice.legal_entity_id, requested)
    latest = (
        Invoice.objects.filter(
            establishment=invoice.establishment, kind=invoice.kind, number_value__isnull=False
        )
        .order_by("-issue_date")
        .values_list("issue_date", flat=True)
        .first()
    )
    if latest and requested < latest:
        raise Refused(
            "Une facture ne peut pas précéder la dernière facture émise de la série.",
            code="ORDRE_CHRONOLOGIQUE",
        )
    return requested


def _checks(invoice, *, held, issue_date, backdate_reason, may_backdate):
    """Contrôles de l'émission (workflow 9.1) et calcul des taxes à la date d'émission."""
    _draft(invoice)
    day = _issue_date(invoice, issue_date, backdate_reason, may_backdate)
    if not invoice.lines.exists():
        raise Refused("Une facture sans ligne ne s'émet pas.", code="FACTURE_VIDE")
    _customer(invoice.customer_id)
    entity = LegalEntity.objects.get(pk=invoice.legal_entity_id)
    if entity.status != LegalEntity.Status.ACTIVE:
        raise Refused("L'entité juridique de l'établissement est archivée.")
    # Une remise accordée dans un module y a reçu son accord, selon les plafonds de ce module.
    needed = Decimal(0) if invoice.precomputed else required_discount(invoice)
    cap = discount_cap(held, invoice.establishment_id) if needed else None
    if cap is not None and needed > cap and _approved(invoice, needed) is None:
        raise Refused(
            f"Remise de {needed} % au-delà de votre plafond : demandez une approbation.",
            code="REMISE_AU_DELA_PLAFOND",
        )
    # Taux de taxe en vigueur à la date d'émission (RG-TAX-02), sauf lignes déjà calculées
    # par le module d'origine (décision B4).
    if not invoice.precomputed:
        _compute(invoice, day)
    if invoice.total <= 0:
        raise Refused("Le total d'une facture est strictement positif.", code="FACTURE_VIDE")
    return day, entity


def _choose_template(invoice) -> None:
    """Dernier modèle publié dans la langue de la pièce ; à défaut, le français : sans lui, les
    coordonnées bancaires et les conditions manqueraient."""
    for language in dict.fromkeys((languages.code(invoice.language), languages.FRENCH)):
        template = (
            DocumentTemplate.objects.filter(
                legal_entity_id=invoice.legal_entity_id, doc_type=invoice.kind, language=language
            )
            .order_by("-version")
            .first()
        )
        if template is not None:
            invoice.template_version, invoice.template_language = template.version, language
            return
    invoice.template_version, invoice.template_language = None, ""


def _finalize(invoice, day, entity, backdate_reason="") -> Invoice:
    """Numéro, copies figées, échéance, état, audit et événements d'une pièce aux totaux connus."""
    customer = _customer(invoice.customer_id)
    establishment = invoice.establishment
    invoice.main_currency = establishment.main_currency or invoice.currency
    zone = ZoneInfo(establishment.timezone or "UTC")
    end_of_day = datetime.datetime.combine(day, datetime.time(23, 59, 59), tzinfo=zone)
    if day == _today(establishment):
        # Avant l'heure de bascule, le jour d'exploitation est la veille : le taux saisi
        # depuis minuit est déjà celui de l'émission.
        end_of_day = max(end_of_day, timezone.now())
    invoice.exchange_rate = money.rate(invoice.currency, invoice.main_currency, end_of_day)
    number, value, period = sequences.take(establishment.pk, "invoice", day=day)
    invoice.number, invoice.number_value, invoice.series_period = number, value, period
    invoice.issue_date = day
    invoice.backdate_reason = backdate_reason if day != _today(establishment) else ""
    days = customer.payment_days
    if days is None:
        days = parameters.get("socle.payment_days")
    invoice.due_date = day + datetime.timedelta(days=days)
    invoice.customer_snapshot = _snapshot_customer(customer)
    invoice.legal_snapshot = _snapshot_entity(entity)
    if establishment.logo_id:  # Figé avec le reste : changer de logo ne change pas la pièce.
        invoice.legal_snapshot["logo_id"] = str(establishment.logo_id)
    _choose_template(invoice)
    invoice.certification_status = (
        Invoice.Certification.PENDING
        if certification.enabled()
        else Invoice.Certification.NOT_REQUIRED
    )
    if invoice.loyalty_ref:
        invoice.loyalty_points = sum(consume(invoice) for consume in LOYALTY_HANDLERS)
    invoice.status = Status.ISSUED
    invoice.pdf_status = Invoice.PdfStatus.PENDING
    invoice.version += 1
    invoice.save()
    # La règle d'arrondi des devises de la pièce est désormais figée (RG-FAC-05).
    Currency.objects.filter(code__in={invoice.currency, invoice.main_currency}).update(locked=True)
    audit.record(
        "invoice.issue",
        invoice,
        before={"status": Status.DRAFT},
        after={
            "number": number,
            "total": str(invoice.total),
            "currency": invoice.currency,
            "issue_date": day.isoformat(),
        },
    )
    events.emit("invoice.issued", payload={"invoice_id": str(invoice.pk), "number": number})
    published.invoice_issued(invoice)
    _after_issue(invoice)
    return invoice


def issue(invoice_id, *, held, issue_date=None, backdate_reason="", may_backdate=False) -> Invoice:
    """Workflow 9.1 : contrôles, numéro, copie figée, état, événement, puis PDF en tâche."""
    with transaction.atomic():
        invoice = _locked(invoice_id)
        day, entity = _checks(
            invoice,
            held=held,
            issue_date=issue_date,
            backdate_reason=backdate_reason,
            may_backdate=may_backdate,
        )
        return _finalize(invoice, day, entity, backdate_reason)


def _after_issue(piece) -> None:
    """Après validation : certification d'abord si elle est exigée, puis le PDF (9.1)."""
    organisation_id, piece_id = str(piece.organisation_id), str(piece.pk)
    pending = piece.certification_status == Invoice.Certification.PENDING

    def later():
        from ..tasks import certify_invoice, render_invoice_pdf

        task = certify_invoice if pending else render_invoice_pdf
        task.delay(piece_id, organisation_id=organisation_id)

    transaction.on_commit(later)


def certify(invoice_id) -> Invoice:
    """Transmet la pièce à l'adaptateur ; une panne passagère remonte pour être rejouée."""
    adapter = certification.adapter()
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.certification_status == Invoice.Certification.CERTIFIED:
            return invoice
        if adapter is None:
            raise Refused("Aucun adaptateur de certification n'est configuré.")
        try:
            result = adapter.certify(invoice)
        except certification.CertificationRefused as error:
            invoice.certification_status = Invoice.Certification.FAILED
            invoice.save(update_fields=["certification_status", "updated_at"])
            audit.record("invoice.certification_refused", invoice, after={"reason": str(error)})
            return invoice
        invoice.certification_status = Invoice.Certification.CERTIFIED
        invoice.certification_id = result.identifier[:100]
        invoice.save(update_fields=["certification_status", "certification_id", "updated_at"])
        audit.record(
            "invoice.certify",
            invoice,
            after={"certification_id": invoice.certification_id, "adapter": adapter.name},
        )
        events.emit("invoice.certified", payload={"invoice_id": str(invoice.pk)})
        _after_issue(invoice)  # Le PDF, avec l'identifiant officiel.
    return invoice


def certification_failed(invoice_id) -> None:
    """Toutes les tentatives ont échoué : l'état le signale, l'utilisateur peut relancer."""
    Invoice.objects.filter(
        pk=invoice_id, certification_status=Invoice.Certification.PENDING
    ).update(certification_status=Invoice.Certification.FAILED)
    events.emit("invoice.certification_failed", payload={"invoice_id": str(invoice_id)})


def retry_certification(invoice_id) -> Invoice:
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.certification_status != Invoice.Certification.FAILED:
            raise Refused("Rien à relancer : la certification n'a pas échoué.")
        invoice.certification_status = Invoice.Certification.PENDING
        invoice.save(update_fields=["certification_status", "updated_at"])
        audit.record("invoice.certification_retry", invoice, after={})
        _after_issue(invoice)
    return invoice


def render_pdf(invoice_id) -> Invoice:
    """Généré une fois puis conservé : réimprimer renvoie ce fichier (RG-DOC-01)."""
    from apps.core.services import files, logos

    from .. import pdf

    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.pdf_id:
            return invoice
        template = DocumentTemplate.objects.filter(
            legal_entity_id=invoice.legal_entity_id,
            doc_type=invoice.kind,
            language=invoice.template_language or invoice.language,
            version=invoice.template_version,
        ).first()
        content = pdf.render_invoice(
            invoice,
            template.content if template else {},
            logo=logos.read(invoice.legal_snapshot.get("logo_id")),
        )
        stored = files.store(content, name=f"{invoice.number}.pdf", content_type="application/pdf")
        invoice.pdf = stored
        invoice.pdf_status = Invoice.PdfStatus.READY
        invoice.save(update_fields=["pdf", "pdf_status", "updated_at"])
    return invoice


def continuity(establishment_id=None) -> list[dict]:
    """Rapport de continuité : premier et dernier numéro, trous éventuels (section 5.4)."""
    rows = Invoice.objects.filter(number_value__isnull=False)
    if establishment_id:
        rows = rows.filter(establishment_id=establishment_id)
    series = {}
    for establishment, kind, period, value in rows.values_list(
        "establishment_id", "kind", "series_period", "number_value"
    ):
        series.setdefault((establishment, kind, period), set()).add(value)
    report = []
    for (establishment, kind, period), values in sorted(
        series.items(), key=lambda item: str(item[0])
    ):
        missing = sorted(set(range(1, max(values) + 1)) - values)
        report.append(
            {
                "establishment_id": establishment,
                "kind": kind,
                "period": period,
                "count": len(values),
                "first": min(values),
                "last": max(values),
                "missing": missing[:100],
            }
        )
    return report


# Avoirs (section 5.6, workflow 9.2).

CREDITABLE = (Status.ISSUED, Status.PARTIALLY_PAID, Status.PAID)


def _credited_so_far(line):
    """Quantité, montants et taxes déjà crédités sur une ligne d'origine."""
    rows = InvoiceLine.objects.filter(original_line=line).exclude(invoice__status=Status.DRAFT)
    done = dict.fromkeys(("quantity", "total_ht", "total", "loyalty"), Decimal(0)) | {"taxes": {}}
    for row in rows.prefetch_related("taxes"):
        done["quantity"] += row.quantity
        done["total_ht"] += row.total_ht
        done["total"] += row.total
        done["loyalty"] += row.loyalty_amount
        for tax in row.taxes.all():
            done["taxes"][tax.tax_code] = done["taxes"].get(tax.tax_code, Decimal(0)) + tax.amount
    return done


def credit(invoice_id, *, reason, lines=None) -> Invoice:
    """Émet un avoir sur une facture émise : lignes et quantités choisies, motif obligatoire.

    `lines` : [{"line_id", "quantity"}] ; sans liste, tout ce qui reste à créditer. Les
    montants et taxes viennent de la facture d'origine, jamais d'un taux du jour ; la dernière
    part reprend exactement le reste. Sur une facture déjà payée, l'excédent revient aux
    encaissements comme crédit du client, à rembourser ou à réutiliser.
    """
    from . import payments

    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif de l'avoir est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        original = _locked(invoice_id)
        if original.kind != Invoice.Kind.INVOICE or original.status not in CREDITABLE:
            raise Refused(
                "Seule une facture émise et non annulée se crédite.", code="AVOIR_IMPOSSIBLE"
            )
        by_id = {str(line.pk): line for line in original.lines.prefetch_related("taxes")}
        wanted = [{"line_id": pk, "quantity": None} for pk in by_id] if lines is None else lines
        plan = []
        for item in wanted:
            line = by_id.get(str(item["line_id"]))
            if line is None:
                raise Refused("Ligne inconnue sur cette facture.", code="AVOIR_IMPOSSIBLE")
            done = _credited_so_far(line)
            remaining = line.quantity - done["quantity"]
            quantity = remaining if item.get("quantity") is None else Decimal(item["quantity"])
            if quantity <= 0 and item.get("quantity") is None:
                continue
            if quantity <= 0 or quantity > remaining:
                raise Refused(
                    f"« {line.label} » : {remaining.normalize():f} au plus à créditer.",
                    code="AVOIR_SUPERIEUR_FACTURE",
                )
            plan.append((line, quantity, done, quantity == remaining))
        if not plan:
            raise Refused("Rien à créditer sur cette facture.", code="AVOIR_SUPERIEUR_FACTURE")

        establishment = original.establishment
        note = Invoice.objects.create(
            kind=Invoice.Kind.CREDIT_NOTE,
            legal_entity_id=original.legal_entity_id,
            establishment=establishment,
            customer_id=original.customer_id,
            currency=original.currency,
            main_currency=original.main_currency,
            exchange_rate=original.exchange_rate,
            language=original.language,
            original_invoice=original,
            sales_point=original.sales_point,
            reason=reason[:300],
        )
        code = original.currency
        for position, (line, quantity, done, last) in enumerate(plan, start=1):
            ratio = quantity / line.quantity

            def part(full, already, ratio=ratio, last=last):
                return full - already if last else money.quantize(full * ratio, code)

            row = InvoiceLine.objects.create(
                invoice=note,
                position=position,
                original_line=line,
                label=line.label,
                quantity=quantity,
                unit=line.unit,
                unit_price=line.unit_price,
                discount_percent=line.discount_percent,
                discount_amount=money.quantize(line.discount_amount * ratio, code),
                loyalty_amount=part(line.loyalty_amount, done["loyalty"]),
                family=line.family,
                total_ht=part(line.total_ht, done["total_ht"]),
                total=part(line.total, done["total"]),
            )
            row.total_tax = row.total - row.total_ht
            row.save(update_fields=["total_tax"])
            for tax in line.taxes.all():
                InvoiceLineTax.objects.create(
                    line=row,
                    tax_code=tax.tax_code,
                    tax_name=tax.tax_name,
                    kind=tax.kind,
                    mode=tax.mode,
                    rate=tax.rate,  # Le taux d'origine, jamais celui du jour (RG-TAX-02).
                    amount=part(tax.amount, done["taxes"].get(tax.tax_code, Decimal(0))),
                )
        totals = note.lines.aggregate(ht=models.Sum("total_ht"), ttc=models.Sum("total"))
        note.total_ht, note.total = totals["ht"], totals["ttc"]
        note.total_tax = note.total - note.total_ht
        if payments.credited(original) + note.total > original.total:
            raise Refused(
                "Le total des avoirs dépasserait celui de la facture.",
                code="AVOIR_SUPERIEUR_FACTURE",
            )
        day = _today(establishment)
        number, value, period = sequences.take(establishment.pk, "credit_note", day=day)
        note.number, note.number_value, note.series_period = number, value, period
        note.issue_date = day
        note.customer_snapshot = original.customer_snapshot
        note.legal_snapshot = original.legal_snapshot
        _choose_template(note)
        note.certification_status = (
            Invoice.Certification.PENDING
            if certification.enabled()
            else Invoice.Certification.NOT_REQUIRED
        )
        note.status = Status.ISSUED
        note.pdf_status = Invoice.PdfStatus.PENDING
        note.save()

        # Facture déjà payée au-delà de son nouveau dû : l'excédent redevient un crédit.
        excess = payments.paid(original) - (original.total - payments.credited(original))
        if excess > 0:
            payments.release(original, excess, credit_note=note)
        payments.refresh_invoice(original)
        audit.record(
            "invoice.credit",
            note,
            after={
                "number": number,
                "invoice": original.number,
                "total": str(note.total),
                "reason": note.reason,
                "released": str(max(excess, Decimal(0))),
            },
        )
        events.emit(
            "credit_note.issued",
            payload={"invoice_id": str(original.pk), "credit_note_id": str(note.pk)},
        )
        released = payments.released_by(note)
        published.credit_note_issued(note, max(excess, Decimal(0)), released)
        _after_issue(note)
    return note


def reissue(invoice_id, *, customer_id, reason) -> Invoice:
    """Vente au client de passage refaite au nom du vrai client (POS, 6.5).

    Avoir total, facture identique à l'autre nom, et les mêmes encaissements réaffectés : aucun
    argent ne bouge. L'origine passe à la nouvelle facture, l'ancienne étant annulée.
    """
    from . import payments

    with transaction.atomic():
        original = _locked(invoice_id)
        customer = _customer(customer_id)
        if not original.customer.walk_in_establishment_id:
            raise Refused("Cette facture porte déjà le nom d'un client.", code="FACTURE_NOMINATIVE")
        if customer.walk_in_establishment_id:
            raise Refused("Choisissez le client à facturer.", code="CLIENT_OBLIGATOIRE")
        if payments.credited(original) > 0:
            raise Refused(
                "Cette facture porte déjà un avoir : elle ne se refait plus.",
                code="FACTURE_DEJA_CREDITEE",
            )
        rows = original.allocations.filter(release_of__isnull=True).order_by("created_at")
        used = list(dict.fromkeys(row.payment_id for row in rows if row.invoice_amount > 0))
        credit(original.pk, reason=reason)
        lines = [
            {
                "label": line.label,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "discount_amount": line.discount_amount,
                "family": line.family,
                "total_ht": line.total_ht,
                "total": line.total,
                "taxes": [
                    {
                        "code": tax.tax_code,
                        "name": tax.tax_name,
                        "kind": tax.kind,
                        "mode": tax.mode,
                        "rate": tax.rate,
                        "amount": tax.amount,
                    }
                    for tax in line.taxes.all()
                ],
            }
            for line in original.lines.order_by("position").prefetch_related("taxes")
        ]
        invoice = create_from_lines(
            establishment_id=original.establishment_id,
            customer_id=customer.pk,
            currency=original.currency,
            lines=lines,
            origin_type=original.origin_type,
            origin_id=original.origin_id,
            receipt_reference=original.receipt_reference,
            sales_point=original.sales_point,
        )
        invoice = issue(invoice.pk, held=None)
        for payment_id in used:
            payments.allocate(
                payment_id, [{"invoice_id": invoice.pk, "amount": None}], any_customer=True
            )
        invoice.refresh_from_db()
        audit.record(
            "invoice.reissue",
            invoice,
            before={"number": original.number},
            after={"number": invoice.number, "customer": customer.number},
        )
    return invoice


# Facture partagée entre payeurs (section 5.5, RG-FAC-11, écran E47).

MAX_PARTS = 10
HUNDRED_PERCENT = Decimal(100)
QUANTITY = Decimal("0.0001")


def _origin_in_group(origin_type, origin_id) -> bool:
    """RG-FAC-12 : une origine partagée entre payeurs reste facturée tant qu'une part vit."""
    return (
        Invoice.objects.filter(
            billing_group__origin_type=origin_type, billing_group__origin_id=str(origin_id)
        )
        .exclude(status=Status.CANCELLED)
        .exists()
    )


def _shares(total, weights, code, step=None):
    """Répartit `total` selon des pourcentages ; la dernière part prend exactement le reste."""
    parts = []
    for weight in weights[:-1]:
        value = total * weight / HUNDRED_PERCENT
        parts.append(value.quantize(step) if step else money.quantize(value, code))
    parts.append(total - sum(parts, Decimal(0)))
    return parts


def plan_split(invoice, mode, parts) -> list[dict]:
    """Calcule les parts sans rien écrire : sert à l'aperçu (E47) et à l'émission.

    `parts` : [{"customer_id", "line_ids"}] en mode « lignes » (chaque ligne à un seul
    payeur), ou [{"customer_id", "percent"}] en mode « pourcentage » (somme de 100).
    """
    if mode not in BillingGroup.Mode.values:
        raise Refused("Mode de répartition inconnu.", code="REPARTITION_INVALIDE")
    if not 2 <= len(parts) <= MAX_PARTS:
        raise Refused(
            f"Une note se partage entre 2 et {MAX_PARTS} payeurs.", code="REPARTITION_INVALIDE"
        )
    customers_ = [_customer(part["customer_id"]) for part in parts]
    if len({c.pk for c in customers_}) != len(customers_):
        raise Refused("Un même payeur figure deux fois.", code="REPARTITION_INVALIDE")
    rows = list(invoice.lines.order_by("position").prefetch_related("taxes"))
    code = invoice.currency
    plan = [{"customer": c, "lines": []} for c in customers_]
    if mode == BillingGroup.Mode.LINES:
        owner = {}
        for index, part in enumerate(parts):
            for line_id in part.get("line_ids") or []:
                if str(line_id) in owner:
                    raise Refused(
                        "Une ligne ne va qu'à un seul payeur.", code="REPARTITION_INVALIDE"
                    )
                owner[str(line_id)] = index
        if set(owner) != {str(row.pk) for row in rows}:
            raise Refused(
                "Chaque ligne de la note doit aller à un payeur.", code="REPARTITION_INVALIDE"
            )
        for row in rows:
            plan[owner[str(row.pk)]]["lines"].append(
                {
                    "line": row,
                    "quantity": row.quantity,
                    "discount_amount": row.discount_amount,
                    "total_ht": row.total_ht,
                    "total": row.total,
                    "taxes": {t.tax_code: t.amount for t in row.taxes.all()},
                }
            )
    else:
        weights = [Decimal(str(part.get("percent") or 0)) for part in parts]
        if any(w <= 0 for w in weights) or sum(weights) != HUNDRED_PERCENT:
            raise Refused(
                "Les pourcentages sont positifs et totalisent 100.", code="REPARTITION_INVALIDE"
            )
        for row in rows:
            quantities = _shares(row.quantity, weights, code, QUANTITY)
            discounts = _shares(row.discount_amount, weights, code)
            totals_ht = _shares(row.total_ht, weights, code)
            totals = _shares(row.total, weights, code)
            taxes = {t.tax_code: _shares(t.amount, weights, code) for t in row.taxes.all()}
            for index in range(len(parts)):
                plan[index]["lines"].append(
                    {
                        "line": row,
                        "quantity": quantities[index],
                        "discount_amount": discounts[index],
                        "total_ht": totals_ht[index],
                        "total": totals[index],
                        "taxes": {k: v[index] for k, v in taxes.items()},
                    }
                )
    for part in plan:
        part["total_ht"] = sum((x["total_ht"] for x in part["lines"]), Decimal(0))
        part["total"] = sum((x["total"] for x in part["lines"]), Decimal(0))
        if part["total"] <= 0:
            raise Refused(
                f"La part de {part['customer'].display_name} serait nulle.",
                code="REPARTITION_INVALIDE",
            )
    return plan


def split_preview(invoice_id, *, mode, parts) -> list[dict]:
    invoice = Invoice.objects.get(pk=invoice_id)
    _draft(invoice)
    return plan_split(invoice, mode, parts)


def issue_split(
    invoice_id,
    *,
    mode,
    parts,
    held,
    issue_date=None,
    backdate_reason="",
    may_backdate=False,
) -> BillingGroup:
    """Émet une facture par payeur, reliées par un groupe ; le brouillon d'origine disparaît.

    Les contrôles et le calcul des taxes sont ceux d'une émission ; la somme des parts est
    exactement le total d'origine (RG-FAC-11). Tout ou rien : un refus n'émet aucune part.
    """
    with transaction.atomic():
        invoice = _locked(invoice_id)
        day, entity = _checks(
            invoice,
            held=held,
            issue_date=issue_date,
            backdate_reason=backdate_reason,
            may_backdate=may_backdate,
        )
        plan = plan_split(invoice, mode, parts)
        group = BillingGroup.objects.create(
            establishment_id=invoice.establishment_id,
            mode=mode,
            currency=invoice.currency,
            original_total=invoice.total,
            origin_type=invoice.origin_type,
            origin_id=invoice.origin_id,
        )
        numbers = []
        for rank, part in enumerate(plan, start=1):
            piece = Invoice.objects.create(
                kind=Invoice.Kind.INVOICE,
                legal_entity_id=invoice.legal_entity_id,
                establishment_id=invoice.establishment_id,
                customer=part["customer"],
                currency=invoice.currency,
                language=invoice.language,
                internal_notes=invoice.internal_notes,
                billing_group=group,
                part_number=rank,
                total_ht=part["total_ht"],
                total_tax=part["total"] - part["total_ht"],
                total=part["total"],
            )
            for position, spec in enumerate(part["lines"], start=1):
                source = spec["line"]
                line = InvoiceLine.objects.create(
                    invoice=piece,
                    position=position,
                    label=source.label,
                    quantity=spec["quantity"],
                    unit=source.unit,
                    unit_price=source.unit_price,
                    discount_percent=source.discount_percent,
                    discount_amount=spec["discount_amount"],
                    family=source.family,
                    total_ht=spec["total_ht"],
                    total_tax=spec["total"] - spec["total_ht"],
                    total=spec["total"],
                )
                for tax in source.taxes.all():
                    InvoiceLineTax.objects.create(
                        line=line,
                        tax_code=tax.tax_code,
                        tax_name=tax.tax_name,
                        kind=tax.kind,
                        mode=tax.mode,
                        rate=tax.rate,
                        amount=spec["taxes"].get(tax.tax_code, Decimal(0)),
                    )
            numbers.append(_finalize(piece, day, entity, backdate_reason).number)
        # Le brouillon d'origine n'a jamais eu de numéro : il s'efface (RG-FAC-07).
        InvoiceLineTax.objects.filter(line__invoice=invoice).delete()
        InvoiceLine.objects.filter(invoice=invoice).delete()
        invoice.delete()
        audit.record(
            "invoice.split",
            group,
            after={
                "mode": mode,
                "total": str(group.original_total),
                "parts": numbers,
            },
        )
    return group


def net_by_family(invoice_id) -> dict[str, Decimal]:
    """Hors-taxe facturé par famille de vente, net des avoirs émis (interface des modules)."""
    totals = {}
    pieces = Invoice.objects.filter(
        models.Q(pk=invoice_id)
        | models.Q(original_invoice_id=invoice_id, kind=Invoice.Kind.CREDIT_NOTE)
    ).exclude(status=Invoice.Status.DRAFT)
    for piece in pieces:
        sign = -1 if piece.kind == Invoice.Kind.CREDIT_NOTE else 1
        for line in piece.lines.all():
            totals[line.family] = totals.get(line.family, Decimal(0)) + sign * line.total_ht
    return totals

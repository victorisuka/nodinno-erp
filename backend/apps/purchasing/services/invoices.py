"""Factures fournisseurs : saisie, rapprochement, écarts et règlement (spécifications, section 8).

Le rapprochement se refait à chaque lecture et, sous verrou, avant l'accord. Verrous : toujours
les commandes d'abord, puis la facture, comme les réceptions.
"""

import calendar
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Membership
from apps.core.services import audit, domain_events, files, notifications, parameters, rights
from apps.inventory.services import movements
from apps.socle.models import Currency
from apps.socle.services import money, taxes

from ..models import (
    ListStatus,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderFee,
    PurchaseTax,
    Supplier,
)
from . import common, credit_facts, invoice_facts, orders, papers, progress

APPROVE, ACCEPT = "supplier_invoice.approve", "supplier_invoice.accept_variance"
Status, Gap = PurchaseInvoice.Status, PurchaseInvoiceLine.Gap
FIELDS = {"supplier_number", "invoiced_on", "due_on", "total_tax", "total", "note"}
ZERO, ONE, MAX_LINES = Decimal(0), Decimal(1), 400
DUPLICATE = "Cette facture de ce fournisseur est déjà saisie."


# Lecture.


def of_place(establishment_id):
    return PurchaseInvoice.objects.filter(establishment_id=establishment_id)


def pending(establishment_id) -> list[str]:
    found = of_place(establishment_id).filter(status__in=PurchaseInvoice.OPEN).count()
    return [f"{found} facture(s) fournisseur à contrôler"] if found else []


def merged(keep, drop) -> None:
    """L'historique suit la fiche gardée (RG-FOU-07), sauf si un numéro existe des deux côtés."""
    rows = PurchaseInvoice.objects.exclude(status=Status.REJECTED)
    twice = rows.filter(
        supplier=drop, supplier_number__in=rows.filter(supplier=keep).values("supplier_number")
    ).values_list("supplier_number", flat=True)
    if twice:
        raise Refused(
            f"Les deux fiches ont une facture de même numéro : {', '.join(twice)}. "
            "Rejetez l'une des deux d'abord.",
            code="FACTURE_EN_DOUBLE",
        )
    PurchaseInvoice.objects.filter(supplier=drop).update(supplier=keep, version=F("version") + 1)


def written(invoice) -> dict:
    """Totaux des lignes, au calcul commun des taxes, et ce qui les sépare du document."""
    lines = list(invoice.lines.all())
    tax = sum((line.total_tax for line in lines), ZERO)
    total = sum((line.total_ht for line in lines), tax)
    # Un arrondi par ligne peut décaler le total d'autant de demi-unités (RG-FFO-05).
    decimals = Currency.objects.get(code=invoice.currency).decimals
    allowed = ONE.scaleb(-decimals) * max((len(lines) + 1) // 2, 1)
    gap, tax_gap = invoice.total - total, invoice.total_tax - tax
    return {
        "total_ht": total - tax,
        "total_tax": tax,
        "total": total,
        "difference": gap,
        "tax_difference": tax_gap,
        "balanced": bool(lines) and abs(gap) <= allowed and abs(tax_gap) <= allowed,
    }


# Saisie.


def due_date(term, day):
    """« 30 jours fin de mois » : les jours d'abord, puis la fin du mois. Sans condition : le jour
    de la facture."""
    if term is None:
        return day
    due = day + timedelta(days=term.days)
    if term.end_of_month:
        due = due.replace(day=calendar.monthrange(due.year, due.month)[1])
    return due


def _term(supplier, lines):
    for row in lines:
        if row.get("order_id"):
            order = PurchaseOrder.objects.get(pk=row["order_id"])
            version = orders.current_of(order)
            if version and version.payment_term_id:
                return version.payment_term
    return supplier.payment_term


def _orders(establishment_id, *sources) -> dict:
    """Commandes citées, verrouillées dans l'ordre : deux comptables passent l'un après l'autre."""
    ids = {str(pk) for source in sources for pk in source if pk}
    rows = PurchaseOrder.objects.select_for_update().filter(
        pk__in=ids, establishment_id=establishment_id
    )
    found = {str(row.pk): row for row in rows.order_by("pk")}
    if len(found) != len(ids):
        raise Refused("Une commande n'existe pas ici.", code="CHOIX_INCONNU")
    return found


def _cited(invoice_id) -> list:
    rows = PurchaseInvoiceLine.objects.filter(invoice=invoice_id, order__isnull=False)
    return list(rows.values_list("order_id", flat=True).distinct())


def _open(invoice_id, expected_version=None) -> PurchaseInvoice:
    invoice = common.locked(PurchaseInvoice, invoice_id, expected_version)
    if invoice.status not in PurchaseInvoice.OPEN:
        raise Refused(
            "Une facture contrôlée ne se modifie plus : la correction passe par un avoir.",
            code="FACTURE_FIGEE",
        )
    return invoice


def _number(value) -> str:
    value = " ".join(value.split()).upper()
    if not value:
        raise Refused("Écrivez le numéro de la facture.", code="NUMERO_OBLIGATOIRE")
    return value


def _apply(invoice, values) -> None:
    unknown = set(values) - FIELDS
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    if "supplier_number" in values:
        values["supplier_number"] = _number(values["supplier_number"])
    for name in ("total", "total_tax"):
        if name in values:
            values[name] = money.quantize(values[name], invoice.currency)
    for name, value in values.items():
        setattr(invoice, name, value)
    if invoice.total <= 0 or not 0 <= invoice.total_tax <= invoice.total:
        raise Refused("Le total de la facture n'est pas possible.", code="MONTANT_INVALIDE")
    if invoice.invoiced_on > movements.day_of(invoice.establishment_id):
        raise Refused("La facture ne peut pas être à venir.", code="DATE_INVALIDE")
    if invoice.due_on < invoice.invoiced_on:
        raise Refused("L'échéance ne précède pas la facture.", code="DATE_INVALIDE")


def _save(invoice) -> None:
    """Le numéro est unique par fournisseur, une facture rejetée mise à part (RG-FFO-01)."""
    try:
        with transaction.atomic():
            invoice.save()
    except IntegrityError as error:
        if "purchasing_invoice_number" not in str(error):
            raise
        raise Refused(DUPLICATE, code="FACTURE_EN_DOUBLE") from None


def _signed(invoice) -> None:
    """Toute personne qui touche à la saisie en devient l'auteur (RG-FFO-03)."""
    user_id = str(current().user_id)
    if user_id not in invoice.authors:
        invoice.authors = [*invoice.authors, user_id]


def _write(invoice, rows, found) -> None:
    """Remplace les lignes ; le rapprochement est à refaire."""
    if len(rows) > MAX_LINES:
        raise Refused(f"Une facture compte au plus {MAX_LINES} lignes.", code="FACTURE_TROP_LONGUE")
    known, _ = invoice_facts.version_lines([order.pk for order in found.values()])
    held = {
        str(tax_id): (name, rate, recoverable)
        for tax_id, name, rate, recoverable in invoice.lines.exclude(tax=None).values_list(
            "tax_id", "tax_name", "tax_rate", "tax_recoverable"
        )
    }
    # La taxe copiée sur la commande vaut encore, même changée depuis.
    for line in known.values():
        if line.tax_id:
            held.setdefault(str(line.tax_id), (line.tax_name, line.tax_rate, line.tax_recoverable))
    for tax in PurchaseTax.objects.filter(status=ListStatus.ACTIVE):
        held.setdefault(str(tax.pk), (tax.name, tax.rate, tax.recoverable))
    made = []
    for position, row in enumerate(rows, start=1):
        line = _line(invoice, position, row, found, known)
        if row.get("tax_id"):
            if str(row["tax_id"]) not in held:
                raise Refused("Taxe d'achat inconnue ou archivée.", code="CHOIX_INCONNU")
            line.tax_id = row["tax_id"]
            line.tax_name, line.tax_rate, line.tax_recoverable = held[str(row["tax_id"])]
        made.append(line)
    invoice.lines.all().delete()
    if not made:
        return
    result = taxes.calculate(
        [_basket(line) for line in made],
        establishment_id=invoice.establishment_id,
        currency=invoice.currency,
        on_date=invoice.invoiced_on,
    )
    for line, figures in zip(made, result["lines"], strict=True):
        line.total_ht = figures["total_ht"]
        line.total_tax = figures["total"] - figures["total_ht"]
        line.save()


def _basket(line) -> taxes.Line:
    copied = {
        "code": str(line.tax_id),
        "name": line.tax_name,
        "kind": taxes.Kind.PERCENT,
        "mode": taxes.Mode.ADDED,
        "rate": line.tax_rate,
    }
    return taxes.Line(
        quantity=line.quantity,
        unit_price=line.unit_price,
        taxes=[copied] if line.tax_id else [],
    )


def _line(invoice, position, row, found, known) -> PurchaseInvoiceLine:
    quantity, price = row.get("quantity") or ONE, row["unit_price"]
    if quantity <= 0 or price < 0:
        raise Refused("Une quantité ou un prix n'est pas possible.", code="QUANTITE_INVALIDE")
    made = PurchaseInvoiceLine(
        invoice=invoice,
        position=position,
        label=(row.get("label") or "").strip(),
        unit=(row.get("unit") or "").strip(),
        quantity=quantity,
        unit_price=price,
    )
    if not row.get("order_id"):
        if not made.label:
            raise Refused("Une ligne sans commande porte un libellé.", code="LIBELLE_OBLIGATOIRE")
        return made
    order = found[str(row["order_id"])]
    if order.supplier_id != invoice.supplier_id or order.direct or not order.number:
        raise Refused("Une commande n'est pas à facturer ici.", code="CHOIX_INCONNU")
    if order.currency != invoice.currency:
        raise Refused(
            f"La commande {order.number} est en {order.currency} : demandez une facture "
            "rectifiée au fournisseur.",
            code="DEVISE_DIFFERENTE",
        )
    made.order = order
    if row.get("fee_kind"):
        made.fee_kind, made.quantity = row["fee_kind"], ONE
        made.label = made.label or PurchaseOrderFee.Kind(row["fee_kind"]).value.capitalize()
        return made
    source = next(
        (line for (_, key), line in known.items() if str(key) == str(row.get("line_key"))), None
    )
    if source is None or source.version.order_id != order.pk:
        raise Refused("Une ligne n'est plus dans la commande.", code="LIGNE_INCONNUE")
    made.line_key, made.label = source.line_key, source.label
    made.unit, made.factor = source.unit, source.factor
    return made


def create(
    *, establishment_id, supplier_id, currency, lines=(), due_on=None, **values
) -> PurchaseInvoice:
    lines = list(lines)
    with transaction.atomic():
        found = _orders(establishment_id, [row.get("order_id") for row in lines])
        supplier = Supplier.objects.get(pk=supplier_id)
        if supplier.status == Supplier.Status.MERGED:
            raise Refused("Cette fiche a été fusionnée.", code="FOURNISSEUR_INDISPONIBLE")
        if not supplier.places.filter(establishment_id=establishment_id).exists():
            raise Refused(
                f"{supplier.name} n'est pas ouvert à cet établissement.",
                code="FOURNISSEUR_INDISPONIBLE",
            )
        invoice = PurchaseInvoice(
            establishment=Establishment.objects.get(pk=establishment_id),
            supplier=supplier,
            currency=money.currency(currency).code,
            due_on=due_on or due_date(_term(supplier, lines), values["invoiced_on"]),
        )
        _apply(invoice, values)
        _signed(invoice)
        _save(invoice)
        _write(invoice, lines, found)
        audit.record("supplier_invoice.create", invoice, after=_trace(invoice))
        _moved(invoice, found.values())
    return invoice


def _trace(invoice) -> dict:
    return {
        "number": invoice.supplier_number,
        "supplier": invoice.supplier.name,
        "total": str(invoice.total),
        "currency": invoice.currency,
    }


def _moved(invoice, touched) -> None:
    """Les autres factures ouvertes de ces commandes se recalculent."""
    for order in touched:
        refresh(order, but=invoice)
    common.changed()


def update(invoice_id, *, expected_version, lines=None, **values) -> PurchaseInvoice:
    with transaction.atomic():
        asked = [row.get("order_id") for row in lines] if lines is not None else []
        place = PurchaseInvoice.objects.get(pk=invoice_id).establishment_id
        found = _orders(place, asked, _cited(invoice_id))
        invoice = _open(invoice_id, expected_version)
        before = _trace(invoice)
        if "invoiced_on" in values and not values.get("due_on"):
            term = _term(invoice.supplier, lines or [])
            values["due_on"] = due_date(term, values["invoiced_on"])
        _apply(invoice, values)
        if lines is not None:
            _write(invoice, list(lines), found)
        else:
            invoice.lines.update(matched=ZERO, gaps={}, credit=[])
        invoice.status, invoice.matched_at, invoice.asked_at = Status.ENTERED, None, None
        _touched(invoice)
        audit.record("supplier_invoice.edit", invoice, before=before, after=_trace(invoice))
        _moved(invoice, found.values())
    return invoice


def _touched(invoice) -> None:
    _signed(invoice)
    invoice.version += 1
    _save(invoice)


def attach(invoice_id, content) -> PurchaseInvoice:
    """Le document reçu, en PDF ou en photo ; il remplace le précédent."""
    body, content_type, extension = papers.checked(content)
    with transaction.atomic():
        invoice = _open(invoice_id)
        old = invoice.file
        invoice.file = files.store(
            body, name=f"facture-fournisseur.{extension}", content_type=content_type
        )
        _touched(invoice)
        if old:
            files.remove(old)
        audit.record("supplier_invoice.attach", invoice, after={"number": invoice.supplier_number})
        common.changed()
    return invoice


def delete(invoice_id) -> None:
    """Une saisie jamais rapprochée n'a rien produit ; ensuite, une facture se rejette."""
    with transaction.atomic():
        found = _orders(
            PurchaseInvoice.objects.get(pk=invoice_id).establishment_id, _cited(invoice_id)
        )
        invoice = _open(invoice_id)
        if invoice.matched_at:
            raise Refused(
                "Cette facture a été rapprochée : rejetez-la avec un motif.", code="FACTURE_FIGEE"
            )
        audit.record("supplier_invoice.delete", invoice, before=_trace(invoice))
        stored = invoice.file
        invoice.lines.all().delete()
        invoice.delete()
        if stored:
            files.remove(stored)
        for order in found.values():
            refresh(order)
        common.changed()


# Rapprocher.


def _judge(invoice) -> list:
    """Écrit le résultat de la comparaison sur chaque ligne, et l'état qui en découle."""
    checks = invoice_facts.compare(invoice)
    for check in checks:
        line = check.line
        line.expected_quantity, line.expected_price = check.quantity, check.price
        line.expected_tax_rate, line.matched = check.rate, check.matched
        line.gaps = {
            kind: {"net": str(gap["net"]), "gross": str(gap["gross"]), "over": gap["over"]}
            for kind, gap in check.gaps.items()
        }
        line.credit = [kind for kind in line.credit if _creditable(line, kind)]
        line.save()
    invoice.status = Status.GAP if any(check.over for check in checks) else Status.ENTERED
    return checks


def _creditable(line, kind) -> bool:
    return kind in line.gaps and Decimal(line.gaps[kind]["gross"]) > 0


def _locked(invoice_id, expected_version) -> PurchaseInvoice:
    place = PurchaseInvoice.objects.get(pk=invoice_id).establishment_id
    _orders(place, _cited(invoice_id))
    return _open(invoice_id, expected_version)


def _complete(invoice) -> None:
    if invoice.file_id is None:
        raise Refused("Joignez la facture reçue.", code="DOCUMENT_OBLIGATOIRE")
    if not written(invoice)["balanced"]:
        raise Refused(
            "Le total des lignes ne correspond pas au total de la facture.",
            code="TOTAL_DIFFERENT",
        )


def match(invoice_id, *, expected_version) -> PurchaseInvoice:
    """Compare la facture à la commande et à ce qui est reçu (12.5)."""
    with transaction.atomic():
        invoice = _locked(invoice_id, expected_version)
        _complete(invoice)
        checks = _judge(invoice)
        invoice.matched_at = timezone.now()
        invoice.version += 1
        invoice.save()
        audit.record(
            "supplier_invoice.match",
            invoice,
            after={"number": invoice.supplier_number, "status": invoice.status},
        )
        _unattended(invoice, checks)
        common.changed()
    return invoice


def _unattended(invoice, checks) -> bool:
    """« Facture conforme validée sans intervention », si l'organisation le veut (8.3)."""
    if invoice.status != Status.ENTERED or _blocked(invoice):
        return False
    if not parameters.get("purchasing.invoice_auto_approve", invoice.establishment_id):
        return False
    try:
        with transaction.atomic():
            _settle(invoice, checks, user_id=None)
    except Refused:  # Sans taux de change, une personne s'en occupe.
        invoice.refresh_from_db()
        return False
    return True


def refresh(order, *, but=None) -> None:
    """La commande, déjà verrouillée, a bougé : livraison, contrepassation, autre facture."""
    rows = (
        PurchaseInvoice.objects.select_for_update()
        .filter(status__in=PurchaseInvoice.OPEN, matched_at__isnull=False)
        .filter(pk__in=PurchaseInvoiceLine.objects.filter(order=order).values("invoice_id"))
        .exclude(pk=but.pk if but else None)
        .order_by("pk")
    )
    for invoice in rows:
        before = invoice.status
        checks = _judge(invoice)
        if invoice.status == before:
            continue
        invoice.version += 1
        invoice.save()
        if invoice.status == Status.GAP:
            continue
        # Les autres commandes de la facture ne sont pas verrouillées ici.
        alone = _cited(invoice.pk) == [order.pk]
        if not (alone and _unattended(invoice, checks)):
            _tell(invoice, "supplier_invoice.ready")


def uncovered(order) -> None:
    """Après une contrepassation : ce qui est payé doit rester reçu (7.6), ou être en route pour
    remplacer un retour."""
    gone = invoice_facts.taken([order.pk], settled=True)
    got = invoice_facts.arrived(invoice_facts.valid_receipts([order.pk]))
    coming = defaultdict(Decimal)
    for row in progress.replaced([order.pk]):
        coming[(order.pk, row.receipt_line.line_key)] += row.gone
    for key, quantity in gone.items():
        have = sum((part.quantity for part in got.get(key, [])), coming[key])
        if not isinstance(key[1], str) and quantity > have:
            raise Refused(
                "Une facture contrôlée couvre cette réception : la correction passe par un "
                "retour au fournisseur.",
                code="RECEPTION_DEJA_FACTUREE",
            )
    refresh(order)


# Décider.


def _blocked(invoice) -> bool:
    """Bloqué pour factures : elles attendent, quel que soit le rapprochement (RG-FFO-08)."""
    supplier = invoice.supplier
    return supplier.status == Supplier.Status.BLOCKED and supplier.block_invoices


def _matched(invoice) -> None:
    if _blocked(invoice):
        raise Refused(
            f"Les factures de {invoice.supplier.name} sont bloquées : "
            f"{invoice.supplier.block_reason}",
            code="FOURNISSEUR_BLOQUE",
        )
    if invoice.matched_at is None:
        raise Refused("Rapprochez d'abord la facture.", code="RAPPROCHEMENT_REQUIS")
    _complete(invoice)


def _choose(checks, credits) -> None:
    """Retient les écarts pour lesquels un avoir est attendu."""
    if credits is None:
        return
    asked = {str(row["line_id"]): row["kinds"] for row in credits}
    for check in checks:
        line = check.line
        kinds = asked.pop(str(line.pk), [])
        if any(not _creditable(line, kind) for kind in kinds):
            raise Refused(f"{line.label} : il n'y a pas d'avoir à demander.", code="CHOIX_INCONNU")
        line.credit = sorted(set(kinds))
        line.save()
    if asked:
        raise Refused("Une ligne n'est plus dans la facture.", code="LIGNE_INCONNUE")


def _left(checks) -> dict:
    """{nature: [libellés]} des écarts hors tolérance sans avoir demandé."""
    found = {}
    for check in checks:
        for kind in check.over:
            if kind not in check.line.credit:
                found.setdefault(kind, []).append(check.line.label)
    return found


def approve(invoice_id, *, expected_version, credits=None) -> PurchaseInvoice:
    """Bonne à payer, pour sa part justifiée si un avoir est attendu (8.3 et 8.4)."""
    with transaction.atomic():
        invoice = _locked(invoice_id, expected_version)
        _matched(invoice)
        checks = _judge(invoice)
        _choose(checks, credits)
        left = _left(checks)
        if left:
            names = ", ".join(dict.fromkeys(label for rows in left.values() for label in rows))
            raise Refused(
                f"Écart à traiter : {names}. Demandez un avoir, ou l'accord d'un responsable.",
                code="ECART_NON_ACCEPTE",
            )
        _settle(invoice, checks, user_id=current().user_id)
        common.changed()
    return invoice


def ask(invoice_id, *, expected_version, credits=None) -> PurchaseInvoice:
    """Demande à un responsable d'accepter les écarts qui restent."""
    with transaction.atomic():
        invoice = _locked(invoice_id, expected_version)
        _matched(invoice)
        checks = _judge(invoice)
        _choose(checks, credits)
        _acceptable(checks)
        amount, main = _weight(invoice, checks)
        told = 0
        for member in notifications.holders(ACCEPT, invoice.establishment_id):
            limit = rights.for_membership(member.pk).limit(ACCEPT, invoice.establishment_id)
            if str(member.user_id) not in invoice.authors and (limit is None or amount <= limit):
                notifications.notify(
                    member.pk, "supplier_invoice.variance_asked", **_params(invoice)
                )
                told += 1
        if not told:
            raise Refused(
                f"Personne d'autre ne peut accepter un écart de {amount} {main} ici : le plafond "
                "se règle dans les rôles.",
                code="AUCUN_RESPONSABLE",
            )
        invoice.asked_at = timezone.now()
        invoice.version += 1
        invoice.save()
        audit.record(
            "supplier_invoice.ask_variance", invoice, after={"number": invoice.supplier_number}
        )
        common.changed()
    return invoice


def _weight(invoice, checks) -> tuple[Decimal, str]:
    """Écarts à accepter, taxes comprises, dans la devise de l'établissement : ce que le plafond
    limite."""
    amount = sum(
        (
            abs(Decimal(check.line.gaps[kind]["gross"]))
            for check in checks
            for kind in check.over
            if kind not in check.line.credit
        ),
        ZERO,
    )
    rate, main = common.rate_on(invoice.establishment, invoice.currency, invoice.invoiced_on)
    return money.quantize(amount * rate, main), main


def _acceptable(checks) -> None:
    left = _left(checks)
    if not left:
        raise Refused("Aucun écart n'est à accepter.", code="ACCORD_INUTILE")
    alone = [label for kind in invoice_facts.CREDIT_ONLY for label in left.get(kind, [])]
    if alone:
        raise Refused(
            f"Pas reçu ou pas commandé : {', '.join(dict.fromkeys(alone))}. Demandez un avoir, "
            "ou attendez la livraison.",
            code="ECART_NON_ACCEPTE",
        )


def accept_variance(
    invoice_id, *, expected_version, reason, limit, credits=None
) -> PurchaseInvoice:
    """Une autre personne accepte les écarts, dans son plafond (RG-FFO-03). `limit` : dans la
    devise de l'établissement ; vide, sans plafond."""
    reason = orders._reason(reason)
    with transaction.atomic():
        invoice = _locked(invoice_id, expected_version)
        if str(current().user_id) in invoice.authors:
            raise Refused(
                "Vous avez saisi cette facture : une autre personne accepte ses écarts.",
                code="AUTO_APPROBATION",
            )
        _matched(invoice)
        checks = _judge(invoice)
        _choose(checks, credits)
        _acceptable(checks)
        amount, main = _weight(invoice, checks)
        if limit is not None and amount > limit:
            raise Refused(
                f"L'écart, {amount} {main}, dépasse votre plafond.",
                code="PLAFOND_DEPASSE",
            )
        invoice.variance_by_id, invoice.variance_reason = current().user_id, reason
        audit.record(
            "supplier_invoice.accept_variance",
            invoice,
            after={
                "number": invoice.supplier_number,
                "amount": str(amount),
                "currency": main,
                "reason": reason,
            },
        )
        _settle(invoice, checks, user_id=current().user_id)
        _tell(invoice, "supplier_invoice.accepted")
        common.changed()
    return invoice


def _settle(invoice, checks, *, user_id) -> None:
    """La facture se fige, avec le taux de sa date (RG-FFO-04 et 07)."""
    invoice.disputed = invoice_facts.disputed([check.line for check in checks], invoice.currency)
    if invoice.disputed >= invoice.total:
        raise Refused(
            "Rien n'est à payer pour l'instant : attendez la livraison, ou rejetez la facture.",
            code="RIEN_A_PAYER",
        )
    invoice.exchange_rate, invoice.base_currency = common.rate_on(
        invoice.establishment, invoice.currency, invoice.invoiced_on
    )
    invoice.status, invoice.approved_at = Status.PAYABLE, timezone.now()
    invoice.approved_by_id = user_id
    invoice.version += 1
    invoice.save()
    accepted = sum(
        (
            Decimal(gap["net"])
            for check in checks
            for kind, gap in check.line.gaps.items()
            if kind not in check.line.credit
        ),
        ZERO,
    )
    facts = {
        "number": invoice.supplier_number,
        "total": str(money.quantize(invoice.total, invoice.currency)),
        "disputed": str(invoice.disputed),
        "accepted_variance": str(money.quantize(accepted, invoice.currency)),
        "currency": invoice.currency,
    }
    audit.record("supplier_invoice.approve", invoice, after=facts)
    domain_events.publish(
        "purchasing.supplier_invoice_approved",
        {
            **facts,
            "invoice_id": str(invoice.pk),
            "establishment_id": str(invoice.establishment_id),
            "supplier_id": str(invoice.supplier_id),
            "invoiced_on": invoice.invoiced_on.isoformat(),
            "due_on": invoice.due_on.isoformat(),
            "exchange_rate": str(invoice.exchange_rate),
            "base_currency": invoice.base_currency,
            "exchange_gap": str(
                money.quantize(
                    invoice_facts.exchange_gap(checks, invoice.exchange_rate),
                    invoice.base_currency,
                )
            ),
        },
        producer="purchasing",
    )


def reject(invoice_id, *, expected_version, reason) -> PurchaseInvoice:
    """Renvoyée au fournisseur : son numéro et ses quantités redeviennent libres."""
    reason = orders._reason(reason)
    with transaction.atomic():
        place = PurchaseInvoice.objects.get(pk=invoice_id).establishment_id
        found = _orders(place, _cited(invoice_id))
        invoice = _open(invoice_id, expected_version)
        before = invoice.status
        invoice.status, invoice.rejection_reason = Status.REJECTED, reason
        invoice.rejected_by_id = current().user_id
        invoice.version += 1
        invoice.save()
        audit.record(
            "supplier_invoice.reject",
            invoice,
            before={"status": before},
            after={"number": invoice.supplier_number, "reason": reason},
        )
        _moved(invoice, found.values())
    return invoice


# Règlement, à titre d'information (8.5).


def record_payment(
    invoice_id, *, expected_version, paid_on, method, reference=""
) -> PurchaseInvoice:
    with transaction.atomic():
        invoice = common.locked(PurchaseInvoice, invoice_id, expected_version)
        if invoice.status != Status.PAYABLE:
            raise Refused("Seule une facture bonne à payer se règle.", code="FACTURE_FIGEE")
        if paid_on > movements.day_of(invoice.establishment_id):
            raise Refused("Le règlement ne peut pas être à venir.", code="DATE_INVALIDE")
        invoice.paid_amount = credit_facts.balance(invoice).due
        if not invoice.paid_amount:
            raise Refused(
                "Rien n'est à payer : des avoirs couvrent la facture.", code="RIEN_A_PAYER"
            )
        invoice.status, invoice.paid_on = Status.PAID, paid_on
        invoice.payment_method, invoice.payment_reference = method, reference.strip()
        invoice.paid_by_id = current().user_id
        invoice.version += 1
        invoice.save()
        audit.record(
            "supplier_invoice.record_payment",
            invoice,
            after={
                "number": invoice.supplier_number,
                "paid_on": paid_on.isoformat(),
                "amount": str(invoice.paid_amount),
                "method": method,
                "reference": invoice.payment_reference,
            },
        )
        common.changed()
    return invoice


def cancel_payment(invoice_id, *, expected_version, reason) -> PurchaseInvoice:
    """Règlement noté par erreur : la facture revient à l'échéancier."""
    reason = orders._reason(reason)
    with transaction.atomic():
        invoice = common.locked(PurchaseInvoice, invoice_id, expected_version)
        if invoice.status != Status.PAID:
            raise Refused("Cette facture n'est pas réglée.", code="FACTURE_FIGEE")
        before = {
            "paid_on": invoice.paid_on.isoformat(),
            "method": invoice.payment_method,
            "reference": invoice.payment_reference,
        }
        invoice.status, invoice.paid_on, invoice.paid_by = Status.PAYABLE, None, None
        invoice.payment_method, invoice.payment_reference = "", ""
        invoice.paid_amount = None
        invoice.version += 1
        invoice.save()
        audit.record(
            "supplier_invoice.cancel_payment",
            invoice,
            before=before,
            after={"number": invoice.supplier_number, "reason": reason},
        )
        common.changed()
    return invoice


# Prévenir.


def _params(invoice) -> dict:
    return {"number": invoice.supplier_number, "supplier": invoice.supplier.name}


def _tell(invoice, kind) -> None:
    """La dernière personne qui a saisi la facture."""
    if invoice.authors[-1] == str(current().user_id):
        return
    member = Membership.objects.filter(
        user_id=invoice.authors[-1], status=Membership.Status.ACTIVE
    ).first()
    if member:
        notifications.notify(member.pk, kind, **_params(invoice))

"""Commandes et leurs versions (spécifications, section 5 ; décision 0062).

Une version se prépare en brouillon, se fige à la soumission, puis entre en vigueur à l'accord et
remplace la précédente, qui reste lisible. Tant que l'accord manque, l'ancienne reste valable.
"""

import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import approvals, audit, domain_events, sequences
from apps.inventory.models import StockStatus
from apps.inventory.services import items as stock_items
from apps.inventory.services import movements, warehouses
from apps.socle.services import money, taxes

from ..models import (
    Department,
    ListStatus,
    PaymentTerm,
    PurchaseOrder,
    PurchaseOrderFee,
    PurchaseOrderLine,
    PurchaseOrderSending,
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseTax,
    SupplierItem,
)
from . import common, lists, progress, suppliers, supplies

KIND = SEQUENCE = "purchase_order"
Status, Content = PurchaseOrder.Status, PurchaseOrderVersion.Status
CONTACT = ("contact_name", "contact_email", "contact_phone")
ORDER_FIELDS = {*CONTACT, "internal_note"}
VERSION_FIELDS = {"warehouse_id", "payment_term_id", "expected_on", "note"}
ZERO, MAX_LINES = Decimal(0), 200


# Lecture.


def of_place(establishment_id):
    return PurchaseOrder.objects.filter(establishment_id=establishment_id)


def current_of(order) -> PurchaseOrderVersion | None:
    return order.versions.filter(status=Content.CURRENT).first()


def open_of(order) -> PurchaseOrderVersion | None:
    """Version en préparation ou en attente d'accord ; une seule à la fois (RG-BCO-08)."""
    return order.versions.filter(status__in=PurchaseOrderVersion.OPEN).first()


def pending(establishment_id) -> list[str]:
    found = of_place(establishment_id).filter(status__in=PurchaseOrder.ONGOING).count()
    return [f"{found} commande(s) en approbation ou pas encore soldée(s)"] if found else []


def late(rows, today):
    """La date promise remplace la date prévue dans le calcul du retard (5.3, 10.1)."""
    return rows.filter(
        Q(promised_on__lt=today)
        | Q(promised_on=None, versions__status=Content.CURRENT, versions__expected_on__lt=today),
        status__in=PurchaseOrder.LIVE,
    ).distinct()


def place_uses(warehouse) -> list[str]:
    """Un dépôt attendu par une commande ne s'archive pas."""
    found = PurchaseOrderVersion.objects.filter(
        warehouse=warehouse,
        order__direct=False,  # Déjà entré en stock.
        status__in=(Content.CURRENT, *PurchaseOrderVersion.OPEN),
        order__status__in=(Status.DRAFT, *PurchaseOrder.ONGOING),
    )
    return ["une commande doit y être livrée"] if found.exists() else []


def unit_uses(item) -> list[str]:
    """Une quantité commandée se compte dans l'unité de stock."""
    used = PurchaseOrderLine.objects.filter(stock_item=item).exists()
    return ["une commande le contient"] if used else []


def merged(keep, drop) -> None:
    """L'historique suit la fiche gardée (RG-FOU-07) ; les bons déjà produits ne changent pas."""
    PurchaseOrder.objects.filter(supplier=drop).update(supplier=keep, version=F("version") + 1)


# Contenu.


@dataclass
class Draft:
    """Ce qu'il faut pour écrire les lignes d'une version, lu une seule fois."""

    order: PurchaseOrder
    # Lignes et taxes de la version en vigueur : elles gardent leur conversion et leur taux.
    base: dict = field(default_factory=dict)
    base_taxes: dict = field(default_factory=dict)
    items: dict = field(default_factory=dict)
    supplies: dict = field(default_factory=dict)
    taxes: dict = field(default_factory=dict)
    departments: dict = field(default_factory=dict)

    @classmethod
    def load(cls, order, lines):
        found = cls(order)
        valid = current_of(order)
        if valid:
            found.base = {str(line.line_key): line for line in valid.lines.all()}
            for row in [*found.base.values(), *valid.fees.all()]:
                if row.tax_id:
                    found.base_taxes[str(row.tax_id)] = _copied_tax(row)
        kept = {str(line.stock_item_id): line.stock_item for line in found.base.values()}
        ids = {str(row["stock_item_id"]) for row in lines if row.get("stock_item_id")}
        # Un article archivé depuis reste sur la ligne déjà approuvée, pas sur une nouvelle.
        found.items = {
            **{pk: item for pk, item in kept.items() if item},
            **stock_items.known(order.establishment_id, ids - set(kept)),
        }
        sold = SupplierItem.objects.filter(
            supplier_id=order.supplier_id, stock_item_id__in=ids, status=ListStatus.ACTIVE
        ).select_related("supplier", "stock_item")
        found.supplies = {str(line.stock_item_id): line for line in supplies.attach(sold)}
        found.taxes = {
            str(tax.pk): tax for tax in PurchaseTax.objects.filter(status=ListStatus.ACTIVE)
        }
        found.departments = {
            str(row.pk): row
            for row in Department.objects.filter(establishment_id=order.establishment_id)
        }
        return found

    def tax(self, tax_id) -> dict:
        if tax_id is None:
            return {"tax_id": None, "tax_name": "", "tax_rate": ZERO, "tax_recoverable": False}
        if str(tax_id) in self.base_taxes:
            return self.base_taxes[str(tax_id)]
        tax = self.taxes.get(str(tax_id))
        if tax is None:
            raise Refused("Taxe d'achat inconnue ou archivée.", code="CHOIX_INCONNU")
        return {
            "tax_id": tax.pk,
            "tax_name": tax.name,
            "tax_rate": tax.rate,
            "tax_recoverable": tax.recoverable,
        }


def _copied_tax(row) -> dict:
    return {name: getattr(row, name) for name in ("tax_id", "tax_name", "tax_rate")} | {
        "tax_recoverable": row.tax_recoverable
    }


def last_price(order, item, factor) -> Decimal | None:
    """Dernier prix accordé à ce fournisseur, ramené à cette unité d'achat (3.4)."""
    line = (
        PurchaseOrderLine.objects.filter(
            stock_item=item,
            version__status=Content.CURRENT,
            version__order__supplier_id=order.supplier_id,
            version__order__currency=order.currency,
            version__order__status__in=(*PurchaseOrder.LIVE, Status.CLOSED),
            unit_price__isnull=False,
        )
        .exclude(version__order=order)
        .order_by("-version__approved_at")
        .first()
    )
    if line is None:
        return None
    return (line.unit_price / line.factor * factor).quantize(supplies.PRECISION)


def _line(draft, position, row, today) -> PurchaseOrderLine:
    order, label = draft.order, (row.get("label") or "").strip()
    key = str(row.get("line_key") or "")
    base = draft.base.get(key)
    item = draft.items.get(str(row["stock_item_id"])) if row.get("stock_item_id") else None
    if base and str(base.stock_item_id or "") != str(row.get("stock_item_id") or ""):
        raise Refused(
            "Retirez la ligne et ajoutez-en une autre pour changer d'article.",
            code="COMMANDE_FIGEE",
        )
    quantity, price = row["quantity"], row.get("unit_price")
    if quantity <= 0 or (price is not None and price < 0):
        raise Refused("Une quantité est plus grande que zéro.", code="QUANTITE_INVALIDE")
    made = PurchaseOrderLine(
        line_key=key or uuid.uuid4(),
        position=position,
        stock_item=item,
        label=item.name if item else label,
        quantity=quantity,
        unit=(row.get("unit") or "").strip(),
        unit_price=price,
        discount_percent=row.get("discount_percent") or ZERO,
        expected_on=row.get("expected_on"),
        **draft.tax(row.get("tax_id")),
    )
    if item is None:
        if not label:
            raise Refused("Une ligne libre porte un libellé.", code="COMMANDE_INCOMPLETE")
        department = row.get("department_id")
        if department and str(department) not in draft.departments:
            raise Refused("Service inconnu.", code="CHOIX_INCONNU")
        made.department_id = department
        return made
    supply = draft.supplies.get(str(item.pk))
    if row.get("by_stock_unit"):
        # Acheté au kilo ou à la pièce, sans conditionnement.
        made.unit, made.factor = "", Decimal(1)
    elif base:
        made.unit, made.factor, made.reference = base.unit, base.factor, base.reference
        made.label = base.label
    elif supply:
        made.unit, made.factor = supply.purchase_unit, supply.factor
        made.reference = supply.reference
    else:
        made.unit, made.factor = item.purchase_unit, item.purchase_factor or Decimal(1)
    # Un prix convenu vaut pour un conditionnement précis.
    if supply and (supply.purchase_unit, supply.factor) == (made.unit, made.factor):
        found = supplies.best(supply, quantity, today, order.currency)
        made.agreed_price = found.price if found else None
    if price is None:
        made.unit_price = (
            made.agreed_price
            if made.agreed_price is not None
            else last_price(order, item, made.factor)
        )
    return made


def _write(version, lines, fees) -> None:
    """Remplace les lignes et les frais d'un brouillon, puis refait ses totaux (Socle, 4.3)."""
    order = version.order
    if len(lines) > MAX_LINES:
        raise Refused(
            f"Une commande compte au plus {MAX_LINES} lignes.", code="COMMANDE_TROP_LONGUE"
        )
    known = {
        str(key)
        for key in PurchaseOrderLine.objects.filter(version__order=order).values_list(
            "line_key", flat=True
        )
    }
    # Une clé inconnue de la commande n'est pas reprise : la ligne est nouvelle.
    lines = [
        {**row, "line_key": row.get("line_key") if str(row.get("line_key")) in known else None}
        for row in lines
    ]
    keys = [str(row["line_key"]) for row in lines if row["line_key"]]
    if len(keys) != len(set(keys)):
        raise Refused("Une ligne apparaît deux fois.", code="LIGNE_EN_DOUBLE")
    draft, today = Draft.load(order, lines), movements.day_of(order.establishment_id)
    rows = [_line(draft, position, row, today) for position, row in enumerate(lines, start=1)]
    for position, row in enumerate(fees, start=1):
        if row["amount"] <= 0:
            raise Refused("Des frais sont plus grands que zéro.", code="MONTANT_INVALIDE")
        rows.append(
            PurchaseOrderFee(
                position=position,
                kind=row["kind"],
                amount=money.quantize(row["amount"], order.currency),
                **draft.tax(row.get("tax_id")),
            )
        )
    result = taxes.calculate(
        [_basket(row) for row in rows],
        establishment_id=order.establishment_id,
        currency=order.currency,
        on_date=today,
    )
    version.lines.all().delete()
    version.fees.all().delete()
    for row, figures in zip(rows, result["lines"], strict=True):
        row.version = version
        row.total_ht = figures["total_ht"]
        row.total_tax = figures["total"] - figures["total_ht"]
        row.save()
    version.total_ht, version.total_tax = result["total_ht"], result["total_tax"]
    version.total = result["total"]


def _basket(row) -> taxes.Line:
    fee = isinstance(row, PurchaseOrderFee)
    copied = {
        "code": str(row.tax_id),
        "name": row.tax_name,
        "kind": taxes.Kind.PERCENT,
        "mode": taxes.Mode.ADDED,
        "rate": row.tax_rate,
    }
    return taxes.Line(
        quantity=Decimal(1) if fee else row.quantity,
        unit_price=row.amount if fee else row.unit_price or ZERO,
        discount_percent=ZERO if fee else row.discount_percent,
        taxes=[copied] if row.tax_id else [],
    )


def _contents(version) -> tuple[list, list]:
    """Lignes et frais d'une version, tels qu'une personne les saisirait."""
    line_fields = (
        "line_key stock_item_id department_id label quantity unit unit_price discount_percent "
        "tax_id expected_on"
    ).split()
    return (
        [{f: getattr(row, f) for f in line_fields} for row in version.lines.order_by("position")],
        [
            {f: getattr(row, f) for f in ("kind", "amount", "tax_id")}
            for row in version.fees.order_by("position")
        ],
    )


def _header(order, version, values) -> None:
    """Pose les champs d'en-tête donnés ; une valeur gardée n'est pas revérifiée."""
    if values.get("warehouse_id") and values["warehouse_id"] != version.warehouse_id:
        warehouses.known(order.establishment_id, values["warehouse_id"])
    if values.get("payment_term_id") and values["payment_term_id"] != version.payment_term_id:
        lists.known(PaymentTerm, values["payment_term_id"])
    for name in VERSION_FIELDS & set(values):
        value = values[name]
        setattr(version, name, value.strip() if isinstance(value, str) else value)
    _details(order, values)


def _details(order, values) -> None:
    for name in ORDER_FIELDS & set(values):
        setattr(order, name, (values[name] or "").strip())


def _contact(supplier) -> dict:
    """Le contact principal reçoit les commandes (3.1)."""
    row = supplier.contacts.order_by("-is_primary", "position").first()
    if row is None:
        return dict.fromkeys(CONTACT, "")
    return {
        "contact_name": row.name,
        "contact_phone": row.phone,
        "contact_email": row.email
        or next((c.email for c in supplier.contacts.order_by("position") if c.email), ""),
    }


def _from_supplier(order, version, supplier) -> None:
    """Contact, conditions et délai proposés par la fiche (3.1)."""
    _details(order, _contact(supplier))
    version.payment_term_id = supplier.payment_term_id
    version.expected_on = None
    if supplier.lead_time_days is not None:
        version.expected_on = movements.day_of(order.establishment_id) + timedelta(
            days=supplier.lead_time_days
        )


# Écriture.


def _locked(order_id, expected_version=None) -> PurchaseOrder:
    return common.locked(PurchaseOrder, order_id, expected_version)


def _touch(order) -> None:
    order.version += 1
    order.save()
    _followed(order)
    common.changed()


def _followed(order) -> None:
    """Les demandes reprises dans cette commande avancent avec elle (4.3)."""
    from . import requests

    requests.refresh(order)


def _trace(order, version) -> dict:
    return {
        "number": order.number,
        "version": version.number,
        "supplier": str(order.supplier_id),
        "currency": order.currency,
        "total": str(version.total),
        "lines": version.lines.count(),
    }


def _publish(kind, order, version, **extra) -> None:
    domain_events.publish(
        f"purchasing.{kind}",
        {
            "order_id": str(order.pk),
            "establishment_id": str(order.establishment_id),
            "number": order.number,
            "version": version.number,
            "supplier_id": str(order.supplier_id),
            "currency": order.currency,
            "total": str(money.quantize(version.total, order.currency)),
            **extra,
        },
        producer="purchasing",
    )


def create(
    *, establishment_id, supplier_id, currency="", lines=(), fees=(), direct=False, **values
) -> PurchaseOrder:
    with transaction.atomic():
        supplier = suppliers.available(establishment_id, supplier_id)
        hotel = Establishment.objects.get(pk=establishment_id)
        order = PurchaseOrder(
            establishment=hotel,
            supplier=supplier,
            currency=money.currency(currency or supplier.currency or hotel.main_currency).code,
            buyer_id=current().user_id,
            direct=direct,
        )
        version = PurchaseOrderVersion(
            authors=[str(current().user_id)],
            warehouse=warehouses.serving(establishment_id),
        )
        _from_supplier(order, version, supplier)
        _header(order, version, values)
        order.save()
        version.order = order
        version.save()
        _write(version, list(lines), list(fees))
        version.save()
        audit.record("purchase_order.create", order, after=_trace(order, version))
        common.changed()
    return order


def _draft(order) -> PurchaseOrderVersion:
    version = open_of(order)
    if version is None or version.status != Content.DRAFT:
        raise Refused(
            "Cette commande est figée : préparez une nouvelle version."
            if order.status in PurchaseOrder.LIVE and version is None
            else "Cette commande n'est pas en brouillon.",
            code="COMMANDE_FIGEE",
        )
    return version


def _ordinary(order) -> None:
    """Un achat direct est déjà payé et en stock : son contenu ne change plus."""
    if order.direct:
        raise Refused(
            "Un achat direct ne se modifie pas : annulez-le et saisissez-le de nouveau.",
            code="ACHAT_DIRECT",
        )


def update(order_id, *, expected_version, lines=None, fees=None, **changes) -> PurchaseOrder:
    """Modifie le brouillon en cours : la première version, ou la suivante."""
    with transaction.atomic():
        order = _locked(order_id, expected_version)
        _ordinary(order)
        version = _draft(order)
        before = _trace(order, version)
        supplier_id = changes.pop("supplier_id", None) or order.supplier_id
        currency = changes.pop("currency", "") or order.currency
        moved = supplier_id != order.supplier_id
        if moved or currency.upper() != order.currency:
            if current_of(order):
                raise Refused(
                    "Le fournisseur et la devise d'une commande approuvée ne changent pas :"
                    " annulez-la et faites-en une autre.",
                    code="COMMANDE_FIGEE",
                )
            if moved:
                order.supplier = suppliers.available(order.establishment_id, supplier_id)
                _from_supplier(order, version, order.supplier)
            order.currency = money.currency(currency).code
        _header(order, version, changes)
        kept_lines, kept_fees = _contents(version)
        # Avant les lignes : elles se calculent chez le nouveau fournisseur, dans la devise.
        _touch(order)
        version.order = order
        _write(
            version,
            kept_lines if lines is None else list(lines),
            kept_fees if fees is None else list(fees),
        )
        version.authors = sorted({*version.authors, str(current().user_id)})
        version.save()
        _followed(order)  # Une ligne réduite ou retirée libère la demande.
        audit.record("purchase_order.edit", order, before=before, after=_trace(order, version))
    return order


def delete(order_id) -> None:
    """Seulement une commande jamais soumise : elle n'a pas de numéro (5.2)."""
    from . import requests

    with transaction.atomic():
        order = _locked(order_id)
        if order.status != Status.DRAFT or order.number:
            raise Refused("Cette commande a déjà été soumise : annulez-la.", code="COMMANDE_FIGEE")
        version = open_of(order)
        audit.record("purchase_order.delete", order, before=_trace(order, version))
        requests.release(order)
        _erase(version)
        order.delete()
        common.changed()


def _erase(version) -> None:
    version.lines.all().delete()
    version.fees.all().delete()
    version.delete()


def _complete(order, version) -> None:
    """RG-BCO-01 : ce qui manque, dit en une fois."""
    lines = list(version.lines.select_related("stock_item", "tax").order_by("position"))
    missing = []
    if not lines:
        missing.append("ajoutez au moins une ligne")
    stocked = [line for line in lines if line.stock_item_id]
    if stocked and version.warehouse_id is None:
        missing.append("choisissez le dépôt de livraison")
    elif version.warehouse_id and version.warehouse.status != StockStatus.ACTIVE:
        missing.append("le dépôt de livraison est archivé")
    unpriced = [line.label for line in lines if line.unit_price is None]
    if unpriced:
        missing.append(f"indiquez le prix de : {', '.join(unpriced)}")
    orphans = [line.label for line in lines if not line.stock_item_id and not line.department_id]
    if orphans:
        missing.append(f"indiquez le service pour : {', '.join(orphans)}")
    valid = current_of(order)
    kept = set(valid.lines.values_list("line_key", flat=True)) if valid else set()
    gone = [
        line.label
        for line in stocked
        if line.stock_item.status != StockStatus.ACTIVE and line.line_key not in kept
    ]
    if gone:
        missing.append(f"article archivé : {', '.join(gone)}")
    if missing:
        raise Refused(f"Commande incomplète : {' ; '.join(missing)}.", code="COMMANDE_INCOMPLETE")


def submit(order_id, *, expected_version) -> PurchaseOrder:
    """Numérote, fige et ouvre le circuit (12.2). Tout est annulé si un contrôle échoue."""
    from . import requests

    with transaction.atomic():
        order = _locked(order_id, expected_version)
        version = _draft(order)
        supplier = order.supplier
        # Un achat direct soumis de nouveau a déjà eu lieu : rien ne sert de le recontrôler.
        if not (order.direct and order.number):
            suppliers.available(order.establishment_id, order.supplier_id)
            _complete(order, version)
        valid = current_of(order)
        if valid and not differences(valid, version):
            raise Refused("Cette version ne change rien à la commande.", code="VERSION_IDENTIQUE")
        progress.covers(order, version)
        requests.check(order, version)
        hotel = Establishment.objects.get(pk=order.establishment_id)
        if not order.number:
            order.number = sequences.take(order.establishment_id, SEQUENCE)[0]
        converted = money.convert(version.total, order.currency, hotel.main_currency)
        version.exchange_rate = converted["rate"]
        version.base_currency = converted["currency"]
        version.base_total = converted["amount"]
        version.submitted_at = timezone.now()
        version.status = Content.PENDING
        version.save()
        if valid is None:
            order.status = Status.PENDING
        approvals.submit(
            KIND,
            establishment_id=order.establishment_id,
            object_id=order.pk,
            reference=order.number,
            title=f"{supplier.name} (achat direct)" if order.direct else supplier.name,
            amount=version.base_total,
            currency=version.base_currency,
            authors=version.authors,
            version=version.number,
        )
        _touch(order)
        audit.record("purchase_order.submit", order, after=_trace(order, version))
        _publish("order_submitted", order, version)
    return order


def decided(approval) -> None:
    """Réponse du circuit, dans la transaction du dernier accord ou du refus."""
    from . import order_documents

    order = _locked(approval.object_id)
    version = order.versions.get(number=approval.object_version, status=Content.PENDING)
    if approval.status != approvals.Status.APPROVED:
        # Refusée ou renvoyée : elle se corrige et recommence le circuit (RG-APP-03).
        version.status = Content.DRAFT
        version.save()
        if current_of(order) is None:
            order.status = Status.DRAFT
        _touch(order)
        return
    # Une livraison a pu arriver pendant le circuit : le déjà reçu se recontrôle (12.3).
    progress.covers(order, version)
    replaced = current_of(order)
    if replaced:
        replaced.status = Content.REPLACED
        replaced.save()
    version.status, version.approved_at = Content.CURRENT, timezone.now()
    # Une nouvelle version doit repartir chez le fournisseur (5.4).
    order.status = Status.APPROVED
    if not order.direct:  # Rien à envoyer : le reçu et le bon de réception suffisent.
        version.document = order_documents.keep(order, version)
    version.save()
    _touch(order)
    audit.record("purchase_order.approved", order, after=_trace(order, version))
    _publish("order_approved", order, version, replaces=replaced.number if replaced else None)
    close_if_received(order)


def _live(order) -> PurchaseOrderVersion:
    if order.status not in PurchaseOrder.LIVE:
        raise Refused("Cette commande n'est pas approuvée.", code="COMMANDE_NON_APPROUVEE")
    return current_of(order)


def revise(order_id, *, expected_version) -> PurchaseOrder:
    """Prépare la version suivante, préremplie (5.4) ; l'actuelle reste valable."""
    with transaction.atomic():
        order = _locked(order_id, expected_version)
        valid = _live(order)
        if open_of(order):
            raise Refused(
                "Une nouvelle version est déjà en préparation ou en attente.",
                code="VERSION_EN_ATTENTE",
            )
        last = order.versions.order_by("-number").first()
        version = PurchaseOrderVersion.objects.create(
            order=order,
            number=last.number + 1,
            authors=[str(current().user_id)],
            **{name: getattr(valid, name) for name in VERSION_FIELDS},
        )
        _write(version, *_contents(valid))
        version.save()
        _touch(order)
        audit.record("purchase_order.revise", order, after=_trace(order, version))
    return order


def _drop(order, version) -> None:
    """Un brouillon jamais soumis disparaît ; ce qui a été soumis reste lisible."""
    if version.submitted_at is None:
        _erase(version)
        return
    approvals.cancel(KIND, order.pk)
    version.status = Content.DROPPED
    version.save()


def drop_revision(order_id) -> PurchaseOrder:
    """Abandonne la nouvelle version ; la commande continue telle qu'approuvée."""
    with transaction.atomic():
        order = _locked(order_id)
        version = open_of(order)
        if version is None or current_of(order) is None:
            raise Refused("Aucune nouvelle version n'est en cours.", code="COMMANDE_FIGEE")
        audit.record("purchase_order.drop_revision", order, before=_trace(order, version))
        _drop(order, version)
        _touch(order)
        close_if_received(order)
    return order


def set_details(order_id, *, expected_version, **values) -> PurchaseOrder:
    """Contact et note interne : aucun montant engagé, donc pas de nouvelle version (5.4)."""
    with transaction.atomic():
        order = _locked(order_id, expected_version)
        _ongoing(order)
        # Le journal dit ce qui a changé, sans recopier l'e-mail ni le téléphone.
        changed = sorted(n for n in ORDER_FIELDS & set(values) if values[n] != getattr(order, n))
        _details(order, values)
        _touch(order)
        audit.record("purchase_order.details", order, after={"changed": changed})
    return order


def _ongoing(order) -> None:
    if order.status in (Status.CLOSED, Status.CANCELLED):
        raise Refused("Cette commande est soldée ou annulée.", code="COMMANDE_FIGEE")


def confirm(order_id, *, expected_version, promised_on, supplier_reference="") -> PurchaseOrder:
    """Réponse du fournisseur ; la première date promise reste visible (5.3)."""
    with transaction.atomic():
        order = _locked(order_id, expected_version)
        _live(order)
        fields = ("promised_on", "first_promised_on", "supplier_reference")
        before = {name: common.plain(getattr(order, name)) for name in fields}
        order.promised_on = promised_on
        order.first_promised_on = order.first_promised_on or promised_on
        order.supplier_reference = supplier_reference.strip()
        _touch(order)
        after = {name: common.plain(getattr(order, name)) for name in fields}
        audit.record("purchase_order.confirm", order, before=before, after=after)
    return order


def _reason(text) -> str:
    text = text.strip()
    if not text:
        raise Refused("Dites pourquoi en quelques mots.", code="MOTIF_REQUIS")
    return text


def _finish(order, status, reason, event) -> None:
    before = order.status
    version = current_of(order) or order.versions.order_by("-number").first()
    order.status, order.closing_reason = status, reason
    if status == Status.CLOSED:
        from . import returns

        returns.no_longer_replaced(order)
    _touch(order)
    audit.record(
        f"purchase_order.{event}",
        order,
        before={"status": before},
        after={"status": status, "reason": reason},
    )
    _publish(f"order_{event}", order, version, reason=reason)


def close_if_received(order) -> None:
    """Tout est là : plus rien n'est attendu. Une nouvelle version, ou un autre contrôle en
    cours, retient la commande."""
    version = current_of(order)
    if order.status not in PurchaseOrder.LIVE or open_of(order):
        return
    if progress.has_receipts(order, PurchaseReceipt.Status.CHECKING):
        return
    if progress.state(version, progress.accepted([order.pk])) == progress.COMPLETE:
        _finish(order, Status.CLOSED, "", "closed")


def _nothing_checking(order) -> None:
    if progress.has_receipts(order, PurchaseReceipt.Status.CHECKING):
        raise Refused(
            "Une réception est en contrôle : validez-la ou abandonnez-la d'abord.",
            code="RECEPTION_EN_COURS",
        )


def close(order_id, *, expected_version, reason) -> PurchaseOrder:
    """Plus rien n'est attendu du fournisseur (5.5)."""
    with transaction.atomic():
        order = _locked(order_id, expected_version)
        started = progress.has_receipts(order, PurchaseReceipt.Status.VALIDATED)
        if order.status != Status.SENT and not (order.status == Status.APPROVED and started):
            raise Refused("Seule une commande envoyée se solde.", code="COMMANDE_NON_ENVOYEE")
        _nothing_checking(order)
        if open_of(order):
            raise Refused(
                "Abandonnez d'abord la nouvelle version en cours.", code="VERSION_EN_ATTENTE"
            )
        _finish(order, Status.CLOSED, _reason(reason), "closed")
    return order


def cancel(order_id, *, expected_version, reason) -> PurchaseOrder:
    """Abandonne une commande soumise ; le fournisseur se prévient ensuite (5.5)."""
    with transaction.atomic():
        order = _locked(order_id, expected_version)
        _ordinary(order)
        _ongoing(order)
        if not order.number:
            raise Refused(
                "Cette commande n'a jamais été soumise : supprimez-la.", code="COMMANDE_NON_SOUMISE"
            )
        if progress.has_receipts(order, PurchaseReceipt.Status.VALIDATED):
            raise Refused(
                "Une partie est déjà reçue : soldez le reste au lieu d'annuler.",
                code="COMMANDE_RECUE",
            )
        _nothing_checking(order)
        reason, version = _reason(reason), open_of(order)
        if version:
            _drop(order, version)
        _finish(order, Status.CANCELLED, reason, "cancelled")
    return order


def notice_due(order) -> bool:
    """Le fournisseur a reçu la commande, mais pas encore son annulation."""
    if order.status != Status.CANCELLED:
        return False
    rows = PurchaseOrderSending.objects.filter(order_version__order=order).exclude(
        status=PurchaseOrderSending.Status.FAILED
    )
    kinds = set(rows.values_list("kind", flat=True))
    kind = PurchaseOrderSending.Kind
    return kind.ORDER in kinds and kind.CANCELLATION not in kinds


# Comparaison de deux versions.

COMPARED = ("quantity", "unit_price")
# Le reste d'une ligne se nomme, sans détailler l'avant et l'après.
DETAILS = {
    "libelle": ("label",),
    "service": ("department_id",),
    "unite": ("unit", "factor"),
    "remise": ("discount_percent",),
    "taxe": ("tax_name", "tax_rate"),
    "date": ("expected_on",),
}
HEADER = ("warehouse_id", "payment_term_id", "expected_on", "note")


def _seen(row, names) -> dict:
    return {name: getattr(row, name) for name in names}


def differences(old, new) -> list[dict]:
    """Ce que la nouvelle version ajoute, retire et change (5.4)."""
    before = {line.line_key: line for line in old.lines.all()}
    after = {line.line_key: line for line in new.lines.order_by("position")}
    found = []
    for key, line in after.items():
        past = before.get(key)
        if past is None:
            found.append({"kind": "ajoutee", "label": line.label, "before": None, "after": line})
            continue
        details = [k for k, names in DETAILS.items() if _seen(past, names) != _seen(line, names)]
        moved = _seen(past, COMPARED) != _seen(line, COMPARED)
        if moved or details:
            found.append(
                {
                    "kind": "modifiee",
                    "label": line.label,
                    # Mêmes quantité et prix : seuls les détails se lisent.
                    "before": past if moved else None,
                    "after": line if moved else None,
                    "details": details,
                }
            )
    found += [
        {"kind": "retiree", "label": line.label, "before": line, "after": None}
        for key, line in before.items()
        if key not in after
    ]

    def fees(version):
        return sorted((f.kind, f.amount, f.tax_name, f.tax_rate) for f in version.fees.all())

    if fees(old) != fees(new):
        found.append({"kind": "frais", "label": "", "before": None, "after": None})
    if _seen(old, HEADER) != _seen(new, HEADER):
        found.append({"kind": "entete", "label": "", "before": None, "after": None})
    return found

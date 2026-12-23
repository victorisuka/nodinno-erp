"""Réceptions : contrôle, entrée en stock et contrepassation (spécifications, section 7).

La saisie se garde « en contrôle » sans toucher au stock. La validation verrouille la commande,
refait tous les contrôles, puis écrit les entrées de stock dans la même transaction (RG-REC-02).
Toute comparaison se fait en unité de stock : un article peut arriver au carton ou au poids réel.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import F, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import (
    approvals,
    audit,
    domain_events,
    files,
    notifications,
    parameters,
    sequences,
)
from apps.inventory.services import movements, units, warehouses
from apps.inventory.services.units import PRECISION
from apps.socle.services import documents, money

from .. import pdf
from ..models import (
    PurchaseOrder,
    PurchaseOrderSending,
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
    Supplier,
    SupplierItem,
)
from . import common, invoices, orders, papers, progress, requests

SEQUENCE = SOURCE = "goods_receipt"
Status, Reason = PurchaseReceipt.Status, PurchaseReceiptLine.Reason
ZERO, ONE, HUNDRED, MAX_LINES = Decimal(0), Decimal(1), Decimal(100), 400
EXCEED = "goods_receipt.exceed"


def setting(name, establishment_id):
    return parameters.get(f"purchasing.{name}", establishment_id)


def of_place(establishment_id):
    return PurchaseReceipt.objects.filter(establishment_id=establishment_id)


def expected(establishment_id):
    """Commandes qui attendent une livraison, la plus en retard d'abord."""
    return orders.of_place(establishment_id).filter(status__in=PurchaseOrder.LIVE)


def with_due(rows):
    """`due` : la date promise, qui remplace la date prévue."""
    due = Coalesce(
        "promised_on",
        Subquery(
            PurchaseOrderVersion.objects.filter(
                order=OuterRef("pk"), status=PurchaseOrderVersion.Status.CURRENT
            ).values("expected_on")[:1]
        ),
    )
    return rows.annotate(due=due)


def by_due_date(rows):
    """La plus attendue d'abord ; sans date, à la fin."""
    return with_due(rows).order_by(F("due").asc(nulls_last=True), "created_at", "pk")


def receivable_lines(receipt, *, blind) -> list[dict]:
    """Lignes de la version en vigueur, avec ce qui reste attendu en unité de commande."""
    order = receipt.order
    version = orders.current_of(order)
    if version is None or not progress.receivable(order):
        return []
    known, got = supplies_of(order, version), progress.accepted([order.pk])
    cold = setting("receipt_temperature", receipt.establishment_id)
    found = []
    for line in version.lines.select_related("stock_item").order_by("position"):
        supply, item = known.get(line.stock_item_id), line.stock_item
        left = progress.ordered(line) - got.get((order.pk, line.line_key), ZERO)
        found.append(
            {
                "line_key": line.line_key,
                "label": line.label,
                "unit": line.unit,
                "factor": line.factor,
                "stock_unit": item.unit if item else None,
                "ordered": None if blind else line.quantity,
                "remaining": None if blind else (max(left, ZERO) / line.factor).quantize(PRECISION),
                "is_weighed": bool(supply and supply.is_weighed),
                "needs_temperature": bool(cold and supply and supply.is_cold),
                "tracks_expiry": bool(item and item.tracks_expiry),
                "warehouse_id": version.warehouse_id if item else None,
            }
        )
    return found


def supplies_of(order, version) -> dict:
    """{article: ligne du fournisseur} : pesé, froid."""
    ids = [line.stock_item_id for line in version.lines.all() if line.stock_item_id]
    rows = SupplierItem.objects.filter(supplier_id=order.supplier_id, stock_item_id__in=ids)
    return {row.stock_item_id: row for row in rows}


def duplicates(receipt) -> list[PurchaseReceipt]:
    """Le même bon de livraison, déjà saisi pour ce fournisseur (RG-REC-06)."""
    if not receipt.delivery_note:
        return []
    return list(
        of_place(receipt.establishment_id)
        .filter(
            order__supplier_id=receipt.order.supplier_id,
            delivery_note__iexact=receipt.delivery_note,
        )
        .exclude(status=Status.REVERSED)
        .exclude(pk=receipt.pk)
        .select_related("order")
        .order_by("received_on")
    )


# Saisie.


def _order(order_id) -> tuple[PurchaseOrder, PurchaseOrderVersion]:
    """La commande verrouillée et sa version en vigueur (RG-REC-01)."""
    order = common.locked(PurchaseOrder, order_id)
    if not progress.receivable(order):
        raise Refused(
            "Seule une commande approuvée ou envoyée se reçoit.", code="COMMANDE_NON_APPROUVEE"
        )
    return order, orders.current_of(order)


def _checking(receipt_id) -> PurchaseReceipt:
    """Sans verrou : la commande se verrouille toujours avant sa réception."""
    return _editable(PurchaseReceipt.objects.get(pk=receipt_id))


def _open(receipt_id, expected_version=None) -> PurchaseReceipt:
    return _editable(common.locked(PurchaseReceipt, receipt_id, expected_version))


def _editable(receipt) -> PurchaseReceipt:
    if receipt.status != Status.CHECKING:
        raise Refused(
            "Une réception validée ne se modifie pas : contrepassez-la.", code="RECEPTION_FIGEE"
        )
    return receipt


def _day(order, day) -> None:
    today = movements.day_of(order.establishment_id)
    if day > today:
        raise Refused("La réception ne peut pas être à venir.", code="DATE_INVALIDE")
    if day < movements.day_of(order.establishment_id, order.created_at):
        raise Refused("La réception ne peut pas précéder la commande.", code="DATE_INVALIDE")


def _receiver(order) -> None:
    """RG-REC-07 : signalé et tracé, ou interdit par l'établissement."""
    if order.buyer_id == current().user_id and not setting(
        "buyer_may_receive", order.establishment_id
    ):
        raise Refused(
            "L'acheteur ne reçoit pas sa propre commande dans cet établissement.",
            code="RECEPTION_PAR_ACHETEUR",
        )


def create(*, establishment_id, order_id, operation_id, received_on=None) -> PurchaseReceipt:
    """Ouvre le contrôle d'une livraison, une ligne par ligne encore attendue."""
    with transaction.atomic():
        known = of_place(establishment_id).filter(operation_id=operation_id).first()
        if known:
            return known
        orders.of_place(establishment_id).get(pk=order_id)
        order, version = _order(order_id)
        known = of_place(establishment_id).filter(operation_id=operation_id).first()
        if known:
            return known  # Le même envoi, passé pendant l'attente du verrou.
        _receiver(order)
        day = received_on or movements.day_of(establishment_id)
        _day(order, day)
        receipt = PurchaseReceipt.objects.create(
            establishment_id=establishment_id,
            order=order,
            operation_id=operation_id,
            received_on=day,
        )
        got = progress.accepted([order.pk])
        rows = [
            {"line_key": line.line_key}
            for line in version.lines.order_by("position")
            if got.get((order.pk, line.line_key), ZERO) < progress.ordered(line)
        ]
        _write(receipt, version, rows)
        audit.record("goods_receipt.create", receipt, after={"order": order.number})
        common.changed()
    return receipt


def _figure(value) -> Decimal:
    value = Decimal(value).quantize(PRECISION)
    if value < 0:
        raise Refused("Une quantité n'est pas négative.", code="QUANTITE_INVALIDE")
    return value


def _write(receipt, version, rows) -> None:
    """Remplace les lignes. Le contenu de la commande y est copié, jamais saisi."""
    if len(rows) > MAX_LINES:
        raise Refused(
            f"Une réception compte au plus {MAX_LINES} lignes.", code="RECEPTION_TROP_LONGUE"
        )
    asked = {str(line.line_key): line for line in version.lines.select_related("stock_item")}
    made = []
    for position, row in enumerate(rows, start=1):
        source = asked.get(str(row["line_key"]))
        if source is None:
            raise Refused("Une ligne n'est plus dans la commande.", code="LIGNE_INCONNUE")
        item = source.stock_item
        place = None
        if item:
            place = row.get("warehouse_id") or version.warehouse_id
            warehouses.known(receipt.establishment_id, place)
        # Au poids réel, ou à la pièce d'un carton entamé : l'unité devient celle du stock.
        loose = bool(item and row.get("by_stock_unit") and source.factor != 1)
        delivered = row.get("delivered")
        refused = _figure(row.get("refused") or 0)
        delivered = None if delivered is None else _figure(delivered)
        if refused > (delivered or ZERO):
            raise Refused(
                f"{source.label} : on ne refuse pas plus que ce qui est livré.",
                code="QUANTITE_INVALIDE",
            )
        made.append(
            PurchaseReceiptLine(
                receipt=receipt,
                position=position,
                line_key=source.line_key,
                stock_item=item,
                label=source.label,
                unit="" if loose else source.unit,
                factor=ONE if loose else source.factor,
                by_stock_unit=loose,
                warehouse_id=place,
                delivered=delivered,
                refused=refused,
                accepted=(delivered or ZERO) - refused,
                refusal_reason=(row.get("refusal_reason") or "") if refused else "",
                lot=(row.get("lot") or "").strip() if item and item.tracks_expiry else "",
                expires_on=row.get("expires_on") if item and item.tracks_expiry else None,
                temperature=row.get("temperature"),
            )
        )
    receipt.lines.all().delete()
    for line in made:
        line.save()


def update(
    receipt_id, *, expected_version, lines=None, received_on=None, delivery_note=None
) -> PurchaseReceipt:
    """Garde la saisie, même incomplète ; rien n'entre en stock."""
    with transaction.atomic():
        order, version = _order(_checking(receipt_id).order_id)
        receipt = _open(receipt_id, expected_version)
        if received_on:
            _day(order, received_on)
            receipt.received_on = received_on
        if delivery_note is not None:
            receipt.delivery_note = delivery_note.strip()
        if lines is not None:
            _write(receipt, version, list(lines))
            receipt.excess_asked = False
        receipt.version += 1
        receipt.save()
        common.changed()
    return receipt


def delete(receipt_id) -> None:
    """Un contrôle abandonné n'a rien produit : il disparaît."""
    with transaction.atomic():
        order = common.locked(PurchaseOrder, _checking(receipt_id).order_id)
        receipt = _open(receipt_id)
        audit.record("goods_receipt.delete", receipt, before={"order": order.number})
        photo = receipt.photo
        receipt.lines.all().delete()
        receipt.delete()
        if photo:
            files.remove(photo)
        orders.close_if_received(order)
        common.changed()


def _stored(checked):
    body, content_type, extension = checked
    return files.store(body, name=f"bon-de-livraison.{extension}", content_type=content_type)


def set_photo(receipt_id, content) -> PurchaseReceipt:
    """Photo ou PDF du bon de livraison ; `None` la retire."""
    made = papers.checked(content) if content is not None else None
    with transaction.atomic():
        receipt = _open(receipt_id)
        old, receipt.photo = receipt.photo, None
        if made:
            receipt.photo = _stored(made)
        receipt.version += 1
        receipt.save()
        if old:
            files.remove(old)
        common.changed()
    return receipt


# Contrôles de la validation.


def _named(lines) -> str:
    return ", ".join(dict.fromkeys(line.label for line in lines))


def _checked(receipt, order, version) -> list[PurchaseReceiptLine]:
    """Lignes livrées, complètes ; les autres restent attendues."""
    lines = [
        line
        for line in receipt.lines.select_related("stock_item", "warehouse").order_by("position")
        if line.delivered
    ]
    if not lines:
        raise Refused("Indiquez ce qui a été livré.", code="RECEPTION_VIDE")
    known = set(version.lines.values_list("line_key", flat=True))
    gone = [line for line in lines if line.line_key not in known]
    if gone:
        raise Refused(
            f"N'est plus dans la commande : {_named(gone)}. Retirez la ligne.",
            code="LIGNE_INCONNUE",
        )
    silent = [line for line in lines if line.refused and not line.refusal_reason]
    if silent:
        raise Refused(f"Dites pourquoi vous refusez : {_named(silent)}.", code="MOTIF_REQUIS")
    if setting("receipt_temperature", receipt.establishment_id):
        known = supplies_of(order, version)
        cold = [
            line
            for line in lines
            if line.temperature is None
            and line.stock_item_id in known
            and known[line.stock_item_id].is_cold
        ]
        if cold:
            raise Refused(
                f"Relevez la température de : {_named(cold)}.", code="TEMPERATURE_REQUISE"
            )
    return lines


def _excess(receipt, order, version, lines) -> list[str]:
    """Ce qui dépasse la commande et sa tolérance, toutes réceptions confondues (RG-PUR-03)."""
    got = progress.accepted([order.pk])
    known = supplies_of(order, version)
    normal, weighed = (
        Decimal(setting(name, receipt.establishment_id))
        for name in ("receipt_tolerance_percent", "receipt_weighed_tolerance_percent")
    )
    blind = setting("blind_receipt", receipt.establishment_id)
    now = {}
    for line in lines:
        now[line.line_key] = now.get(line.line_key, ZERO) + line.accepted * line.factor
    found = []
    for line in version.lines.select_related("stock_item").order_by("position"):
        if not now.get(line.line_key):
            continue
        supply = known.get(line.stock_item_id)
        rate = weighed if supply and supply.is_weighed else normal
        limit = progress.ordered(line) * (1 + rate / HUNDRED)
        before = got.get((order.pk, line.line_key), ZERO)
        if before + now[line.line_key] <= limit:
            continue
        # À l'aveugle, le refus ne dit pas combien était attendu.
        if blind:
            found.append(line.label)
        else:
            left, unit = max(limit - before, ZERO), line.unit
            # Dans l'unité où la personne compte.
            loose = any(row.by_stock_unit for row in lines if row.line_key == line.line_key)
            if line.stock_item_id and (loose or not unit):
                unit = units.label(line.stock_item.unit)
            else:
                left /= line.factor
            left = left.quantize(PRECISION)
            found.append(f"{line.label} (au plus {units.plain(left)} {unit}".rstrip() + ")")
    return found


# Coût d'entrée (7.4).


def _net(line) -> Decimal:
    """Prix d'une unité de stock, remise déduite, dans la devise de la commande."""
    return line.unit_price * (1 - line.discount_percent / HUNDRED) / line.factor


def _tax(row) -> Decimal:
    """Une taxe récupérable n'est pas un coût."""
    return ZERO if row.tax_id is None or row.tax_recoverable else row.tax_rate / HUNDRED


def _fee_shares(order, version, lines) -> list[Decimal]:
    """Frais d'approche répartis selon la valeur des lignes. Chaque livraison prend sa part ;
    la dernière prend le reste, et le total retombe juste."""
    fees = sum(
        (
            fee.total_ht + (ZERO if fee.tax_recoverable else fee.total_tax)
            for fee in version.fees.all()
        ),
        ZERO,
    )
    asked = {line.line_key: line for line in version.lines.all() if line.stock_item_id}
    if not fees or not asked:
        return [ZERO] * len(lines)
    free = not any(line.unit_price for line in asked.values())

    def weight(key, quantity) -> Decimal:
        line = asked.get(key)
        if line is None:
            return ZERO
        # Rien n'a de prix : chaque ligne compte autant.
        return quantity / progress.ordered(line) if free else quantity * _net(line)

    whole = sum((weight(key, progress.ordered(line)) for key, line in asked.items()), ZERO)
    past = sum((weight(key, n) for (_, key), n in progress.accepted([order.pk]).items()), ZERO)
    mine = [weight(line.line_key, line.accepted * line.factor) for line in lines]
    total = sum(mine, ZERO)
    if not total:
        return [ZERO] * len(lines)
    spent = PurchaseReceiptLine.objects.filter(
        receipt__order=order, receipt__status=Status.VALIDATED
    )
    spent = sum(spent.values_list("fees", flat=True), ZERO)
    # Ce qui doit être remplacé est reparti avec sa part de frais.
    for row in progress.replaced([order.pk]):
        source = row.receipt_line
        spent -= source.fees * row.gone / (source.accepted * source.factor)
    target = money.quantize(fees * min((past + total) / whole, ONE), order.currency)
    part = max(target - spent, ZERO)
    shares, given, seen = [], ZERO, ZERO
    for value in mine:
        seen += value
        upto = money.quantize(part * seen / total, order.currency)
        shares.append(upto - given)
        given = upto
    return shares


def _price(receipt, order, version, lines) -> None:
    # Taux du jour de la réception ; sans taux, la validation est refusée.
    rate, receipt.base_currency = common.rate_on(
        order.establishment, order.currency, receipt.received_on
    )
    receipt.exchange_rate = rate
    asked = {line.line_key: line for line in version.lines.all()}
    for line, fees in zip(lines, _fee_shares(order, version, lines), strict=True):
        source = asked[line.line_key]
        quantity = line.accepted * line.factor
        line.net_price, line.fees = _net(source).quantize(PRECISION), fees
        value = (quantity * _net(source) * (1 + _tax(source)) + fees) * rate
        line.value = value.quantize(Decimal("0.0001"), ROUND_HALF_UP)
        line.unit_cost = (value / quantity).quantize(PRECISION) if quantity else None


# Validation.


def validate(
    receipt_id, *, expected_version, confirm_expiry=False, excess_reason=""
) -> PurchaseReceipt:
    """Entrée en stock, avancement de la commande et numéro (12.4). Tout, ou rien.

    `excess_reason` : accord d'un responsable pour garder ce qui dépasse la tolérance ; la vue en
    vérifie le droit.
    """
    with transaction.atomic():
        found = PurchaseReceipt.objects.get(pk=receipt_id)
        order = common.locked(PurchaseOrder, found.order_id)
        receipt = common.locked(PurchaseReceipt, receipt_id)
        if receipt.status == Status.VALIDATED:
            return receipt  # Le même envoi, reçu deux fois (RG-REC-03).
        order, version = _order(order.pk)
        receipt = _open(receipt_id, expected_version)
        _receiver(order)
        _day(order, receipt.received_on)
        lines = _checked(receipt, order, version)
        excess, excess_reason = _excess(receipt, order, version, lines), excess_reason.strip()
        if excess and not excess_reason:
            raise Refused(
                f"Plus que la commande : {', '.join(excess)}. Refusez le surplus, ou demandez "
                "l'accord d'un responsable.",
                code="TOLERANCE_DEPASSEE",
            )
        if excess:
            receipt.excess_reason = excess_reason
        _enter(receipt, order, version, lines, confirm_expiry=confirm_expiry)
        _arrived(receipt, order, version, lines)
    return receipt


def _enter(receipt, order, version, lines, *, confirm_expiry, photo=None) -> None:
    """Coût, entrées de stock et numéro : la réception se fige."""
    _price(receipt, order, version, lines)
    receipt.lines.exclude(pk__in=[line.pk for line in lines]).delete()
    receipt.number = sequences.take(receipt.establishment_id, SEQUENCE)[0]
    stocked = [line for line in lines if line.stock_item_id and line.accepted]
    written = movements.receive(
        establishment_id=receipt.establishment_id,
        source_type=SOURCE,
        source_id=receipt.pk,
        business_date=receipt.received_on,
        reference=receipt.number,
        confirm_expiry=confirm_expiry,
        lines=[
            {
                "item_id": line.stock_item_id,
                "warehouse": line.warehouse,
                "quantity": line.accepted * line.factor,
                "cost": line.unit_cost,
                "lot": line.lot,
                "expires_on": line.expires_on,
            }
            for line in stocked
        ],
    )
    for line, movement in zip(stocked, written, strict=True):
        line.stock_movement = movement
    for line in lines:
        line.save()
    if photo:  # Écrite en dernier : un refus plus haut ne laisse pas de fichier orphelin.
        receipt.photo = _stored(photo)
    receipt.status, receipt.order_version = Status.VALIDATED, version
    receipt.validated_at, receipt.validated_by_id = timezone.now(), current().user_id
    receipt.by_buyer = order.buyer_id == current().user_id
    receipt.version += 1
    receipt.save()
    audit.record(
        "goods_receipt.validate",
        receipt,
        after={
            "number": receipt.number,
            "order": order.number,
            "lines": len(lines),
            "refused": sum(1 for line in lines if line.refused),
            "by_buyer": receipt.by_buyer,
            "excess": receipt.excess_reason,
        },
    )
    _publish("goods_received", receipt, order, lines)


def record(
    order, version, rows, *, operation_id, received_on, delivery_note, photo, confirm_expiry
) -> PurchaseReceipt:
    """Réception d'un achat direct, déjà complète (5.6) : elle n'attend pas l'accord."""
    receipt = PurchaseReceipt.objects.create(
        establishment_id=order.establishment_id,
        order=order,
        operation_id=operation_id,
        received_on=received_on,
        delivery_note=delivery_note.strip(),
    )
    _write(receipt, version, rows)
    lines = _checked(receipt, order, version)
    _enter(receipt, order, version, lines, confirm_expiry=confirm_expiry, photo=photo)
    return receipt


def _publish(kind, receipt, order, lines) -> None:
    domain_events.publish(
        f"purchasing.{kind}",
        {
            "receipt_id": str(receipt.pk),
            "establishment_id": str(receipt.establishment_id),
            "number": receipt.number,
            "order_id": str(order.pk),
            "supplier_id": str(order.supplier_id),
            "received_on": receipt.received_on.isoformat(),
            "currency": receipt.base_currency,
            "value": str(
                money.quantize(
                    sum((line.value or ZERO for line in lines), ZERO), receipt.base_currency
                )
            ),
        },
        producer="purchasing",
    )


def _arrived(receipt, order, version, lines) -> None:
    """La commande avance : transmise de fait, puis soldée quand tout est là (5.2, 5.5)."""
    if order.status == PurchaseOrder.Status.APPROVED:
        PurchaseOrderSending.objects.create(
            order_version=version,
            channel=PurchaseOrderSending.Channel.DELIVERED,
            sent_by_id=current().user_id,
            status=PurchaseOrderSending.Status.SENT,
            sent_at=timezone.now(),
            sent_on=receipt.received_on,
        )
        order.status = PurchaseOrder.Status.SENT
    orders._touch(order)
    requests.arrived(order, lines)
    invoices.refresh(order)
    orders.close_if_received(order)
    if receipt.by_buyer:
        return
    member = Membership.objects.filter(
        user_id=order.buyer_id, status=Membership.Status.ACTIVE
    ).first()
    if member:
        refused = any(line.refused for line in lines)
        notifications.notify(
            member.pk,
            "receipt.refused" if refused else "receipt.validated",
            number=order.number,
            supplier=order.supplier.name,
            receipt=receipt.number,
        )


def ask(receipt_id, *, expected_version) -> PurchaseReceipt:
    """Demande à un responsable d'accepter ce qui dépasse la commande."""
    with transaction.atomic():
        order, version = _order(_checking(receipt_id).order_id)
        receipt = _open(receipt_id, expected_version)
        if not _excess(receipt, order, version, _checked(receipt, order, version)):
            raise Refused("Rien ne dépasse la commande.", code="ACCORD_INUTILE")
        if not receipt.excess_asked:
            receipt.excess_asked = True
            receipt.version += 1
            receipt.save()
            told = notifications.notify_holders(
                EXCEED,
                receipt.establishment_id,
                "receipt.excess",
                number=order.number,
                supplier=order.supplier.name,
            )
            if not told:
                raise Refused(
                    "Personne n'a le droit d'accepter un surplus ici : refusez-le.",
                    code="AUCUN_RESPONSABLE",
                )
            audit.record("goods_receipt.ask_excess", receipt, after={"order": order.number})
            common.changed()
    return receipt


def reverse(receipt_id, *, expected_version, reason) -> PurchaseReceipt:
    """Contrepasse une réception mal saisie : le stock ressort au même coût (7.6)."""
    reason = orders._reason(reason)
    with transaction.atomic():
        found = PurchaseReceipt.objects.get(pk=receipt_id)
        order = common.locked(PurchaseOrder, found.order_id)
        if order.direct:
            raise Refused(
                "Annulez l'achat direct depuis sa fiche : le stock et la caisse suivent.",
                code="ACHAT_DIRECT",
            )
        receipt = common.locked(PurchaseReceipt, receipt_id, expected_version)
        if receipt.returns.filter(status=PurchaseReturn.Status.VALIDATED).exists():
            raise Refused(
                "De la marchandise de cette réception a été rendue : contrepassez d'abord le "
                "retour.",
                code="RECEPTION_RETOURNEE",
            )
        withdraw(receipt, order, reason)
        invoices.uncovered(order)
        # Ce qui était arrivé est de nouveau attendu.
        if order.status == PurchaseOrder.Status.CLOSED:
            order.status, order.closing_reason = PurchaseOrder.Status.SENT, ""
            audit.record("purchase_order.reopen", order, after={"receipt": receipt.number})
        orders._touch(order)
    return receipt


def withdraw(receipt, order, reason) -> None:
    """Le stock ressort au même coût. La commande et la réception sont déjà verrouillées."""
    if receipt.status != Status.VALIDATED:
        raise Refused("Seule une réception validée se contrepasse.", code="RECEPTION_FIGEE")
    movements.withdraw(
        establishment_id=receipt.establishment_id,
        source_type=SOURCE,
        source_id=receipt.pk,
        reason=reason,
    )
    receipt.status, receipt.reversal_reason = Status.REVERSED, reason
    receipt.reversed_at, receipt.reversed_by_id = timezone.now(), current().user_id
    receipt.version += 1
    receipt.save()
    audit.record(
        "goods_receipt.reverse",
        receipt,
        before={"status": Status.VALIDATED},
        after={"status": Status.REVERSED, "reason": reason},
    )
    _publish("receipt_reversed", receipt, order, list(receipt.lines.all()))


def document(receipt) -> dict:
    """Bon de réception. Une réception figée donne toujours le même : il ne se conserve pas."""
    hotel = receipt.establishment
    lines = receipt.lines.select_related("stock_item", "warehouse").order_by("position")
    people = approvals.names([receipt.validated_by_id])

    def text(value):
        return None if value is None else str(value)

    content = {
        "hotel": {"name": hotel.name, "address": hotel.address},
        "number": receipt.number,
        "received_on": receipt.received_on.isoformat(),
        "supplier": receipt.order.supplier.name,
        "order": receipt.order.number,
        "delivery_note": receipt.delivery_note,
        "validated_by": people.get(receipt.validated_by_id, ""),
        "excess_reason": receipt.excess_reason,
        "reversal_reason": receipt.reversal_reason,
        "lines": [
            {
                "label": line.label,
                "unit": {
                    "name": line.unit,
                    "factor": str(line.factor),
                    "stock": line.stock_item.unit if line.stock_item_id else "",
                },
                "delivered": text(line.delivered),
                "refused": None if line.delivered is None else str(line.refused),
                "accepted": None if line.delivered is None else str(line.accepted),
                "reason": line.refusal_reason,
                "lot": line.lot,
                "expires_on": line.expires_on.isoformat() if line.expires_on else "",
                "temperature": text(line.temperature),
                "warehouse": line.warehouse.name if line.warehouse_id else "",
            }
            for line in lines
        ],
    }
    letterhead = documents.letterhead(hotel, documents.GOODS_RECEIPT, fallback=("color",))
    return {
        "name": f"{receipt.number or 'bon-provisoire'}.pdf",
        "pdf": pdf.render_receipt(content, letterhead, mention=receipt.status),
    }


def place_uses(warehouse) -> list[str]:
    found = PurchaseReceiptLine.objects.filter(warehouse=warehouse, receipt__status=Status.CHECKING)
    return ["une réception en contrôle doit y entrer"] if found.exists() else []


def supplier_warning(supplier) -> bool:
    """Bloqué après l'envoi : la livraison se reçoit, avec un avertissement (16.3)."""
    return supplier.status == Supplier.Status.BLOCKED

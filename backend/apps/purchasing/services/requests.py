"""Demandes d'achat des services et leur reprise dans des commandes (spécifications, section 4).

Une demande dit un besoin, une commande engage l'établissement (décision A3). Ce qui est commandé
et reçu d'une demande ne s'enregistre pas : il se déduit des commandes à chaque lecture, si bien
qu'une commande annulée ou réduite libère d'elle-même ses lignes (RG-DAC-05).
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Membership
from apps.core.services import audit, files, notifications, parameters, sequences
from apps.inventory.models import StockLevel, StockStatus
from apps.inventory.services import items as stock_items
from apps.inventory.services import movements, units, warehouses
from apps.inventory.services.units import PRECISION

from ..models import (
    Department,
    ListStatus,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseRequest,
    PurchaseRequestFile,
    PurchaseRequestLine,
    PurchaseRequestLink,
    Supplier,
    SupplierItem,
)
from . import common, lists, order_facts, orders, papers, progress, suppliers

SEQUENCE = "purchase_request"
APPROVE = "purchase_request.approve"
Status = PurchaseRequest.Status
FIELDS = {"warehouse_id", "needed_on", "urgent", "urgency_reason", "note"}
ZERO, ONE, MAX_LINES, MAX_FILES = Decimal(0), Decimal(1), 200, 5


# Lecture.


def of_place(establishment_id, user_id):
    """Un brouillon n'est visible que de son auteur (4.3)."""
    rows = PurchaseRequest.objects.filter(establishment_id=establishment_id)
    return rows.exclude(pk__in=rows.filter(status=Status.DRAFT).exclude(requested_by_id=user_id))


def unit_uses(item) -> list[str]:
    """Une quantité demandée se compte dans l'unité de stock."""
    used = PurchaseRequestLine.objects.filter(stock_item=item).exists()
    return ["une demande d'achat le contient"] if used else []


@dataclass
class Part:
    """Ce qu'une commande prend et a déjà livré d'une ligne de demande, en unité de stock."""

    order: PurchaseOrder
    line_key: object
    covered: Decimal
    received: Decimal

    @property
    def over(self) -> bool:
        """Reçu, ou soldé : plus rien n'arrivera par cette commande."""
        return self.received >= self.covered or self.order.status == PurchaseOrder.Status.CLOSED


@dataclass
class Figures:
    need: Decimal
    parts: list = field(default_factory=list)

    @property
    def ordered(self) -> Decimal:
        return sum((part.covered for part in self.parts), ZERO)

    @property
    def received(self) -> Decimal:
        return sum((part.received for part in self.parts), ZERO)

    @property
    def left(self) -> Decimal:
        """Encore à commander."""
        return max(self.need - self.ordered, ZERO)

    @property
    def done(self) -> bool:
        return not self.left and all(part.over for part in self.parts)


def needed(line) -> Decimal:
    """Quantité accordée et maintenue, en unité de stock."""
    granted = ((line.approved_quantity or ZERO) * line.factor).quantize(PRECISION)
    return max(granted - line.dropped, ZERO)


def figures(lines, *, minus=None) -> dict:
    """{ligne de demande: `Figures`}.

    Une ligne de commande peut servir plusieurs demandes, ou en couvrir moins que prévu : elle
    sert d'abord le besoin le plus proche. `minus` retire des quantités reçues.
    """
    found = {line.pk: Figures(needed(line)) for line in lines}
    keys = PurchaseRequestLink.objects.filter(request_line__in=found).values_list(
        "order_id", "line_key"
    )
    keys = set(keys)
    if not keys:
        return found
    order_ids = {order_id for order_id, _ in keys}
    # La plus haute des deux versions : un accord attendu ne reprend pas une ligne déjà libérée.
    capacity = defaultdict(Decimal)
    for row in PurchaseOrderLine.objects.filter(
        version__order__in=order_ids,
        version__status__in=(PurchaseOrderVersion.Status.CURRENT, *PurchaseOrderVersion.OPEN),
    ).select_related("version"):
        key = (row.version.order_id, row.line_key)
        capacity[key] = max(capacity[key], progress.ordered(row))
    got = defaultdict(Decimal, progress.accepted(order_ids))
    for key, quantity in (minus or {}).items():
        got[key] -= quantity
    links = (
        PurchaseRequestLink.objects.filter(order__in=order_ids)
        .exclude(order__status=PurchaseOrder.Status.CANCELLED)
        .select_related("order", "request_line__request")
        .order_by("request_line__request__needed_on", "created_at", "pk")
    )
    for link in links:
        key = (link.order_id, link.line_key)
        covered = min(link.quantity, capacity[key])
        received = min(covered, max(got[key], ZERO))
        capacity[key] -= covered
        got[key] -= received
        if covered and link.request_line_id in found:
            found[link.request_line_id].parts.append(
                Part(link.order, link.line_key, covered, received)
            )
    return found


def lead_times(item_ids) -> dict:
    """{article: délai en jours du fournisseur préféré}."""
    rows = SupplierItem.objects.filter(
        stock_item_id__in=item_ids, is_preferred=True, status=ListStatus.ACTIVE
    ).select_related("supplier")
    found = {
        row.stock_item_id: row.supplier.lead_time_days
        if row.lead_time_days is None
        else row.lead_time_days
        for row in rows
    }
    return {pk: days for pk, days in found.items() if days is not None}


def stock_in(item_ids) -> dict:
    """{article: {dépôt: quantité}}."""
    found = defaultdict(dict)
    for row in StockLevel.objects.filter(item_id__in=item_ids):
        found[row.item_id][row.warehouse_id] = row.quantity
    return found


def choices(establishment_id) -> list:
    """Articles à demander, avec ce qui évite une commande en double (4.1)."""
    rows = list(stock_items.rows(establishment_id).filter(status=StockStatus.ACTIVE))
    ids = [row.pk for row in rows]
    levels, expected, delays = stock_in(ids), order_facts.incoming(ids), lead_times(ids)
    for row in rows:
        row.levels_by_place = levels.get(row.pk, {})
        row.incoming = expected.get(row.pk, ZERO)
        row.lead_time_days = delays.get(row.pk)
        row.low = stock_items.is_low(row, row.total)
    return rows


def marks(request, lines) -> dict:
    """{ligne: repères} tant que la demande se décide ou se commande."""
    if request.status not in (Status.DRAFT, Status.SUBMITTED, Status.APPROVED, Status.ORDERED):
        return {}
    ids = {line.stock_item_id for line in lines if line.stock_item_id}
    levels, expected, delays = stock_in(ids), order_facts.incoming(ids), lead_times(ids)
    return {
        line.pk: {
            "stock": levels.get(line.stock_item_id, {}).get(request.warehouse_id, ZERO),
            "threshold": line.stock_item.alert_threshold,
            "incoming": expected.get(line.stock_item_id, ZERO),
            "lead_time_days": delays.get(line.stock_item_id),
        }
        for line in lines
        if line.stock_item_id
    }


# Saisie : seul l'auteur modifie son brouillon.


def _locked(request_id, expected_version=None) -> PurchaseRequest:
    return common.locked(PurchaseRequest, request_id, expected_version)


def _touch(request) -> None:
    request.version += 1
    request.save()
    common.changed()


def _own_draft(request) -> None:
    if request.status != Status.DRAFT:
        raise Refused("Cette demande n'est plus en brouillon.", code="DEMANDE_FIGEE")
    if request.requested_by_id != current().user_id:
        raise PurchaseRequest.DoesNotExist


def _header(request, values) -> None:
    if values.get("warehouse_id"):
        warehouses.known(request.establishment_id, values["warehouse_id"])
    for name in FIELDS & set(values):
        value = values[name]
        setattr(request, name, value.strip() if isinstance(value, str) else value)
    if not request.urgent:
        request.urgency_reason = ""


def _estimates(request, item_ids) -> dict:
    """{article: dernier prix d'une unité de stock}, dans la devise de la demande."""
    past = order_facts.last_paid(request.establishment_id, item_ids)
    return {
        pk: order_facts.in_currency(paid.price, paid.currency, request.currency)
        for pk, paid in past.items()
    }


def _write(request, rows) -> None:
    if len(rows) > MAX_LINES:
        raise Refused(f"Une demande compte au plus {MAX_LINES} lignes.", code="DEMANDE_TROP_LONGUE")
    # Un article archivé depuis reste lisible ; la soumission le refusera.
    kept = {str(line.stock_item_id): line.stock_item for line in request.lines.all()}
    ids = {str(row["stock_item_id"]) for row in rows if row.get("stock_item_id")}
    items = {**kept, **stock_items.known(request.establishment_id, ids - set(kept))}
    _fill(request, rows, items)


def _fill(request, rows, items) -> None:
    prices = _estimates(request, {item.pk for item in items.values() if item})
    made = []
    for position, row in enumerate(rows, start=1):
        item = items[str(row["stock_item_id"])] if row.get("stock_item_id") else None
        label = item.name if item else (row.get("label") or "").strip()
        if not label:
            raise Refused("Décrivez ce qu'il faut acheter.", code="DEMANDE_INCOMPLETE")
        if row["quantity"] <= 0:
            raise Refused("Une quantité est plus grande que zéro.", code="QUANTITE_INVALIDE")
        unit, factor = "" if item else (row.get("unit") or "").strip(), ONE
        if item and row.get("by_purchase_unit") and item.purchase_factor:
            unit, factor = item.purchase_unit, item.purchase_factor
        price = row.get("estimated_price")
        if price is None and item and prices.get(item.pk) is not None:
            price = (prices[item.pk] * factor).quantize(PRECISION)
        made.append(
            PurchaseRequestLine(
                request=request,
                position=position,
                stock_item=item,
                label=label,
                quantity=row["quantity"],
                unit=unit,
                factor=factor,
                estimated_price=price,
            )
        )
    request.lines.all().delete()
    for line in made:
        line.save()


def _start(establishment_id, department) -> PurchaseRequest:
    hotel = Establishment.objects.get(pk=establishment_id)
    place = department.warehouse
    if place is None or place.status != StockStatus.ACTIVE:
        place = warehouses.serving(establishment_id)
    return PurchaseRequest(
        establishment=hotel,
        department=department,
        warehouse=place,
        currency=hotel.main_currency,
        requested_by_id=current().user_id,
    )


def create(*, establishment_id, department_id, lines=(), **values) -> PurchaseRequest:
    with transaction.atomic():
        department = lists.known(Department, department_id, establishment_id=establishment_id)
        request = _start(establishment_id, department)
        _header(request, values)
        request.save()
        _write(request, list(lines))
        common.changed()
    return request


def update(request_id, *, expected_version, lines=None, **values) -> PurchaseRequest:
    with transaction.atomic():
        request = _locked(request_id, expected_version)
        _own_draft(request)
        department_id = values.pop("department_id", None)
        if department_id and department_id != request.department_id:
            request.department = lists.known(
                Department, department_id, establishment_id=request.establishment_id
            )
        _header(request, values)
        if lines is not None:
            _write(request, list(lines))
        _touch(request)
    return request


def duplicate(request_id) -> PurchaseRequest:
    """Même besoin, demandé de nouveau : date, urgence et pièces jointes restent à redire."""
    with transaction.atomic():
        old = PurchaseRequest.objects.select_related("department__warehouse").get(pk=request_id)
        request = _start(old.establishment_id, old.department)
        if old.warehouse and old.warehouse.status == StockStatus.ACTIVE:
            request.warehouse = old.warehouse
        request.note = old.note
        request.save()
        lines = list(old.lines.select_related("stock_item").order_by("position"))
        _fill(
            request,
            [
                {
                    "stock_item_id": line.stock_item_id,
                    "label": line.label,
                    "quantity": line.quantity,
                    "unit": line.unit,
                    "by_purchase_unit": line.factor != ONE,
                }
                for line in lines
            ],
            {str(line.stock_item_id): line.stock_item for line in lines},
        )
        common.changed()
    return request


def delete(request_id) -> None:
    """Seulement une demande jamais soumise ; les autres s'annulent."""
    with transaction.atomic():
        request = _locked(request_id)
        _own_draft(request)
        if request.number:
            raise Refused("Cette demande a déjà été soumise : annulez-la.", code="DEMANDE_FIGEE")
        for row in request.files.select_related("file"):
            _forget(row)
        request.lines.all().delete()
        request.delete()
        common.changed()


# Pièces jointes.


def attach(request_id, *, name, content) -> PurchaseRequestFile:
    body, content_type, extension = papers.checked(content)
    name = name.strip()
    if not name:
        raise Refused("Donnez un nom au document.", code="NOM_OBLIGATOIRE")
    with transaction.atomic():
        request = _locked(request_id)
        _own_draft(request)
        if request.files.count() >= MAX_FILES:
            raise Refused(
                f"Une demande porte au plus {MAX_FILES} pièces jointes.", code="TROP_DE_DOCUMENTS"
            )
        stored = files.store(body, name=f"{name}.{extension}", content_type=content_type)
        row = PurchaseRequestFile.objects.create(request=request, name=name, file=stored)
        _touch(request)
    return row


def _forget(row) -> None:
    stored = row.file
    row.delete()
    files.remove(stored)


def detach(file_id) -> PurchaseRequest:
    with transaction.atomic():
        row = PurchaseRequestFile.objects.select_related("file").get(pk=file_id)
        request = _locked(row.request_id)
        _own_draft(request)
        _forget(row)
        _touch(request)
    return request


# Soumettre et répondre.


def _facts(request, **more) -> dict:
    return {"number": request.number, "department": request.department.name, **more}


def _tell(request, kind, **more) -> None:
    """Prévient l'auteur, s'il fait encore partie de l'organisation et n'a pas agi lui-même."""
    member = Membership.objects.filter(
        user_id=request.requested_by_id, status=Membership.Status.ACTIVE
    ).first()
    if member and request.requested_by_id != current().user_id:
        notifications.notify(member.pk, kind, **_facts(request, **more))


def _complete(request) -> None:
    lines = list(request.lines.select_related("stock_item").order_by("position"))
    missing = []
    if not lines:
        missing.append("ajoutez au moins une ligne")
    if request.needed_on is None:
        missing.append("indiquez la date de besoin")
    elif request.needed_on < movements.day_of(request.establishment_id):
        missing.append("la date de besoin est passée")
    if request.urgent and not request.urgency_reason:
        missing.append("dites pourquoi c'est urgent")
    if request.department.status != ListStatus.ACTIVE:
        missing.append("le service est archivé")
    if any(line.stock_item_id for line in lines) and (
        request.warehouse is None or request.warehouse.status != StockStatus.ACTIVE
    ):
        missing.append("choisissez le dépôt de destination")
    gone = [
        line.label
        for line in lines
        if line.stock_item_id and line.stock_item.status != StockStatus.ACTIVE
    ]
    if gone:
        missing.append(f"article archivé : {', '.join(gone)}")
    if missing:
        raise Refused(f"Demande incomplète : {' ; '.join(missing)}.", code="DEMANDE_INCOMPLETE")


def submit(request_id, *, expected_version) -> PurchaseRequest:
    with transaction.atomic():
        request = _locked(request_id, expected_version)
        _own_draft(request)
        _complete(request)
        people = [
            member
            for member in notifications.holders(APPROVE, request.establishment_id)
            if member.user_id != request.requested_by_id
        ]
        if not people:
            raise Refused(
                "Personne d'autre que vous ne peut valider une demande ici : prévenez"
                " l'administrateur.",
                code="AUCUN_RESPONSABLE",
            )
        if not request.number:
            request.number = sequences.take(request.establishment_id, SEQUENCE)[0]
        request.status, request.submitted_at = Status.SUBMITTED, timezone.now()
        request.decided_by, request.decided_at, request.reason = None, None, ""
        _touch(request)
        audit.record(
            "purchase_request.submit",
            request,
            after={"number": request.number, "lines": request.lines.count()},
        )
        kind = "request.submitted_urgent" if request.urgent else "request.submitted"
        for member in people:
            notifications.notify(member.pk, kind, **_facts(request))
    return request


def _answer(request, status, reason="") -> None:
    if request.status != Status.SUBMITTED:
        raise Refused("Cette demande n'attend pas de réponse.", code="DEMANDE_CLOSE")
    if request.requested_by_id == current().user_id:
        raise Refused("Vous ne validez pas votre propre demande.", code="AUTO_APPROBATION")
    request.status, request.reason = status, reason
    request.decided_by_id, request.decided_at = current().user_id, timezone.now()


def approve(request_id, *, expected_version, lines=()) -> PurchaseRequest:
    """`lines` : quantités réduites, zéro pour retirer (RG-DAC-02). Rien ne s'ajoute."""
    with transaction.atomic():
        request = _locked(request_id, expected_version)
        _answer(request, Status.APPROVED)
        asked = {str(row["id"]): row["quantity"] for row in lines}
        rows = list(request.lines.order_by("position"))
        if set(asked) - {str(line.pk) for line in rows}:
            raise Refused("Une ligne n'est pas dans la demande.", code="LIGNE_INCONNUE")
        reduced = []
        for line in rows:
            granted = asked.get(str(line.pk), line.quantity)
            if not ZERO <= granted <= line.quantity:
                raise Refused(
                    f"{line.label} : la quantité accordée ne dépasse pas la quantité demandée.",
                    code="QUANTITE_INVALIDE",
                )
            if granted < line.quantity:
                reduced.append(line)
            line.approved_quantity = granted
            line.save()
        if not any(line.approved_quantity for line in rows):
            raise Refused("Rien n'est accordé : refusez la demande.", code="DEMANDE_VIDE")
        _touch(request)
        audit.record(
            "purchase_request.approve",
            request,
            before={line.label: str(line.quantity) for line in reduced},
            after={line.label: str(line.approved_quantity) for line in reduced},
        )
        if reduced:
            names = ", ".join(line.label for line in reduced)
            _tell(request, "request.reduced", items=names[:200])
        else:
            _tell(request, "request.approved")
        if request.urgent:
            notifications.notify_holders(
                "purchase_order.create",
                request.establishment_id,
                "request.to_order_urgent",
                **_facts(request),
            )
    return request


def reject(request_id, *, expected_version, reason) -> PurchaseRequest:
    return _decline(request_id, expected_version, reason, Status.REFUSED, "refused")


def send_back(request_id, *, expected_version, reason) -> PurchaseRequest:
    """Renvoyée en brouillon : l'auteur la corrige et la soumet de nouveau."""
    return _decline(request_id, expected_version, reason, Status.DRAFT, "returned")


def _decline(request_id, expected_version, reason, status, event) -> PurchaseRequest:
    reason = orders._reason(reason)
    with transaction.atomic():
        request = _locked(request_id, expected_version)
        _answer(request, status, reason)
        _touch(request)
        audit.record(f"purchase_request.{event}", request, after={"reason": reason})
        _tell(request, f"request.{event}", reason=reason)
    return request


def cancel(request_id, *, expected_version, reason) -> PurchaseRequest:
    """Le besoin a disparu. Ce qui est déjà en commande continue ; seul le reste s'annule."""
    reason = orders._reason(reason)
    with transaction.atomic():
        request = _locked(request_id, expected_version)
        before = request.status
        if before == Status.DRAFT:
            _own_draft(request)
            if not request.number:
                raise Refused(
                    "Cette demande n'a jamais été soumise : supprimez-la.",
                    code="DEMANDE_NON_SOUMISE",
                )
        if before in (Status.SATISFIED, Status.REFUSED, Status.CANCELLED):
            raise Refused("Cette demande est déjà close.", code="DEMANDE_CLOSE")
        request.reason = reason
        if before in (Status.APPROVED, Status.ORDERED):
            lines = list(request.lines.all())
            known = figures(lines)
            if not any(known[line.pk].left for line in lines):
                raise Refused(
                    "Tout est déjà en commande : annulez plutôt la commande.",
                    code="DEMANDE_EN_COMMANDE",
                )
            for line in lines:
                line.dropped += known[line.pk].left
                line.save()
            request.status = _status(lines)
        else:
            request.status = Status.CANCELLED
        _touch(request)
        audit.record(
            "purchase_request.cancel",
            request,
            before={"status": before},
            after={"status": request.status, "reason": reason},
        )
        _tell(request, "request.cancelled", reason=reason)
    return request


# Avancement, avec les commandes.


def _status(lines) -> str:
    known = figures(lines).values()
    if not any(row.need for row in known):
        return Status.CANCELLED
    if all(row.done for row in known):
        return Status.SATISFIED
    return Status.ORDERED if any(row.parts for row in known) else Status.APPROVED


def _linked(order) -> list:
    """Demandes reprises dans une commande, verrouillées dans un ordre fixe."""
    ids = PurchaseRequestLink.objects.filter(order=order).values_list(
        "request_line__request_id", flat=True
    )
    ids = set(ids)
    if not ids:
        return []
    return list(PurchaseRequest.objects.select_for_update().filter(pk__in=ids).order_by("pk"))


def _refresh(requests) -> None:
    for request in requests:
        # Une demande dont le reste est annulé redevient ouverte si sa commande l'est (4.5).
        if request.status not in PurchaseRequest.FOLLOWED:
            continue
        status = _status(list(request.lines.all()))
        if status != request.status:
            request.status = status
            _touch(request)


def refresh(order) -> None:
    _refresh(_linked(order))


def release(order) -> None:
    """La commande brouillon disparaît : ses lignes de demande redeviennent disponibles."""
    requests = _linked(order)
    PurchaseRequestLink.objects.filter(order=order).delete()
    _refresh(requests)


def _served(order, receipt_lines) -> dict:
    """{demande: [libellés]} de ce que cette réception a apporté."""
    accepted = defaultdict(Decimal)
    for row in receipt_lines:
        if row.accepted:
            accepted[(order.pk, row.line_key)] += (row.accepted * row.factor).quantize(PRECISION)
    lines = {
        link.request_line_id: link.request_line
        for link in PurchaseRequestLink.objects.filter(
            order=order, line_key__in=[key for _, key in accepted]
        ).select_related("request_line__request__department")
    }
    if not lines:
        return {}
    now = figures(lines.values())
    before = figures(lines.values(), minus=accepted)
    served = defaultdict(list)
    for pk, line in lines.items():
        if now[pk].received > before[pk].received:
            served[line.request].append(line.label)
    return served


def arrived(order, receipt_lines) -> None:
    """Prévient chaque demandeur servi par cette réception (4.4)."""
    for request, labels in _served(order, receipt_lines).items():
        _tell(request, "request.arrived", items=", ".join(labels)[:200])


# Pour un module qui a fait la demande (Maintenance, 4.4).


def departments(establishment_id) -> list[dict]:
    rows = Department.objects.filter(establishment_id=establishment_id, status=ListStatus.ACTIVE)
    return list(rows.order_by("name").values("id", "name"))


def statuses(establishment_id, request_ids) -> dict:
    rows = PurchaseRequest.objects.filter(establishment_id=establishment_id, pk__in=request_ids)
    return dict(rows.values_list("pk", "status"))


def served(receipt_id) -> dict:
    """{identifiant de demande: [libellés]} d'une réception encore valide."""
    receipt = PurchaseReceipt.objects.filter(
        pk=receipt_id, status=PurchaseReceipt.Status.VALIDATED
    ).first()
    if receipt is None:
        return {}
    found = _served(receipt.order, receipt.lines.all())
    return {request.pk: labels for request, labels in found.items()}


# Transformer en commandes (4.4).


def to_order(establishment_id) -> list:
    """Lignes validées qui attendent une commande : les urgentes, puis les plus proches."""
    lines = list(
        PurchaseRequestLine.objects.filter(
            request__establishment_id=establishment_id,
            request__status__in=(Status.APPROVED, Status.ORDERED),
        )
        .select_related("request__department", "request__warehouse", "stock_item")
        .order_by("-request__urgent", "request__needed_on", "request__number", "position")
    )
    known = figures(lines)
    lines = [line for line in lines if known[line.pk].left]
    sellers = _sellers(establishment_id, {line.stock_item_id for line in lines} - {None})
    for line in lines:
        line.left = known[line.pk].left
        line.sellers = sellers.get(line.stock_item_id, [])
    return lines


def _sellers(establishment_id, item_ids) -> dict:
    """{article: fournisseurs ouverts ici qui le vendent}, le préféré d'abord."""
    found = defaultdict(list)
    rows = SupplierItem.objects.filter(
        stock_item_id__in=item_ids,
        status=ListStatus.ACTIVE,
        supplier__status=Supplier.Status.ACTIVE,
        supplier__places__establishment_id=establishment_id,
    ).select_related("supplier")
    for row in rows.order_by("-is_preferred", "supplier__name"):
        found[row.stock_item_id].append(row)
    return found


def packed(quantity, factor, supply) -> Decimal:
    """Unités d'achat à commander pour ce besoin, arrondies au conditionnement (RG-DAC-03)."""
    count = (quantity / factor).quantize(PRECISION, ROUND_CEILING)
    if factor != ONE:
        count = count.to_integral_value(ROUND_CEILING)
    if supply and supply.factor == factor:
        if supply.minimum:
            count = max(count, supply.minimum)
        if supply.multiple:
            count = (count / supply.multiple).to_integral_value(ROUND_CEILING) * supply.multiple
    return count.quantize(PRECISION)


@dataclass
class Bought:
    """Une ligne de la future commande, avec les lignes de demande qu'elle sert."""

    item: object
    label: str
    unit: str
    factor: Decimal
    supply: object = None
    department_id: object = None
    sources: list = field(default_factory=list)

    @property
    def need(self) -> Decimal:
        return sum((quantity for _, quantity in self.sources), ZERO)

    @property
    def quantity(self) -> Decimal:
        return packed(self.need, self.factor, self.supply) if self.item else self.need

    @property
    def rounded(self) -> bool:
        return (self.quantity * self.factor).quantize(PRECISION) != self.need


@dataclass
class Basket:
    supplier: Supplier
    warehouse: object
    lines: list = field(default_factory=list)


def _wanted(line, quantity, left) -> Decimal:
    if quantity is None or quantity == (left / line.factor).quantize(PRECISION):
        return left
    wanted = (quantity * line.factor).quantize(PRECISION)
    if not ZERO < wanted <= left:
        unit = line.unit or (units.label(line.stock_item.unit) if line.stock_item_id else "")
        most = units.plain((left / line.factor).quantize(PRECISION))
        raise Refused(
            f"{line.label} : il reste {most} {unit}".rstrip() + " à commander.",
            code="QUANTITE_NON_VALIDEE",
        )
    return wanted


def plan(establishment_id, rows) -> list[Basket]:
    """Une commande par fournisseur et par dépôt ; un même article s'y achète en une ligne."""
    known = {str(line.pk): line for line in to_order(establishment_id)}
    if not rows:
        raise Refused("Choisissez au moins une ligne.", code="DEMANDE_VIDE")
    ids = [str(row["line_id"]) for row in rows]
    if len(ids) != len(set(ids)):
        raise Refused("Une ligne apparaît deux fois.", code="LIGNE_EN_DOUBLE")
    if set(ids) - set(known):
        raise Refused(
            "Une ligne est déjà commandée ou n'est plus validée : rechargez la liste.",
            code="LIGNE_INDISPONIBLE",
        )
    baskets, sellers, orphans = {}, {}, []
    for row in rows:
        line = known[str(row["line_id"])]
        preferred = next((s for s in line.sellers if s.is_preferred), None)
        supplier_id = row.get("supplier_id") or (preferred.supplier_id if preferred else None)
        if supplier_id is None:
            orphans.append(line.label)
            continue
        if supplier_id not in sellers:
            sellers[supplier_id] = suppliers.available(establishment_id, supplier_id)
        place = line.request.warehouse
        if place is None or place.status != StockStatus.ACTIVE:
            place = warehouses.serving(establishment_id)
        basket = baskets.setdefault((supplier_id, place.pk), Basket(sellers[supplier_id], place))
        _add(basket, line, _wanted(line, row.get("quantity"), line.left))
    if orphans:
        raise Refused(
            f"Choisissez un fournisseur pour : {', '.join(orphans)}.", code="FOURNISSEUR_REQUIS"
        )
    return sorted(baskets.values(), key=lambda b: (b.supplier.name, b.warehouse.name))


def _add(basket, line, quantity) -> None:
    item = line.stock_item
    if item is None:
        basket.lines.append(
            Bought(
                None,
                line.label,
                line.unit,
                ONE,
                department_id=line.request.department_id,
                sources=[(line, quantity)],
            )
        )
        return
    for row in basket.lines:
        if row.item and row.item.pk == item.pk:
            row.sources.append((line, quantity))
            return
    # Le même conditionnement que la ligne de commande choisira.
    supply = next((s for s in line.sellers if s.supplier_id == basket.supplier.pk), None)
    unit, factor = item.purchase_unit, item.purchase_factor or ONE
    if supply:
        unit, factor = supply.purchase_unit, supply.factor
    basket.lines.append(Bought(item, item.name, unit, factor, supply, sources=[(line, quantity)]))


def convert(establishment_id, rows) -> list[PurchaseOrder]:
    """Prépare une commande brouillon par fournisseur ; elle suivra son propre circuit
    (RG-DAC-04). Les demandes sont verrouillées : deux acheteurs ne commandent pas deux fois."""
    with transaction.atomic():
        ids = PurchaseRequestLine.objects.filter(
            pk__in=[row["line_id"] for row in rows], request__establishment_id=establishment_id
        ).values_list("request_id", flat=True)
        locked = list(
            PurchaseRequest.objects.select_for_update().filter(pk__in=set(ids)).order_by("pk")
        )
        made = []
        for basket in plan(establishment_id, rows):
            order = orders.create(
                establishment_id=establishment_id,
                supplier_id=basket.supplier.pk,
                warehouse_id=basket.warehouse.pk,
                lines=[
                    {
                        "stock_item_id": row.item.pk if row.item else None,
                        "label": row.label,
                        "unit": row.unit,
                        "department_id": row.department_id,
                        "quantity": row.quantity,
                    }
                    for row in basket.lines
                ],
            )
            written = orders.open_of(order).lines.order_by("position")
            for row, line in zip(basket.lines, written, strict=True):
                for source, quantity in row.sources:
                    PurchaseRequestLink.objects.create(
                        request_line=source, order=order, line_key=line.line_key, quantity=quantity
                    )
            numbers = {s.request.number for row in basket.lines for s, _ in row.sources}
            audit.record("purchase_request.convert", order, after={"requests": sorted(numbers)})
            made.append(order)
        _refresh(locked)
    return made


def origins(order) -> list[dict]:
    """Demandes d'origine d'une commande, pour l'acheteur et l'approbateur (6.2)."""
    links = PurchaseRequestLink.objects.filter(order=order).select_related(
        "request_line__request__department"
    )
    return [
        {
            "line_key": link.line_key,
            "request_id": link.request_line.request_id,
            "number": link.request_line.request.number,
            "department": link.request_line.request.department.name,
            "needed_on": link.request_line.request.needed_on,
            "urgent": link.request_line.request.urgent,
        }
        for link in links.order_by("request_line__request__needed_on", "created_at", "pk")
    ]


def check(order, version) -> None:
    """À la soumission : pas plus que le validé, sauf l'arrondi au conditionnement (RG-DAC-03) ;
    et rien hors demande si l'établissement l'exige."""
    if order.direct:
        return
    _linked(order)  # Verrou : le reste à commander ne bouge plus pendant le contrôle.
    links = list(PurchaseRequestLink.objects.filter(order=order).select_related("request_line"))
    asked = defaultdict(Decimal)
    for link in links:
        asked[link.line_key] += link.quantity
    valid = orders.current_of(order)
    before = {r.line_key: progress.ordered(r) for r in valid.lines.all()} if valid else {}
    supplies = {
        row.stock_item_id: row
        for row in SupplierItem.objects.filter(
            supplier_id=order.supplier_id, status=ListStatus.ACTIVE
        )
    }
    required = parameters.get("purchasing.request_required", order.establishment_id)
    above, alone = [], []
    for line in version.lines.select_related("stock_item").order_by("position"):
        quantity = progress.ordered(line)
        if quantity <= before.get(line.line_key, ZERO):
            continue  # Déjà accordé dans la version en vigueur.
        need = asked.get(line.line_key)
        if need is None:
            alone.append(line.label)
        elif line.stock_item_id:
            most = packed(need, line.factor, supplies.get(line.stock_item_id)) * line.factor
            if quantity > most.quantize(PRECISION):
                above.append(line.label)
        elif quantity > need:
            above.append(line.label)
    if above:
        raise Refused(
            f"Plus que la quantité validée dans la demande : {', '.join(above)}. Réduisez-la.",
            code="QUANTITE_NON_VALIDEE",
        )
    if required and alone:
        raise Refused(
            f"Cet établissement ne commande que sur demande validée : {', '.join(alone)}.",
            code="DEMANDE_OBLIGATOIRE",
        )
    lines = {link.request_line_id: link.request_line for link in links}
    twice = [
        lines[pk].label
        for pk, row in figures(lines.values()).items()
        if row.ordered > row.need and any(part.order.pk == order.pk for part in row.parts)
    ]
    if twice:
        raise Refused(
            f"Déjà commandé ailleurs, ou plus demandé : {', '.join(twice)}. Réduisez ou retirez la"
            " ligne.",
            code="QUANTITE_NON_VALIDEE",
        )


def soon(request, days) -> bool:
    """Date de besoin plus proche que le délai habituel du fournisseur (4.1)."""
    if days is None or request.needed_on is None:
        return False
    today = movements.day_of(request.establishment_id)
    return request.needed_on < today + timedelta(days=days)

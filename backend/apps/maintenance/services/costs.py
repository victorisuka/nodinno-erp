"""Coût d'un ordre : main-d'œuvre, pièces et prestataire (EF-MNT-06, section 5.3).

Une donnée de gestion, sans aucune écriture (décision M5) : la pièce, la facture et la paie sont
déjà comptabilisées par leur module. Ce qui n'a pas de prix se dit, il ne s'estime pas.
"""

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, notifications, parameters
from apps.socle.services import money

from ..models import OrderExpense, WorkOrder
from . import common, orders

RATE = "maintenance.hourly_rate"
READS = "maintenance_report.view"
LABOUR, PARTS, PROVIDER = "main_d_oeuvre", "pieces", "prestataire"
MISSING = (LABOUR, PARTS, PROVIDER)
MAX_EXPENSES = 50
ZERO, HOUR = Decimal(0), Decimal(3600)


@dataclass
class Costs:
    currency: str
    minutes: int = 0
    # Vides : personne n'a donné le prix. `missing` dit lesquels manquent au total.
    hourly_rate: Decimal | None = None
    labour: Decimal | None = None
    parts: Decimal | None = None
    provider: Decimal | None = None
    missing: list = field(default_factory=list)
    final: bool = False

    @property
    def total(self) -> Decimal:
        return sum((x for x in (self.labour, self.parts, self.provider) if x is not None), ZERO)


def rate(establishment_id) -> Decimal | None:
    """Taux horaire interne ; vide tant que l'établissement ne l'a pas fixé (décision N8)."""
    try:
        found = Decimal(str(parameters.get(RATE, establishment_id) or 0))
    except InvalidOperation:
        return None
    return found if found > 0 else None


def seconds(order) -> int:
    return round(
        sum((t.ended_at - t.started_at).total_seconds() for t in order.times.all() if t.ended_at)
    )


def of(order, *, hourly_rate=None) -> Costs:
    """Coût à cet instant ; celui d'un ordre clôturé ne bouge plus (RG-MPR-04)."""
    if order.cost_currency:
        return Costs(
            currency=order.cost_currency,
            minutes=order.worked_minutes or 0,
            hourly_rate=order.hourly_rate,
            labour=order.labour_cost,
            parts=order.parts_cost,
            provider=order.provider_cost,
            missing=list(order.cost_missing),
            final=True,
        )
    currency = order.establishment.main_currency
    found = Costs(currency, hourly_rate=hourly_rate or rate(order.establishment_id))
    spent = seconds(order)
    found.minutes = round(spent / 60)
    if spent and found.hourly_rate is None:
        found.missing.append(LABOUR)
    elif spent:
        found.labour = money.quantize(spent * found.hourly_rate / HOUR, currency)
    used = [part for part in order.parts.all() if part.used]
    if used:
        found.parts = sum(
            (
                money.quantize(part.used * part.unit_cost, currency)
                for part in used
                if part.unit_cost is not None
            ),
            ZERO,
        )
        if any(part.unit_cost is None for part in used):
            found.missing.append(PARTS)
    paid = list(order.expenses.all())
    if paid:
        found.provider = sum((row.amount for row in paid), ZERO)
    elif order.assignee_kind == WorkOrder.Assignee.PROVIDER:
        found.missing.append(PROVIDER)
    return found


def settled(order) -> dict:
    """Ce que la clôture écrit sur l'ordre, une fois pour toutes."""
    found = of(order)
    return {
        "cost_currency": found.currency,
        "worked_minutes": found.minutes,
        "hourly_rate": found.hourly_rate,
        "labour_cost": found.labour,
        "parts_cost": found.parts,
        "provider_cost": found.provider,
        "total_cost": found.total,
        "cost_missing": found.missing,
    }


def published(order) -> dict:
    """Coûts joints à `maintenance.work_order_closed`."""

    def plain(value):
        return None if value is None else str(value)

    return {
        "currency": order.cost_currency,
        "labour": plain(order.labour_cost),
        "parts": plain(order.parts_cost),
        "provider": plain(order.provider_cost),
        "total": plain(order.total_cost),
        "missing": order.cost_missing,
    }


def tell_accountant(order) -> None:
    """Grosse réparation « à étudier comme immobilisation » : le comptable décide (5.3)."""
    if not order.to_capitalise or not common.active(order.establishment_id, "accounting"):
        return
    notifications.notify_holders(
        "fixed_asset.edit",
        order.establishment_id,
        "maintenance.to_capitalise",
        number=order.number,
        title=order.title,
        amount=f"{order.total_cost} {order.cost_currency}",
    )


# Prestataire.


def invoices(establishment_id, query="") -> list[dict]:
    """Factures des Achats bonnes à payer ou payées, avec ce qui n'est encore sur aucun ordre."""
    if not common.active(establishment_id, "purchasing"):
        return []
    from apps.purchasing.services import charges

    found = charges.listing(establishment_id, common.text(query))
    taken = _taken([row["id"] for row in found])
    for row in found:
        row["left"] = max(row["amount"] - taken.get(row["id"], ZERO), ZERO)
    return found


def _taken(refs) -> dict:
    found = {}
    for row in OrderExpense.objects.filter(invoice_ref__in=refs):
        found[row.invoice_ref] = found.get(row.invoice_ref, ZERO) + row.amount
    return found


def add_expense(order_id, *, amount, label="", invoice_id=None) -> OrderExpense:
    """Montant saisi, ou part d'une facture des Achats : jamais plus que la facture en tout."""
    with transaction.atomic():
        order = orders.opened(order_id, within=(*WorkOrder.LIVE, WorkOrder.Status.DONE))
        currency = order.establishment.main_currency
        amount = money.quantize(amount, currency)
        if amount < 0:
            raise Refused("Un montant n'est pas négatif.", code="MONTANT_INVALIDE")
        if order.expenses.count() >= MAX_EXPENSES:
            raise Refused(f"Un ordre porte au plus {MAX_EXPENSES} montants.", code="TROP_DE_LIGNES")
        if invoice_id is None:
            label = common.needed(label, "Dites à quoi correspond ce montant.", "NOM_OBLIGATOIRE")
        else:
            label = _invoiced(order, invoice_id, amount)
        row = OrderExpense.objects.create(
            order=order,
            label=label[:200],
            amount=amount,
            invoice_ref=invoice_id,
            added_by_id=current().user_id,
        )
        audit.record(
            "work_order.expense", order, after={"label": row.label, "amount": str(row.amount)}
        )
        common.changed()
    return row


def _invoiced(order, invoice_id, amount) -> str:
    if not common.active(order.establishment_id, "purchasing"):
        raise Refused("Le module Achats n'est pas actif ici.", code="ACHATS_INACTIF")
    from apps.purchasing.services import charges

    # Verrouillée : deux ordres ne prennent pas la même part au même moment.
    invoice = charges.locked(order.establishment_id, invoice_id)
    if invoice is None:
        raise Refused("Facture inconnue ou pas encore bonne à payer.", code="FACTURE_INCONNUE")
    if order.expenses.filter(invoice_ref=invoice_id).exists():
        raise Refused("Cette facture est déjà sur l'ordre.", code="FACTURE_DEJA_PRISE")
    left = invoice["amount"] - _taken([invoice_id]).get(invoice_id, ZERO)
    if amount > left:
        raise Refused(
            f"Il reste {left} {invoice['currency']} de cette facture à répartir.",
            code="MONTANT_INVALIDE",
        )
    return f"{invoice['supplier']}, facture {invoice['number']}"


def remove_expense(order_id, expense_id) -> None:
    with transaction.atomic():
        order = orders.opened(order_id, within=(*WorkOrder.LIVE, WorkOrder.Status.DONE))
        row = order.expenses.select_for_update().get(pk=expense_id)
        audit.record(
            "work_order.expense_removed",
            order,
            before={"label": row.label, "amount": str(row.amount)},
        )
        row.delete()
        common.changed()

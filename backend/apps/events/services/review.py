"""Bilan d'un événement (10.6) : devis, réel, coûts et marge, hors taxe.

Un coût inconnu ne vaut pas zéro : la ligne sort du calcul de la marge, et son nombre s'affiche.
Le bilan s'arrête avec la facture finale ; un prix d'achat changé ensuite n'y touche plus.
"""

from collections import defaultdict
from decimal import Decimal

from apps.socle.services import money

from ..models import LineFamily
from . import account, deposits, tabs

ZERO = Decimal(0)
SUPPLEMENT, TAB = "supplement", "consommation"
# Dans cet ordre à l'écran ; l'hébergement se facture à l'hôtel.
GROUPS = (*(f for f in LineFamily.values if f != LineFamily.LODGING), SUPPLEMENT, TAB)


def of(booking, found=None) -> dict | None:
    """Bilan arrêté, sinon celui du moment. Vide sans contrat signé."""
    if booking.review:
        return _read(booking.review)
    found = found or account.view(booking)
    if found is None:
        return None
    currency = found["quote"].currency
    groups = defaultdict(lambda: {"planned": ZERO, "real": ZERO})
    planned, real = _Costs(), _Costs()
    for row in found["lines"]:
        group = groups[row["group"]]
        group["planned"] += row["planned_ht"]
        group["real"] += row["total_ht"]
        if row["group"] != TAB:
            real.add(row["total_ht"], row["cost"], row["count"])
        if row["group"] not in (TAB, SUPPLEMENT):
            planned.add(row["planned_ht"], row["cost"], row["planned"])
    for charge in tabs.charges(booking):
        for line in charge.lines:
            real.add(_in(line["total_ht"], charge, currency), _in(line["cost"], charge, currency))
    return {
        "currency": currency,
        "groups": [{"group": name, **groups[name]} for name in GROUPS if name in groups],
        "planned": found["quote"].total_ht,
        "real": found["total_ht"],
        "planned_margin": planned.margin(currency),
        "real_margin": real.margin(currency),
    }


def _in(value, charge, currency) -> Decimal | None:
    if value is None:
        return None
    value = Decimal(value)
    if charge.currency == currency:
        return value
    return money.convert(value, charge.currency, currency)["amount"]


class _Costs:
    def __init__(self):
        self.sold = self.cost = ZERO
        self.unknown = 0

    def add(self, sold, cost, count=1) -> None:
        if cost is None:
            self.unknown += 1
            return
        self.sold += sold
        self.cost += cost * count

    def margin(self, currency) -> dict:
        margin = self.sold - self.cost
        return {
            "cost": money.quantize(self.cost, currency),
            "margin": money.quantize(margin, currency),
            "percent": (margin * 100 / self.sold).quantize(Decimal("0.1")) if self.sold else None,
            "unknown": self.unknown,
        }


MONEY = ("planned", "real", "cost", "margin", "percent")


def frozen(value):
    """Montants en texte, pour la base."""
    if isinstance(value, dict):
        return {key: frozen(row) for key, row in value.items()}
    if isinstance(value, list):
        return [frozen(row) for row in value]
    return str(value) if isinstance(value, Decimal) else value


def _read(value, name=""):
    if isinstance(value, dict):
        return {key: _read(row, key) for key, row in value.items()}
    if isinstance(value, list):
        return [_read(row) for row in value]
    return Decimal(value) if name in MONEY and value is not None else value


def complete(booking) -> dict | None:
    """Tout ce que l'écran du bilan montre à côté des montants."""
    found = of(booking)
    if found is None:
        return None
    return {
        **found,
        "booking": booking,
        "guests_planned": deposits.contract(booking).guests,
        "included": [
            {
                "name": item.item_name,
                "planned": tabs.planned(item, booking),
                "used": item.used,
            }
            for item in (booking.tab.items.order_by("position") if hasattr(booking, "tab") else ())
        ],
    }

"""Valeur des points non utilisés (8.5) : une promesse faite aux membres, chiffrée chaque mois.

Aucune écriture comptable : l'expert-comptable décide du traitement (16.6). Un compte négatif ne
réduit pas ce qui est promis aux autres membres.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.services import domain_events
from apps.socle.services import money

from ..models import LoyaltyMovement, LoyaltyValue
from . import criteria
from . import loyalty_program as programs

VIEW = "loyalty_value.view"
SHOWN = 24


def on(day) -> dict | None:
    """Les points promis à la fin de ce jour-là, à la valeur du point alors en vigueur."""
    rules = programs.in_force(day)
    if rules is None:
        return None
    totals = defaultdict(int)
    rows = LoyaltyMovement.objects.filter(occurred_on__lte=day).values_list(
        "account_id", "account__merged_into_id"
    )
    for account, holder, points in rows.order_by().annotate(n=Sum("points")):
        totals[holder or account] += points
    owed = [points for points in totals.values() if points > 0]
    points = sum(owed)
    return {
        "points": points,
        "accounts": len(owed),
        "point_value": rules.point_value,
        "currency": rules.currency,
        "value": money.quantize(points * Decimal(rules.point_value), rules.currency),
    }


def close_months(today=None) -> int:
    """Arrête les mois finis qui ne le sont pas encore ; rejouable sans effet."""
    today = today or timezone.localdate()
    first = programs.published().order_by("valid_from").first()
    if first is None:
        return 0
    latest = LoyaltyValue.objects.order_by("-month").first()
    month = criteria.months_before(latest.month, -1) if latest else first.valid_from.replace(day=1)
    count = 0
    while (after := criteria.months_before(month, -1)) <= today:
        with transaction.atomic():
            row, created = LoyaltyValue.objects.get_or_create(
                month=month, defaults=on(after - datetime.timedelta(days=1))
            )
            if created:
                count += 1
                domain_events.publish(
                    "crm.points_liability_calculated",
                    {
                        "month": row.month.isoformat(),
                        "points": row.points,
                        "value": str(row.value),
                        "currency": row.currency,
                    },
                    producer="crm",
                )
        month = after
    return count


def shown(today) -> dict:
    return {"now": on(today), "months": list(LoyaltyValue.objects.order_by("-month")[:SHOWN])}

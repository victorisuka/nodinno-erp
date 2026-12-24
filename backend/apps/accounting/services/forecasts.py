"""Prévision de trésorerie, par semaine et par devise (section 9.4, EF-ACC-17).

Elle porte sur toute la société : ses comptes de banque et de caisse ne se partagent pas entre
établissements. Rien n'est écrit en comptabilité.
"""

import datetime
from calendar import monthrange
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce

from apps.core.errors_identity import Refused
from apps.core.services import audit, modules, parameters
from apps.pms.services import reservations
from apps.purchasing.services import commitments
from apps.socle.services import money

from ..models import (
    Account,
    CashSchedule,
    Entry,
    EntryLine,
    ExpenseInvoice,
    MatchingLine,
    PaymentLine,
    PaymentOrder,
)
from . import assets, common, ledgers, matchings, payments, periods, treasury

ZERO, DAY, WEEK = Decimal(0), datetime.timedelta(days=1), datetime.timedelta(days=7)
Frequency = CashSchedule.Frequency
WEEKS = (4, 26)  # Au moins, au plus.
# Banques, établissements financiers, monnaie électronique, crédits de trésorerie et caisses ;
# puis ce qui est en chemin : valeurs à encaisser et virements entre comptes.
HELD, MOVING = ("52", "53", "55", "56", "57"), ("51", "58")
CUSTOMERS = "411"
OPENING, TRANSIT, INVOICES, PAYABLES, ORDERS, SCHEDULES = (
    "solde",
    "en_chemin",
    "clients",
    "fournisseurs",
    "commandes",
    "echeances",
)
SOURCES = (TRANSIT, INVOICES, PAYABLES, ORDERS, SCHEDULES)
STEPS = {Frequency.MONTHLY: 1, Frequency.QUARTERLY: 3, Frequency.YEARLY: 12}


# Échéances répétées.


def occurrences(row, start, end) -> list[datetime.date]:
    """Dates d'une échéance entre deux jours. Le 31 devient le dernier jour d'un mois plus court,
    sans se décaler pour les mois suivants."""
    end = min(end, row.last_on or end)
    if row.frequency == Frequency.ONCE:
        return [row.first_on] if start <= row.first_on <= end else []
    found, rank, day = [], 0, row.first_on
    while day <= end:
        if day >= start:
            found.append(day)
        rank += 1
        if row.frequency == Frequency.WEEKLY:
            day = row.first_on + rank * WEEK
        else:
            month = assets.shift(row.first_on, rank * STEPS[row.frequency])
            last = monthrange(month.year, month.month)[1]
            day = month.replace(day=min(row.first_on.day, last))
    return found


def save_schedule(ledger_id, data, *, schedule_id=None, expected_version=None) -> CashSchedule:
    values = {
        **data,
        "label": data["label"].strip(),
        "currency": money.currency(data["currency"]).code,
    }
    if not values["label"]:
        raise Refused("Donnez un nom à cette échéance.", code="NOM_OBLIGATOIRE")
    amount = values["amount"]
    if amount <= 0 or money.quantize(amount, values["currency"]) != amount:
        raise Refused("Donnez un montant positif.", code="MONTANT_INVALIDE")
    if values.get("last_on") and values["last_on"] < values["first_on"]:
        raise Refused("La dernière échéance précède la première.", code="DATE_INVALIDE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        if schedule_id:
            row = CashSchedule.objects.select_for_update().get(pk=schedule_id, ledger=ledger)
            common.check_version(row, expected_version)
            common.apply(row, values, action="cash_forecast.schedule")
            return row
        row = CashSchedule(ledger=ledger, **values)
        row.save()
        audit.record("cash_forecast.schedule", row, after={"label": row.label})
        common.changed()
    return row


def remove_schedule(ledger_id, schedule_id) -> None:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        row = CashSchedule.objects.select_for_update().get(pk=schedule_id, ledger=ledger)
        audit.record("cash_forecast.schedule_delete", row, before={"label": row.label})
        row.delete()
        common.changed()


# Ce qui alimente la prévision.


def _open(place, module) -> bool:
    return modules.situation().state(place.pk, module) != modules.State.INACTIVE


def _balances(ledger) -> list[dict]:
    """Solde actuel de chaque compte de trésorerie, dans sa devise."""
    found = []
    for account in Account.objects.filter(ledger=ledger).order_by("number"):
        if not account.number.startswith((*HELD, *MOVING)):
            continue
        rows = treasury.lines_of(ledger, account).filter(entry__status__in=Entry.BOOKED)
        amount = rows.aggregate(total=Sum("native"))["total"]
        if amount:
            found.append(
                {
                    "account_id": account.pk,
                    "number": account.number,
                    "label": account.label,
                    "currency": treasury.currency_of(ledger, account),
                    "amount": amount,
                    "moving": account.number.startswith(MOVING),
                }
            )
    return found


def delays(ledger, today) -> tuple[dict, Decimal]:
    """({client: retard moyen}, retard moyen de la société), en jours, sur les factures soldées
    depuis un an. Un paiement en avance compte pour zéro : la prévision reste prudente."""
    rows = (
        MatchingLine.objects.filter(
            matching__ledger=ledger,
            matching__undone_at__isnull=True,
            matching__settled_on__gt=today - datetime.timedelta(days=365),
            line__account__number__startswith=CUSTOMERS,
            line__debit__gt=0,
        )
        .exclude(matching__origin="correction")
        .annotate(
            head=Coalesce("line__third_party__merged_into_id", "line__third_party_id"),
            due=Coalesce("line__due_on", "line__entry__document_date"),
        )
        .values_list("head", "matching__settled_on", "due")
    )
    by_customer = {}
    for head, settled, due in rows:
        by_customer.setdefault(head, []).append(max((settled - due).days, 0))
    every = [value for values in by_customer.values() for value in values]

    def mean(values):
        return (Decimal(sum(values)) / len(values)).quantize(Decimal(1), ROUND_HALF_UP)

    return {head: mean(v) for head, v in by_customer.items()}, mean(every) if every else ZERO


def _customers(ledger, today):
    """(jour attendu, devise, montant, libellé) des factures clients ouvertes."""
    lines = matchings.with_left(
        EntryLine.objects.filter(
            entry__ledger=ledger,
            entry__status__in=Entry.BOOKED,
            account__number__startswith=CUSTOMERS,
        )
    ).exclude(left=0)
    late, usual = delays(ledger, today)
    for line in lines.select_related("entry", "third_party"):
        due = line.due_on or line.entry.document_date
        expected = due + int(late.get(line.head, usual)) * DAY
        amount = line.left if line.left_original is None else line.left_original
        name = line.third_party.name if line.third_party else ""
        yield expected, line.currency or ledger.currency, amount, name


def _suppliers(ledger):
    """(jour, devise, montant dû, libellé) : bonnes à payer, à approuver, avoirs et avances déduits.
    Une facture déjà dans un ordre prend la date de l'ordre : elle ne compte qu'une fois."""
    orders = {
        line.object_id: line.order.planned_on
        for line in PaymentLine.objects.filter(
            active=True, order__ledger=ledger, order__status__in=PaymentOrder.ACTIVE
        ).select_related("order")
    }
    for place in ledgers.places(ledger.legal_entity_id):
        for row in payments.payables(ledger, place.pk):
            day = orders.get(row.object_id) or row.due_on
            yield day, row.currency, row.amount, row.name
    for row in ExpenseInvoice.objects.filter(
        ledger=ledger, status=ExpenseInvoice.Status.TO_APPROVE
    ).select_related("third_party"):
        yield row.due_on, row.currency, row.total - row.paid_amount, row.third_party.name


def _orders(ledger, today):
    for place in ledgers.places(ledger.legal_entity_id):
        if _open(place, "purchasing"):
            for row in commitments.open_orders(place.pk, today):
                yield row.due_on, row.currency, row.amount, f"{row.number} {row.supplier}"


def _possible(ledger, start, end):
    for place in ledgers.places(ledger.legal_entity_id):
        if _open(place, "pms"):
            yield from reservations.expected_income(place.pk, start, end)


# Tableau.


def floor() -> Decimal:
    return Decimal(parameters.get("accounting.cash_floor", None))


def show(ledger, *, weeks=13) -> dict:
    """Une colonne par semaine, du lundi au dimanche ; la première commence aujourd'hui."""
    if not WEEKS[0] <= weeks <= WEEKS[1]:
        raise Refused(f"De {WEEKS[0]} à {WEEKS[1]} semaines.", code="DUREE_INVALIDE")
    today = periods.today()
    monday = today - today.weekday() * DAY
    starts = [today, *(monday + rank * WEEK for rank in range(1, weeks))]
    end = monday + weeks * WEEK - DAY
    tables, details = {}, []

    def table(currency):
        return tables.setdefault(
            currency,
            {
                "currency": currency,
                "opening": ZERO,
                "late": ZERO,
                "possible": [ZERO] * weeks,
                **{source: [ZERO] * weeks for source in SOURCES},
            },
        )

    def put(source, day, currency, amount, label):
        """Le passé tombe dans la première semaine ; l'au-delà ne compte pas."""
        day = max(day or today, today)
        if amount and day <= end:
            rank = (day - monday).days // 7
            table(currency)[source][rank] += amount
            details.append(
                {
                    "source": source,
                    "week": rank,
                    "day": day,
                    "currency": currency,
                    "amount": amount,
                    "label": label,
                }
            )

    accounts = _balances(ledger)
    for row in accounts:
        if row["moving"]:
            put(TRANSIT, today, row["currency"], row["amount"], f"{row['number']} {row['label']}")
        else:
            table(row["currency"])["opening"] += row["amount"]
    for day, currency, amount, label in _customers(ledger, today):
        if day < today:  # Déjà en retard sur l'habitude du client : personne ne sait quand.
            table(currency)["late"] += amount
        else:
            put(INVOICES, day, currency, amount, label)
    for day, currency, amount, label in _suppliers(ledger):
        put(PAYABLES, day, currency, -amount, label)
    for day, currency, amount, label in _orders(ledger, today):
        put(ORDERS, day, currency, -amount, label)
    for row in CashSchedule.objects.filter(ledger=ledger):
        for day in occurrences(row, today, end):
            put(
                SCHEDULES, day, row.currency, row.amount if row.incoming else -row.amount, row.label
            )
    for day, currency, amount in _possible(ledger, today, end):
        table(currency)["possible"][(day - monday).days // 7] += amount
    limit, found = floor(), []
    for currency in sorted(tables, key=lambda code: (code != ledger.currency, code)):
        row = tables[currency]
        balance, closing = row["opening"], []
        for rank in range(weeks):
            balance += sum((row[source][rank] for source in SOURCES), ZERO)
            closing.append(balance)
        # Le solde minimal est en monnaie légale ; une autre devise ne doit pas passer sous zéro.
        bottom = limit if currency == ledger.currency else ZERO
        found.append(
            {
                "currency": currency,
                "opening": row["opening"],
                "late": row["late"],
                "rows": [
                    {"source": source, "amounts": row[source]}
                    for source in SOURCES
                    if any(row[source])
                ],
                "closing": closing,
                "possible": row["possible"],
                "floor": bottom,
                "low": [rank for rank, amount in enumerate(closing) if amount < bottom],
            }
        )
    late, usual = delays(ledger, today)
    return {
        "today": today,
        "weeks": [
            {"start": start, "end": monday + (rank + 1) * WEEK - DAY}
            for rank, start in enumerate(starts)
        ],
        "accounts": accounts,
        "delay": usual,
        "tables": found,
        "details": sorted(details, key=lambda row: (row["day"], row["source"], row["label"])),
    }

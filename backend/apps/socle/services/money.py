"""Devises, arrondis et conversion (spécifications du Socle, 4.2 et décision S4).

Tout montant est un Decimal accompagné de sa devise ; aucun nombre à virgule flottante.
"""

import datetime
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Currency, ExchangeRate

ROUNDING = {
    Currency.Rounding.HALF_UP: ROUND_HALF_UP,
    Currency.Rounding.HALF_EVEN: ROUND_HALF_EVEN,
    Currency.Rounding.DOWN: ROUND_DOWN,
}
# Précision des calculs intermédiaires, avant l'arrondi final de chaque montant.
WORKING = Decimal("0.0000000001")


def currency(code: str) -> Currency:
    found = Currency.objects.filter(code=(code or "").upper()).first()
    if found is None:
        raise Refused(f"Devise inconnue de l'organisation : {code}", code="DEVISE_INCONNUE")
    return found


def quantize(amount, code: str, *, cash: bool = False) -> Decimal:
    """Arrondi selon la règle unique de la devise ; en caisse, au pas de la devise si défini."""
    unit = currency(code)
    mode = ROUNDING[unit.rounding]
    amount = Decimal(amount)
    if cash and unit.cash_increment:
        steps = (amount / unit.cash_increment).quantize(Decimal(1), rounding=mode)
        amount = steps * unit.cash_increment
    return amount.quantize(Decimal(1).scaleb(-unit.decimals), rounding=mode)


def smallest(code: str) -> Decimal:
    """Le plus petit montant de la devise."""
    return Decimal(1).scaleb(-currency(code).decimals)


def rate(source: str, target: str, at=None) -> Decimal:
    """Dernier taux au plus tard à la date ; à défaut, l'inverse du taux saisi (RG-DEV-02)."""
    source, target = source.upper(), target.upper()
    if source == target:
        return Decimal(1)
    at = at or timezone.now()
    direct = (
        ExchangeRate.objects.filter(source=source, target=target, valid_at__lte=at)
        .order_by("-valid_at")
        .first()
    )
    inverse = (
        ExchangeRate.objects.filter(source=target, target=source, valid_at__lte=at)
        .order_by("-valid_at")
        .first()
    )
    if direct and (inverse is None or direct.valid_at >= inverse.valid_at):
        return direct.rate
    if inverse:
        return (Decimal(1) / inverse.rate).quantize(WORKING)
    raise Refused(
        f"Aucun taux {source}/{target} à cette date : saisissez-le d'abord.",
        code="TAUX_CHANGE_ABSENT",
    )


def average(source: str, target: str, start, end) -> Decimal:
    """Taux moyen de la période : chaque jour compte avec le dernier taux connu ce jour-là. Un jour
    sans taux refuse le calcul : rien ne s'estime."""
    source, target = source.upper(), target.upper()
    if source == target:
        return Decimal(1)
    zone, day = timezone.get_current_timezone(), datetime.timedelta(days=1)
    midnight = datetime.datetime.combine(end + day, datetime.time.min, zone)
    known = [
        (row.valid_at, row.rate if row.source == source else Decimal(1) / row.rate)
        for row in ExchangeRate.objects.filter(
            Q(source=source, target=target) | Q(source=target, target=source),
            valid_at__lt=midnight,
        ).order_by("valid_at")
    ]
    total, current, rank, count = Decimal(0), None, 0, (end - start).days + 1
    for offset in range(count):
        limit = datetime.datetime.combine(start + (offset + 1) * day, datetime.time.min, zone)
        while rank < len(known) and known[rank][0] < limit:
            current, rank = known[rank][1], rank + 1
        if current is None:
            raise Refused(
                f"Aucun taux {source}/{target} au {start:%d/%m/%Y} : saisissez-le d'abord.",
                code="TAUX_CHANGE_ABSENT",
            )
        total += current
    return (total / count).quantize(WORKING)


def convert(amount, source: str, target: str, at=None) -> dict:
    """Montant converti et taux appliqué, à copier sur la pièce (section 4.2)."""
    applied = rate(source, target, at)
    return {
        "amount": quantize(Decimal(amount) * applied, target),
        "currency": target.upper(),
        "rate": applied,
    }


LINE_STEP = Decimal("0.0001")


def convert_line(line, source: str, target: str) -> dict:
    """Ligne déjà calculée (total, taxes, prix unitaire), au taux du jour : le hors taxe reste
    exactement le total moins les taxes. `discount_ht` et `cost` suivent s'ils y sont."""
    if source == target:
        return line

    def into(value):
        return convert(value, source, target)["amount"] if Decimal(value) else Decimal(0)

    total = into(line["total"])
    rows = [{**tax, "amount": into(tax["amount"])} for tax in line["taxes"]]
    total_ht = total - sum((tax["amount"] for tax in rows), Decimal(0))
    more = {key: into(line[key]) for key in ("discount_ht", "cost") if line.get(key) is not None}
    return {
        **line,
        **more,
        "total": total,
        "total_ht": total_ht,
        "unit_ht": ((total_ht + more.get("discount_ht", 0)) / line["quantity"]).quantize(LINE_STEP),
        "taxes": rows,
    }


def add_currency(
    *, code, name, symbol="", decimals=2, rounding=Currency.Rounding.HALF_UP, cash_increment=None
) -> Currency:
    code = code.strip().upper()
    if len(code) != 3 or not code.isalpha():
        raise Refused("Le code d'une devise a trois lettres (ISO 4217).")
    if Currency.objects.filter(code=code).exists():
        raise Refused("Cette devise existe déjà.", code="DEVISE_EXISTANTE")
    with transaction.atomic():
        unit = Currency.objects.create(
            code=code,
            name=name,
            symbol=symbol,
            decimals=decimals,
            rounding=rounding,
            cash_increment=cash_increment,
        )
        audit.record("currency.create", unit, after=audit.snapshot(unit))
    return unit


def update_currency(currency_id, **changes) -> Currency:
    """La règle d'arrondi ne change plus après la première facture (RG-TAX-03, RG-FAC-05)."""
    allowed = {"name", "symbol", "decimals", "rounding", "cash_increment"}
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        unit = Currency.objects.select_for_update().get(pk=currency_id)
        frozen = {"decimals", "rounding"} & {k for k, v in changes.items() if getattr(unit, k) != v}
        if unit.locked and frozen:
            raise Refused(
                "La règle d'arrondi est figée depuis la première facture.", code="DEVISE_FIGEE"
            )
        before = audit.snapshot(unit)
        for name, value in changes.items():
            setattr(unit, name, value)
        unit.full_clean(exclude=["organisation"], validate_unique=False, validate_constraints=False)
        unit.save()
        audit.record("currency.edit", unit, before=before, after=audit.snapshot(unit))
    return unit


def add_rate(*, source, target, rate, valid_at=None) -> ExchangeRate:
    """Saisie d'un taux ; plusieurs par jour sont possibles, aucun ne remplace l'ancien."""
    source, target = currency(source).code, currency(target).code
    if source == target:
        raise Refused("Un taux relie deux devises différentes.")
    if Decimal(rate) <= 0:
        raise Refused("Un taux de change est strictement positif.")
    with transaction.atomic():
        row = ExchangeRate.objects.create(
            source=source, target=target, rate=Decimal(rate), valid_at=valid_at or timezone.now()
        )
        audit.record(
            "exchange_rate.create",
            row,
            after={
                "pair": f"{source}/{target}",
                "rate": str(row.rate),
                "at": row.valid_at.isoformat(),
            },
        )
        from . import published

        published.exchange_rate_changed(row)
    return row

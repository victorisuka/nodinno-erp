"""Taxes datées et calcul d'un panier (spécifications du Socle, 4.1 et 4.3).

Un seul service de calcul pour tous les modules (risque 16.2 : arrondis différents).
Le hors-taxe d'un prix taxe incluse se retrouve en divisant, jamais en soustrayant.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.db import IntegrityError, transaction
from django.db.models import Case, Count, F, Q, Sum, When
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit

from ..models import (
    Invoice,
    InvoiceLineTax,
    SalesFamily,
    Tax,
    TaxEstablishment,
    TaxExemption,
    TaxRate,
)
from . import money

Kind = Tax.Kind
Mode = Tax.Mode
HUNDRED = Decimal(100)


@dataclass
class Line:
    quantity: Decimal
    unit_price: Decimal
    family: str = ""
    discount_percent: Decimal = Decimal(0)
    discount_amount: Decimal = Decimal(0)
    label: str = ""
    extra: dict = field(default_factory=dict)
    # Taxes copiées par un module à la saisie ; None : celles en vigueur à la date du calcul.
    taxes: list | None = None


def _copied(rows):
    """Taxe et taux tels que copiés : un changement de taux ne touche pas une vente en cours."""
    return [
        (
            SimpleNamespace(
                code=row["code"],
                name=row["name"],
                kind=row["kind"],
                mode=row["mode"],
                compound=row.get("compound", False),
            ),
            SimpleNamespace(value=Decimal(row["rate"]), currency=row.get("currency", "")),
        )
        for row in rows
    ]


# Gestion.


def _scope(tax, establishment_ids):
    TaxEstablishment.objects.filter(tax=tax).delete()
    ids = set(establishment_ids or [])
    if ids and Establishment.objects.filter(pk__in=ids).count() != len(ids):
        raise Refused("Choisissez des établissements de l'organisation.")
    for establishment_id in ids:
        TaxEstablishment.objects.create(tax=tax, establishment_id=establishment_id)


def _check_families(codes):
    unknown = set(codes or []) - set(SalesFamily.objects.values_list("code", flat=True))
    if unknown:
        raise Refused(f"Familles de vente inconnues : {', '.join(sorted(unknown))}")


def _check_value(kind, value, currency_code):
    if Decimal(value) < 0:
        raise Refused("Un taux de taxe ne peut pas être négatif.")
    if kind == Kind.PERCENT and Decimal(value) > HUNDRED:
        raise Refused("Un pourcentage de taxe ne dépasse pas 100.")
    if kind == Kind.FIXED:
        money.currency(currency_code)


def create_tax(
    *,
    code,
    name,
    kind,
    mode,
    value,
    valid_from=None,
    currency="",
    sequence=10,
    compound=False,
    families=(),
    establishment_ids=(),
) -> Tax:
    code = code.strip().upper()
    if Tax.objects.filter(code=code).exists():
        raise Refused("Une taxe porte déjà ce code.", code="TAXE_EXISTANTE")
    _check_value(kind, value, currency)
    _check_families(families)
    with transaction.atomic():
        tax = Tax.objects.create(
            code=code,
            name=name,
            kind=kind,
            mode=mode,
            sequence=sequence,
            compound=compound,
            families=sorted(set(families)),
        )
        _scope(tax, establishment_ids)
        TaxRate.objects.create(
            tax=tax,
            value=Decimal(value),
            currency=(currency or "").upper() if kind == Kind.FIXED else "",
            valid_from=valid_from or timezone.localdate(),
        )
        audit.record("tax.create", tax, after={**audit.snapshot(tax), "rate": str(value)})
    return tax


def update_tax(tax_id, *, name=None, sequence=None, families=None, establishment_ids=None) -> Tax:
    """Le type, le mode et la cascade restent ceux de la création : on ouvre une autre taxe."""
    with transaction.atomic():
        tax = Tax.objects.select_for_update().get(pk=tax_id)
        before = {**audit.snapshot(tax), "establishments": _establishments(tax)}
        if name is not None:
            tax.name = name
        if sequence is not None:
            tax.sequence = sequence
        if families is not None:
            _check_families(families)
            tax.families = sorted(set(families))
        tax.save()
        if establishment_ids is not None:
            _scope(tax, establishment_ids)
        after = {**audit.snapshot(tax), "establishments": _establishments(tax)}
        audit.record("tax.edit", tax, before=before, after=after)
    return tax


def _establishments(tax):
    return sorted(str(i) for i in tax.establishments.values_list("establishment_id", flat=True))


def change_rate(tax_id, *, value, valid_from, currency="") -> TaxRate:
    """Nouveau taux à une date : le précédent se clôt la veille, rien n'est réécrit (RG-TAX-01)."""
    with transaction.atomic():
        tax = Tax.objects.select_for_update().get(pk=tax_id)
        if tax.closed_on:
            raise Refused("Cette taxe est clôturée.", code="TAXE_CLOTUREE")
        _check_value(tax.kind, value, currency)
        last = tax.rates.order_by("-valid_from").first()
        if last and valid_from <= last.valid_from:
            raise Refused(
                "Un nouveau taux commence après le dernier taux enregistré.",
                code="TAUX_ANTERIEUR",
            )
        if last and (last.valid_to is None or last.valid_to > valid_from):
            last.valid_to = valid_from
            last.save()
        try:
            with transaction.atomic():
                rate = TaxRate.objects.create(
                    tax=tax,
                    value=Decimal(value),
                    valid_from=valid_from,
                    currency=currency.upper() if tax.kind == Kind.FIXED else "",
                )
        except IntegrityError:
            raise Refused(
                "Deux taux de cette taxe se chevaucheraient.", code="TAUX_CHEVAUCHANT"
            ) from None
        audit.record(
            "tax.rate",
            tax,
            before={"rate": None if last is None else str(last.value)},
            after={"rate": str(rate.value), "from": valid_from.isoformat()},
        )
    return rate


def close_tax(tax_id, *, on=None) -> Tax:
    """Une taxe utilisée ne se supprime pas : elle se clôture à une date (RG-TAX-04)."""
    on = on or timezone.localdate()
    with transaction.atomic():
        tax = Tax.objects.select_for_update().get(pk=tax_id)
        if tax.closed_on:
            raise Refused("Cette taxe est déjà clôturée.", code="TAXE_CLOTUREE")
        open_rate = tax.rates.filter(Q(valid_to__isnull=True) | Q(valid_to__gt=on)).first()
        if open_rate:
            if open_rate.valid_from >= on:
                raise Refused("Le dernier taux commence à cette date ou après.")
            open_rate.valid_to = on
            open_rate.save()
        tax.closed_on = on
        tax.save()
        audit.record(
            "tax.close", tax, before={"closed_on": None}, after={"closed_on": on.isoformat()}
        )
    return tax


def add_family(*, code, name) -> SalesFamily:
    code = code.strip().lower()
    if not code or SalesFamily.objects.filter(code=code).exists():
        raise Refused("Ce code de famille est vide ou déjà utilisé.")
    family = SalesFamily.objects.create(code=code, name=name)
    audit.record("sales_family.create", family, after={"code": code, "name": name})
    return family


def add_exemption(
    *, customer_id, tax_id=None, reason, reference="", valid_from=None, valid_to=None
):
    if not reason.strip():
        raise Refused("Une exonération exige un motif.", code="MOTIF_OBLIGATOIRE")
    exemption = TaxExemption.objects.create(
        customer_id=customer_id,
        tax_id=tax_id,
        reason=reason.strip(),
        reference=reference,
        valid_from=valid_from or timezone.localdate(),
        valid_to=valid_to,
    )
    audit.record("tax.exemption", exemption, after={"reason": exemption.reason, "tax": str(tax_id)})
    return exemption


def end_exemption(exemption_id, *, on=None) -> TaxExemption:
    on = on or timezone.localdate()
    exemption = TaxExemption.objects.select_for_update().get(pk=exemption_id)
    if exemption.valid_to and exemption.valid_to <= on:
        raise Refused("Cette exonération est déjà terminée.")
    before = {"valid_to": None if exemption.valid_to is None else exemption.valid_to.isoformat()}
    exemption.valid_to = max(on, exemption.valid_from + timedelta(days=1))
    exemption.save()
    audit.record(
        "tax.exemption_end",
        exemption,
        before=before,
        after={"valid_to": exemption.valid_to.isoformat()},
    )
    return exemption


# Calcul.


def applicable(*, establishment_id, family, on_date, customer_id=None):
    """Taxes et taux en vigueur pour une ligne, dans l'ordre d'application."""
    rates = TaxRate.objects.filter(
        Q(valid_to__isnull=True) | Q(valid_to__gt=on_date), valid_from__lte=on_date
    ).select_related("tax")
    exempt_all, exempt = False, set()
    if customer_id:
        exemptions = TaxExemption.objects.filter(
            Q(valid_to__isnull=True) | Q(valid_to__gt=on_date),
            customer_id=customer_id,
            valid_from__lte=on_date,
        )
        for exemption in exemptions:
            if exemption.tax_id is None:
                exempt_all = True
            exempt.add(exemption.tax_id)
    scoped = {}
    for tax_id, establishment in TaxEstablishment.objects.values_list("tax_id", "establishment_id"):
        scoped.setdefault(tax_id, set()).add(establishment)
    result = []
    for rate in rates:
        tax = rate.tax
        if tax.closed_on and tax.closed_on <= on_date:
            continue
        if tax.families and family not in tax.families:
            continue
        if tax.pk in scoped and establishment_id not in scoped[tax.pk]:
            continue
        if exempt_all or tax.pk in exempt:
            continue
        result.append((tax, rate))
    return sorted(result, key=lambda pair: (pair[0].sequence, pair[0].code))


def known(codes) -> dict:
    """{code: taxe} : sa nature, son rang et sa cascade ne changent jamais."""
    return {tax.code: tax for tax in Tax.objects.filter(code__in=set(codes))}


def base_of(net, code, amounts, found):
    """Base d'une taxe en pourcentage, dont les montants d'une ligne sont `amounts` ({code:
    montant}) : le hors taxe, plus les taxes d'avant si elle s'applique en cascade. Vide pour un
    montant fixe. `found` : voir `known`."""
    tax = found.get(code)
    if tax is None:
        return net
    if tax.kind != Kind.PERCENT:
        return None
    if tax.compound:
        for other, amount in amounts.items():
            row = found.get(other)
            if row and (row.sequence, row.code) < (tax.sequence, tax.code):
                net += amount
    return net


def issued(establishment_ids, start, end) -> list[dict]:
    """Taxes des factures et avoirs émis entre deux dates, par code et par taux de change
    (interface de la Comptabilité) ; un avoir est négatif."""
    sign = Case(
        When(line__invoice__kind=Invoice.Kind.CREDIT_NOTE, then=-F("amount")), default=F("amount")
    )
    return list(
        InvoiceLineTax.objects.filter(
            line__invoice__establishment__in=establishment_ids,
            line__invoice__issue_date__range=(start, end),
        )
        .exclude(line__invoice__number="")
        .values(
            code=F("tax_code"),
            currency=F("line__invoice__currency"),
            main_currency=F("line__invoice__main_currency"),
            exchange_rate=F("line__invoice__exchange_rate"),
            day=F("line__invoice__issue_date"),
        )
        .annotate(total=Sum(sign), pieces=Count("line__invoice", distinct=True))
        .order_by("code", "day")
    )


def _amounts(base, quantity, pairs, currency, on_date, preset=None):
    """Montants exacts des taxes pour un hors-taxe donné, dans l'ordre d'application."""
    amounts, running = [], Decimal(0)
    for index, (tax, rate) in enumerate(pairs):
        if preset is not None and index in preset:
            amount = preset[index]
        elif tax.kind == Kind.PERCENT:
            amount = (base + (running if tax.compound else 0)) * rate.value / HUNDRED
        else:
            unit = rate.value
            if rate.currency and rate.currency != currency:
                unit = unit * money.rate(rate.currency, currency, on_date)
            amount = unit * quantity
        amounts.append(amount)
        running += amount
    return amounts


def calculate(
    lines,
    *,
    establishment_id,
    currency,
    on_date=None,
    customer_id=None,
    prices_include_tax=False,
) -> dict:
    """Détail d'un panier : hors-taxe, taxe par ligne puis totaux par taux (RG-TAX-03).

    `prices_include_tax` : le prix affiché contient toutes ses taxes, même celles que le pays
    ajoute d'habitude au hors-taxe (carte d'un restaurant).
    """
    on_date = on_date or timezone.localdate()
    currency = money.currency(currency).code
    result_lines, totals = [], {}
    for line in lines:
        quantity, price = Decimal(line.quantity), Decimal(line.unit_price)
        if quantity <= 0 or price < 0:
            raise Refused("Quantité positive et prix non négatif exigés.")
        gross = quantity * price
        discount = Decimal(line.discount_amount) + gross * Decimal(line.discount_percent) / HUNDRED
        if discount < 0 or discount > gross:
            raise Refused("La remise dépasse le montant de la ligne.", code="REMISE_INVALIDE")
        net = gross - discount
        pairs = (
            _copied(line.taxes)
            if line.taxes is not None
            else applicable(
                establishment_id=establishment_id,
                family=line.family,
                on_date=on_date,
                customer_id=customer_id,
            )
        )
        included = [
            i for i, (tax, _) in enumerate(pairs) if prices_include_tax or tax.mode == Mode.INCLUDED
        ]
        # Le prix contient ses taxes incluses : total(h) = F*h + C, d'où le hors-taxe exact.
        if included:
            subset = [pairs[i] for i in included]
            constant = sum(_amounts(Decimal(0), quantity, subset, currency, on_date))
            factor = 1 + sum(_amounts(Decimal(1), quantity, subset, currency, on_date)) - constant
            base = (net - constant) / factor
        else:
            base = net
        exact_included = dict(
            zip(
                included,
                _amounts(base, quantity, [pairs[i] for i in included], currency, on_date),
                strict=True,
            )
        )
        rounded_included = {i: money.quantize(v, currency) for i, v in exact_included.items()}
        # Hors-taxe arrondi tel que hors-taxe + taxes incluses = prix net, au centime près.
        ht = money.quantize(net, currency) - sum(rounded_included.values(), Decimal(0))
        exact = _amounts(base, quantity, pairs, currency, on_date, preset=exact_included)
        line_taxes = []
        for index, (tax, rate) in enumerate(pairs):
            amount = rounded_included.get(index, money.quantize(exact[index], currency))
            line_taxes.append(
                {
                    "code": tax.code,
                    "name": tax.name,
                    "kind": tax.kind,
                    "mode": tax.mode,
                    "rate": rate.value,
                    "amount": amount,
                }
            )
            entry = totals.setdefault(
                (tax.code, rate.value),
                {
                    "code": tax.code,
                    "name": tax.name,
                    "rate": rate.value,
                    "base": Decimal(0),
                    "amount": Decimal(0),
                },
            )
            entry["base"] += ht
            entry["amount"] += amount
        added = sum(
            (t["amount"] for i, t in enumerate(line_taxes) if i not in rounded_included), Decimal(0)
        )
        included_total = sum(rounded_included.values(), Decimal(0))
        result_lines.append(
            {
                "label": line.label,
                "family": line.family,
                "quantity": quantity,
                "unit_price": price,
                "discount": money.quantize(discount, currency),
                "total_ht": ht,
                "taxes": line_taxes,
                "total": ht + included_total + added,
            }
        )
    total_ht = sum((line["total_ht"] for line in result_lines), Decimal(0))
    total = sum((line["total"] for line in result_lines), Decimal(0))
    return {
        "currency": currency,
        "date": on_date,
        "lines": result_lines,
        "taxes": list(totals.values()),
        "total_ht": total_ht,
        "total_tax": total - total_ht,
        "total": total,
    }


# Remise faite après le calcul, taxes comprises.


def reduced(rows, before, after, currency) -> list[dict]:
    """Taxes d'une ligne ramenée de `before` à `after`, taxes comprises.

    Une taxe d'un montant fixe ne suit pas le prix ; les autres suivent ce qui reste. « full »
    garde la taxe d'avant la remise.
    """
    zero = Decimal(0)
    fulls = [Decimal(tax.get("full", tax["amount"])) for tax in rows]
    pairs = list(zip(rows, fulls, strict=True))
    fixed = sum((full for tax, full in pairs if tax["kind"] == Kind.FIXED), zero)
    result = []
    for tax, full in pairs:
        if not after or before == fixed:
            left = zero
        elif tax["kind"] == Kind.FIXED:
            left = min(full, after)
        else:
            left = money.quantize(full * max(after - fixed, zero) / (before - fixed), currency)
        result.append({**tax, "amount": str(left), "full": str(full)})
    return result


def shares(weights, amount, currency) -> list[Decimal]:
    """Répartit un montant au prorata ; la somme est exacte, au centime près."""
    whole = sum(weights, Decimal(0))
    reached = given = Decimal(0)
    result = []
    for weight in weights:
        reached += weight
        until = amount if reached == whole else amount * reached / whole
        until = money.quantize(until, currency) if whole else given
        result.append(until - given)
        given = until
    return result

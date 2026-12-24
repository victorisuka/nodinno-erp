"""Moteur d'imputation : des faits et des règles aux lignes d'une écriture (7.1).

Une pièce n'est jamais comptabilisée au hasard : règle, compte, taux ou service absent, elle est
refusée avec son motif, et devient une anomalie.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Exists, OuterRef, Q

from apps.core.errors_identity import Refused
from apps.socle.services import money

from ..models import Account, RuleLine, RuleVersion, StockFamily, ThirdParty
from . import accounts, third_parties
from .integration import CLEARING, DEDUCTED, Element, TaxPart
from .kinds import KINDS, UNSTOCKED

ZERO = Decimal(0)
PRECISION = Decimal(1).scaleb(-10)
MAX_ROUNDING = 10  # Unités de la devise, sur la taxe d'un document.
Side, Source, Amount = RuleLine.Side, RuleLine.Source, RuleLine.Amount
STATE = "44"  # Comptes de l'État, dont les lignes de taxe portent un taux et une base.
CONDITIONS = ("tax", "method", "family", "establishment")


@dataclass
class Row:
    """Une ligne à écrire, avant la création éventuelle de son tiers."""

    side: str
    account: Account
    department: object
    third_party: ThirdParty | None
    party: object
    currency: str
    rate: Decimal | None
    piece: object = None  # Facture ou encaissement suivi, sur un compte lettrable (8.2).
    original: Decimal = ZERO
    legal: Decimal = ZERO
    from_method: bool = False
    taxes: list = field(default_factory=list)  # `TaxPart`
    deducted: bool = False


@dataclass
class Posting:
    rows: list[Row]
    versions: list[str] = field(default_factory=list)


class Rules:
    """Règles publiées d'un dossier, chargées une fois. `trial` : version à l'essai, qui prend la
    place de celles de sa règle, à côté des règles déjà essayées qui n'ont encore rien publié :
    sinon les premières règles ne montreraient jamais une écriture entière."""

    def __init__(self, ledger, trial=None):
        self.ledger = ledger
        used = Q(status__in=RuleVersion.LIVE)
        if trial is not None:
            live = RuleVersion.objects.filter(rule=OuterRef("rule"), status__in=RuleVersion.LIVE)
            used |= Q(~Exists(live), status=RuleVersion.Status.TESTED)
        found = (
            RuleVersion.objects.filter(used, rule__ledger=ledger)
            .select_related("rule")
            .prefetch_related("lines__account", "lines__department", "lines__third_party")
        )
        self.trial = trial
        self.by_kind = defaultdict(list)
        for version in found:
            if trial is None or version.rule_id != trial.rule_id:
                self.by_kind[version.rule.kind].append(version)
        if trial is not None:
            self.by_kind[trial.rule.kind].append(trial)
        self.natures = {
            row.name.casefold(): row.nature for row in StockFamily.objects.filter(ledger=ledger)
        }
        self.numbers = {row.number: row for row in accounts.with_children(ledger.accounts.all())}

    def family_of(self, element) -> str:
        """Condition « famille » : pour un achat ou un stock, la nature de la famille."""
        if not KINDS[element.kind].natures:
            return element.family
        if not element.stocked:
            return UNSTOCKED
        if nature := self.natures.get(element.family.casefold()):
            return nature
        raise Refused(
            f"Donnez une nature comptable à la famille d'articles « {element.family} »."
            if element.family
            else "Donnez une nature comptable aux articles sans famille.",
            code="FAMILLE_SANS_NATURE",
        )

    def _covers(self, version, day) -> bool:
        if version is self.trial:
            return True
        return version.valid_from <= day and (version.valid_to is None or day <= version.valid_to)

    def find(self, kind, day, establishment_id, *, family="", tax="", method="") -> RuleVersion:
        """La plus précise gagne : taxe ou moyen, puis famille, puis établissement."""
        asked = {
            "tax": tax,
            "method": method,
            "family": family,
            "establishment": str(establishment_id),
        }
        best, score = None, None
        for version in self.by_kind[kind]:
            if not self._covers(version, day):
                continue
            rule = version.rule
            wanted = {
                "tax": rule.tax,
                "method": rule.method,
                "family": rule.family,
                "establishment": str(rule.establishment_id or ""),
            }
            if any(value and value != asked[name] for name, value in wanted.items()):
                continue
            rank = tuple(bool(wanted[name]) for name in CONDITIONS)
            if best is None or rank > score:
                best, score = version, rank
        if best is None:
            details = " ".join(filter(None, (family, tax, method)))
            raise Refused(
                f"Aucune règle publiée au {day:%d/%m/%Y} pour « {KINDS[kind].label} »"
                f"{f' ({details})' if details else ''}.",
                code="REGLE_ABSENTE",
            )
        return best

    def method_account(self, number, method, day, establishment_id) -> tuple[Account, str | None]:
        """Le compte réglé sur le moyen de paiement ; à défaut, celui de la règle."""
        if number:
            if account := self.numbers.get(number):
                return account, None
            raise Refused(
                f"Le compte {number}, réglé sur un moyen de paiement, n'est pas dans le plan.",
                code="COMPTE_ABSENT",
            )
        version = self.find("treasury", day, establishment_id, method=method)
        return account_of(version.lines.all()[0]), str(version.pk)


def account_of(line) -> Account:
    if line.account is None:
        raise Refused("Une ligne de la règle n'a pas de compte.", code="REGLE_INCOMPLETE")
    return line.account


def _add_tax(row, element) -> None:
    """Cumule par code et par taux ; une base inconnue le reste."""
    part = TaxPart(element.tax, element.tax_rate, element.tax_base, element.value.amount)
    for rank, known in enumerate(row.taxes):
        if (known.code, known.rate) == (part.code, part.rate):
            unknown = known.base is None or part.base is None
            base = None if unknown else known.base + part.base
            row.taxes[rank] = TaxPart(part.code, part.rate, base, known.amount + part.amount)
            return
    row.taxes.append(part)


def _detail(rows, parts) -> None:
    """Répartit par taux la taxe récupérable d'un achat. Son total comptabilisé fait foi : le
    document en diffère d'un arrondi. Au-delà, la ligne reste sans détail."""
    found = [row for row in rows if row.deducted]
    if not parts or len(found) != 1:
        return
    row = found[0]
    gap = row.original - sum((part.amount for part in parts), ZERO)
    unit = Decimal(1).scaleb(-money.currency(row.currency).decimals)
    if abs(gap) <= MAX_ROUNDING * unit:
        last = parts[-1]
        row.taxes = [*parts[:-1], TaxPart(last.code, last.rate, last.base, last.amount + gap)]


def compute(rules: Rules, elements: list[Element], *, establishment_id, day, parts=()) -> Posting:
    """Lignes cumulées par compte, tiers, service, devise et taux ; l'arrondi reste visible.
    `parts` : taxe récupérable d'un achat, par taux."""
    legal_currency = rules.ledger.currency
    rows, versions = {}, []

    def used(pk):
        if pk and pk not in versions:
            versions.append(pk)

    exchanged = cleared = False
    for element in elements:
        if not element.value.amount:
            continue
        exchanged = exchanged or element.kind == "cash_change"
        cleared = cleared or element.kind in CLEARING
        version = rules.find(
            element.kind,
            day,
            establishment_id,
            family=rules.family_of(element),
            tax=element.tax,
            method=element.method,
        )
        used(str(version.pk))
        for line in version.lines.all():
            counter = line.amount == Amount.COUNTER and element.counter is not None
            value = element.counter if counter else element.value
            from_method = line.source == Source.METHOD
            if from_method:
                number = element.counter_account if counter else element.account
                account, more = rules.method_account(number, element.method, day, establishment_id)
                used(more)
            else:
                account = account_of(line)
            party = None
            if account.is_control and line.third_party is None:
                party = element.counter_party if counter else element.party
            piece = element.counter_piece if counter else element.piece
            if not account.is_matchable:
                piece = None
            rate = value.rate(legal_currency)
            department = line.department if account.number[0] in "67" else None
            key = (
                line.side,
                account.pk,
                department and department.pk,
                line.third_party_id,
                party,
                value.currency,
                rate,
                piece,
            )
            row = rows.get(key)
            if row is None:
                row = rows[key] = Row(
                    side=line.side,
                    account=account,
                    department=department,
                    third_party=line.third_party if account.is_control else None,
                    party=party,
                    currency=value.currency,
                    rate=rate,
                    piece=piece,
                )
            row.original += value.amount
            if not counter and account.number.startswith(STATE):
                row.deducted = row.deducted or element.kind in DEDUCTED
                if element.tax:
                    _add_tax(row, element)
            row.from_method = row.from_method or from_method
            if rate is None:
                main = element.value
                row.legal += money.quantize(main.amount * main.rate(legal_currency), legal_currency)
    found = [row for row in rows.values() if row.original]
    _detail(found, parts)
    _legal(rules, found, establishment_id, day, len(elements), exchanged, used, cleared)
    return Posting([row for row in found if row.legal], versions)


def _legal(
    rules, rows, establishment_id, day, extra=0, exchanged=False, used=None, cleared=False
) -> None:
    """Contre-valeur de chaque ligne en monnaie légale, puis l'écart sur sa propre ligne."""
    legal_currency = rules.ledger.currency
    for row in rows:
        if row.rate is not None:
            row.legal = money.quantize(row.original * row.rate, legal_currency)
    conversions = len(rows) + extra
    ignored = used or (lambda pk: None)
    _round(rules, rows, establishment_id, day, conversions, exchanged, ignored, cleared)


def manual(rules, rows, *, establishment_id, day, due_on=None) -> list[dict]:
    """Lignes d'une facture de frais ou d'un règlement, dont les comptes sont déjà choisis."""
    _legal(rules, rows, establishment_id, day)
    rows = [row for row in rows if row.legal]
    return contents(rules.ledger, rows, establishment_id=establishment_id, day=day, due_on=due_on)


def _round(rules, rows, establishment_id, day, conversions, exchanged, used, cleared=False) -> None:
    """RG-FIS-06 : l'écart de conversion a sa propre ligne, jamais réparti en silence. `cleared` :
    la facture solde une réception comptée à un autre taux ; l'écart est un écart de change."""
    gap = sum((row.legal if row.side == Side.DEBIT else -row.legal for row in rows), ZERO)
    if not gap:
        return
    currency = rules.ledger.currency
    # Une unité par conversion au plus ; la monnaie rendue suit un autre taux.
    limit = conversions * Decimal(1).scaleb(-money.currency(currency).decimals)
    rates = {row.rate for row in rows if row.currency != currency}
    moved = cleared and len(rates) > 1 and _agree(rows)
    if not (exchanged or moved) and (
        abs(gap) > limit or all(row.currency == currency for row in rows)
    ):
        raise Refused(
            f"Cette pièce laisse un écart de {abs(gap)} {currency} : ses montants ne se "
            "correspondent pas.",
            code="CONTENU_INCOHERENT",
        )
    name = "exchange" if moved else "rounding"
    version = rules.find(f"{name}_{'gain' if gap > 0 else 'loss'}", day, establishment_id)
    used(str(version.pk))
    line = version.lines.all()[0]
    rows.append(
        Row(
            side=Side.CREDIT if gap > 0 else Side.DEBIT,
            account=account_of(line),
            department=line.department,
            third_party=line.third_party,
            party=None,
            currency=currency,
            rate=Decimal(1),
            original=abs(gap),
            legal=abs(gap),
        )
    )


def _agree(rows) -> bool:
    """Dans sa devise, la pièce est équilibrée : seuls les taux diffèrent."""
    totals = defaultdict(Decimal)
    for row in rows:
        totals[row.currency] += row.original if row.side == Side.DEBIT else -row.original
    return not any(totals.values())


def _taxes(row, currency) -> list[dict]:
    """Les parts en monnaie légale : leur somme fait la ligne, au centime près."""
    rate, left, found = row.legal / row.original, row.legal, []
    for part in row.taxes[:-1]:
        amount = money.quantize(part.amount * rate, currency)
        left -= amount
        found.append((part, amount))
    if row.taxes:
        found.append((row.taxes[-1], left))
    return [
        {
            "code": part.code,
            "rate": part.rate,
            "base": None if part.base is None else money.quantize(part.base * rate, currency),
            "amount": amount,
        }
        for part, amount in found
        if amount
    ]


def contents(ledger, rows, *, establishment_id, day, due_on=None) -> list[dict]:
    """Lignes prêtes pour l'écriture ; l'auxiliaire du client ou de l'agence naît ici."""
    ready = []
    for row in rows:
        third_party = row.third_party
        if third_party is None and row.party is not None:
            third_party = third_parties.ensure(ledger, row.account, row.party)
        item = {
            "account_id": row.account.pk,
            "third_party_id": third_party and third_party.pk,
            "establishment_id": establishment_id,
            "department_id": row.department and row.department.pk,
            row.side: row.legal,
            "due_on": due_on if third_party else None,
            "piece_id": row.piece,
            "taxes": _taxes(row, ledger.currency),
        }
        if row.currency != ledger.currency:
            item |= {
                "currency": row.currency,
                "original_amount": row.original,
                "rate": row.rate or (row.legal / row.original).quantize(PRECISION),
                "rate_date": day,
            }
        ready.append(item)
    return ready


def shown(rows) -> list[dict]:
    """Pour l'essai d'une règle : compte et montants, sans rien écrire."""
    return [
        {
            "account_number": row.account.number,
            "account_label": row.account.label,
            "department": row.department.label if row.department else "",
            "third_party": row.third_party.name
            if row.third_party
            else (row.party.name if row.party else ""),
            "debit": row.legal if row.side == Side.DEBIT else ZERO,
            "credit": row.legal if row.side == Side.CREDIT else ZERO,
        }
        for row in rows
    ]

"""Écriture créée depuis une ligne de relevé : frais, intérêts, versement de cartes (9.2 et 9.3).

L'écriture naît pointée avec sa ligne. Elle suit le réglage de son journal, comme celle d'un
règlement : en brouillard, une personne qui a le droit de valider la relit. Un versement de cartes
solde le compte d'attente pour son montant brut, et la commission va en charge.
"""

import datetime
from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.models import Tax
from apps.socle.services import money

from ..models import Account, Department, Entry, Pointing, RuleLine, ThirdParty, TreasuryLine
from . import (
    chain,
    common,
    entries,
    expenses,
    integration,
    ledgers,
    matchings,
    posting,
    treasury,
)

Side = RuleLine.Side
ZERO = Decimal(0)
MAX_PARTS, MAX_SETTLED = 20, 200


def _refuse(text, code="ECRITURE_INCOMPLETE"):
    raise Refused(text, code=code)


def _settled(ledger, account, line_ids, amount, statement) -> list:
    """Les encaissements que ce versement solde : en entier, ou les plus anciens d'abord."""
    ids = set(line_ids)
    if len(ids) > MAX_SETTLED:
        _refuse(f"{MAX_SETTLED} encaissements au plus par versement.")
    rows = list(treasury.clearing_lines(ledger).filter(pk__in=ids, account=account))
    if len(rows) != len(ids):
        _refuse(
            "Un de ces encaissements n'est plus en attente : relisez la liste.", "LIGNE_POINTEE"
        )
    left = sum((left_of(row, statement.currency, ledger.currency) for row in rows), ZERO)
    if left * amount <= 0 or abs(amount) > abs(left):
        _refuse(
            f"Les encaissements choisis font {money.quantize(abs(left), statement.currency)} "
            f"{statement.currency}, et ce versement en solde "
            f"{money.quantize(abs(amount), statement.currency)}.",
            "MONTANT_TROP_GRAND",
        )
    return [str(row.pk) for row in rows]


def left_of(line, currency, legal) -> Decimal:
    """Reste d'une ligne d'attente, dans la devise du relevé."""
    if line.currency == currency:
        return line.left_original
    if currency == legal:
        return line.left
    _refuse(f"Un de ces encaissements n'est pas en {currency}.", "DEVISE_DIFFERENTE")


def create(
    ledger_id, statement_id, line_id, *, establishment_id, parts, label="", reserved=False
) -> Pointing:
    """`parts` : contreparties, dans la devise du relevé et dans son sens (une commission retenue
    sur un versement est négative) ; leur somme est le montant de la ligne."""
    if not 0 < len(parts) <= MAX_PARTS:
        _refuse(f"Une ligne a de 1 à {MAX_PARTS} contreparties.")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        statement = treasury.opened(ledger, statement_id)
        line = treasury.open_bank(statement).filter(pk=line_id).first()
        if line is None:
            if TreasuryLine.objects.filter(
                pk=line_id, statement__journal=statement.journal
            ).exists():
                _refuse("Cette ligne est déjà pointée.", "LIGNE_POINTEE")
            raise TreasuryLine.DoesNotExist
        if line.position == 0:
            _refuse(
                "Le solde de départ se pointe avec les écritures d'avant, ou la balance "
                "d'ouverture.",
                "SOLDE_DE_DEPART",
            )
        if not ledgers.places(ledger.legal_entity_id).filter(pk=establishment_id).exists():
            _refuse("Choisissez un établissement.", "AXE_OBLIGATOIRE")
        rows, settles = _rows(
            ledger, statement, line, parts, establishment_id=establishment_id, reserved=reserved
        )
        entry = entries.post(
            ledger,
            journal=statement.journal,
            day=line.date,
            label=(label.strip() or line.label or statement.name)[:200],
            number=line.reference[:60],
            rows=rows,
        )
        bank_line = treasury.lines_of(ledger, statement.journal.account).get(entry=entry)
        group = treasury._point(
            ledger,
            statement,
            [line],
            [bank_line],
            origin=Pointing.Origin.ENTRY,
            entry=entry,
            settles=settles,
        )
        audit.record(
            "bank_statement.create_entry",
            group,
            after={
                "entry": chain.name(entry),
                "line": f"{line.date.isoformat()} {line.amount} {line.label}"[:200],
            },
        )
        if entry.status in Entry.BOOKED:  # Validée dès sa naissance, avant son pointage.
            settle(matchings._Rules(ledger), entry)
        common.changed()
    return group


def _rows(ledger, statement, line, parts, *, establishment_id, reserved) -> tuple[list, list]:
    code, day = statement.currency, line.date
    at = datetime.datetime.combine(day, datetime.time(23, 59, 59), datetime.UTC)
    rate = integration.Value(ZERO, code, at=at).rate(ledger.currency)
    rules, rows, settles = posting.Rules(ledger), [], []

    def add(account, amount, *, department=None, third_party=None, taxes=()):
        """`amount` : dans le sens du compte de banque ; sa contrepartie va de l'autre côté."""
        rows.append(
            posting.Row(
                side=Side.CREDIT if amount > 0 else Side.DEBIT,
                account=account,
                department=department,
                third_party=third_party,
                party=None,
                currency=code,
                rate=rate,
                original=abs(amount),
                taxes=list(taxes),
            )
        )

    add(statement.journal.account, -line.amount)
    whole = ZERO
    for rank, part in enumerate(parts, start=1):
        amount = part["amount"]
        if not amount or money.quantize(amount, code) != amount:
            _refuse(f"Contrepartie {rank} : ce montant n'est pas possible.", "MONTANT_INVALIDE")
        whole += amount
        account = Account.objects.get(pk=part["account_id"], ledger=ledger)
        if account.pk == statement.journal.account_id:
            _refuse(f"Contrepartie {rank} : choisissez un autre compte que celui du relevé.")
        if part.get("line_ids"):
            found = _settled(ledger, account, part["line_ids"], amount, statement)
            settles.append({"account_id": str(account.pk), "line_ids": found})
        elif account.is_reserved and not reserved:  # RG-ECR-06
            _refuse(
                f"Le compte {account.number} est réservé aux écritures automatiques.",
                "COMPTE_RESERVE",
            )
        department = part.get("department_id") and Department.objects.get(
            pk=part["department_id"], ledger=ledger
        )
        party = part.get("third_party_id") and ThirdParty.objects.get(
            pk=part["third_party_id"], ledger=ledger
        )
        tax, tax_amount = (part.get("tax") or "").strip(), part.get("tax_amount") or ZERO
        if tax_amount:
            _check_tax(rank, tax, tax_amount, amount, code)
            rule = rules.find("expense_tax", day, establishment_id, tax=tax).lines.all()[0]
            base = abs(amount) - tax_amount
            detail = integration.TaxPart(tax, expenses.rate_of(tax, day), base, tax_amount)
            add(posting.account_of(rule), -tax_amount, third_party=rule.third_party, taxes=[detail])
            amount += tax_amount
        add(
            account,
            amount,
            department=department if account.number[0] in "67" else None,
            third_party=party or None,
        )
    if whole != line.amount:
        _refuse(
            f"Les contreparties font {money.quantize(whole, code)} {code}, et la ligne du relevé "
            f"{money.quantize(line.amount, code)}.",
            "TOTAL_DIFFERENT",
        )
    contents = posting.manual(rules, rows, establishment_id=establishment_id, day=day)
    return contents, settles


def _check_tax(rank, tax, tax_amount, amount, code) -> None:
    """La taxe est écrite sur l'avis de la banque ; son taux vient du Socle (RG-FIS-03)."""
    if not Tax.objects.filter(code=tax).exists():
        _refuse(f"Contrepartie {rank} : taxe inconnue.", "TAXE_INCONNUE")
    if (
        amount >= 0
        or not 0 < tax_amount < abs(amount)
        or money.quantize(tax_amount, code) != tax_amount
    ):
        _refuse(
            f"Contrepartie {rank} : la taxe à récupérer fait partie d'une somme payée.",
            "MONTANT_INVALIDE",
        )


def settle(rules, entry) -> None:
    """À la validation : le versement se lettre avec ses encaissements. Ce qui manque reste
    ouvert, et un écart de change prend sa règle."""
    group = Pointing.objects.filter(entry=entry).exclude(settles=[]).first()
    if group is None:
        return
    for row in group.settles:
        rows = matchings.open_lines(rules.ledger).filter(account_id=row["account_id"])
        own = list(rows.filter(entry=entry))
        others = list(rows.filter(pk__in=row["line_ids"]))
        if own and others:
            matchings._tried(_settle, rules, [*own, *others])


def _settle(rules, lines) -> int:
    matchings._match(rules, lines, mode=matchings.PARTIAL, origin=matchings.Origin.AUTOMATIC)
    return 1

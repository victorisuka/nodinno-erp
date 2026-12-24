"""Banque et monnaie électronique : relevés, pointage et état de rapprochement (section 9).

Un relevé reste dans la devise de son compte. Pointer, c'est dire que des lignes du relevé et des
lignes du compte racontent la même chose : les deux côtés font toujours le même montant. L'état
s'arrête quand tout le reste est expliqué.
"""

import datetime
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Case, Count, DecimalField, Exists, F, OuterRef, Prefetch, Q, Sum, When
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, mfa, notifications, parameters
from apps.socle.services import cash, money

from ..models import (
    Account,
    BankAccount,
    Entry,
    EntryLine,
    Journal,
    PaymentOrder,
    PointedEntryLine,
    PointedStatementLine,
    Pointing,
    SourceDocument,
    TreasuryLine,
    TreasuryStatement,
)
from . import accounts, bank_files, chain, common, entries, ledgers, matchings, periods, posting

Status, Origin = TreasuryStatement.Status, Pointing.Origin
ZERO = Decimal(0)
MONEY = DecimalField(max_digits=24, decimal_places=4)
RECONCILED = (Journal.Type.BANK, Journal.Type.MOBILE)
MANAGE = "bank_statement.manage"
CASH_PREFIX = "57"
MAX_SHOWN, MAX_POINTED = 1000, 200
# Une opération passe en quelques jours ; au-delà d'un mois, un même montant ne dit plus rien.
NEAR, FAR = 5, 31
HIGH, MEDIUM, LOW = "forte", "moyenne", "faible"


# Comptes.


def journal_of(ledger, journal_id) -> Journal:
    row = Journal.objects.select_related("account").get(pk=journal_id, ledger=ledger)
    if row.type not in RECONCILED:
        raise Refused(
            "Seuls une banque et un opérateur de monnaie électronique ont un relevé.",
            code="RAPPROCHEMENT_IMPOSSIBLE",
        )
    return row


def currency_of(ledger, account) -> str:
    return account.currency or ledger.currency


def signed(foreign):
    """Montant d'une ligne dans la devise du compte : positif au débit, donc entré."""
    if not foreign:
        return F("debit") - F("credit")
    return Case(
        When(debit=0, then=-F("original_amount")), default=F("original_amount"), output_field=MONEY
    )


def lines_of(ledger, account):
    foreign = currency_of(ledger, account) != ledger.currency
    return EntryLine.objects.filter(entry__ledger=ledger, account=account).annotate(
        native=signed(foreign)
    )


def booked(ledger, account, until=None):
    rows = lines_of(ledger, account).filter(entry__status__in=Entry.BOOKED)
    return rows.filter(entry__entry_date__lte=until) if until else rows


def total(rows) -> Decimal:
    return rows.aggregate(total=Sum("native"))["total"] or ZERO


def _last(journal) -> TreasuryStatement | None:
    return TreasuryStatement.objects.filter(journal=journal).order_by("-starts_on").first()


def set_account(ledger_id, journal_id, *, bank, number=None) -> BankAccount:
    """Coordonnées du compte, chiffrées. `number` absent : le numéro reste celui d'avant."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        journal = journal_of(ledger, journal_id)
        row = BankAccount.objects.filter(journal=journal).first() or BankAccount(
            ledger=ledger, journal=journal, version=0
        )
        before = {"bank": row.bank, "account": row.hint and f"…{row.hint}"}
        row.bank = bank.strip()
        if number is not None:
            number = "".join(number.split())
            row.number_encrypted = mfa._fernet().encrypt(number.encode()).decode() if number else ""
            row.hint = number[-4:]
        row.version += 1
        row.save()
        audit.record(
            "bank_account.edit",
            row,
            before=before,
            after={"bank": row.bank, "account": row.hint and f"…{row.hint}"},
        )
        common.changed()
    return row


def overview(ledger) -> dict:
    """Soldes de trésorerie, dernier relevé de chaque compte, et fonds des caisses (9.1)."""
    journals = list(
        Journal.objects.select_related("account")
        .filter(ledger=ledger, status=Journal.Status.ACTIVE, type__in=Journal.TREASURY)
        .order_by("type", "code")
    )
    details = {row.journal_id: row for row in BankAccount.objects.filter(ledger=ledger)}
    waiting = dict(
        TreasuryLine.objects.filter(statement__ledger=ledger, pointed=None)
        .order_by()
        .values_list("statement__journal")
        .annotate(count=Count("pk"))
    )
    floats, rows = _floats(ledger), []
    for journal in journals:
        account, own = journal.account, details.get(journal.pk)
        balance = total(booked(ledger, account))
        row = {
            "journal_id": journal.pk,
            "code": journal.code,
            "label": journal.label,
            "type": journal.type,
            "account_id": account.pk,
            "account_number": account.number,
            "currency": currency_of(ledger, account),
            "balance": balance,
            "bank": own.bank if own else "",
            "hint": own.hint if own else "",
            "waiting": waiting.get(journal.pk, 0),
            "statement": _last(journal) if journal.type in RECONCILED else None,
            "till": None,
            "till_gap": None,
        }
        if till := floats.get(account.pk):
            row["till"] = till["amount"] if till["settled"] else None
            row["till_gap"] = balance - till["amount"] if till["settled"] else None
        rows.append(row)
    return {"accounts": rows, "clearing": _clearing_balances(ledger)}


def _floats(ledger) -> dict:
    """{compte: fonds laissés dans ses caisses} (RG-TRE-05), quand toutes sont validées."""
    sites = [place.pk for place in ledgers.covered(ledger.legal_entity_id)]
    rules, found = posting.Rules(ledger), {}
    for till in cash.tills(sites):
        try:
            account, _ = rules.method_account(
                till["accounting_account"], "especes", periods.today(), till["establishment_id"]
            )
        except Refused:  # Moyen sans compte : les encaissements sont déjà en anomalie.
            continue
        row = found.setdefault(account.pk, {"amount": ZERO, "settled": True})
        amount = till["amount"]
        if till["currency"] != currency_of(ledger, account) or amount is None:
            row["settled"] = False
            continue
        row["amount"] += amount
        row["settled"] = row["settled"] and till["settled"]
    return found


def _clearing_filter() -> Q:
    found = Q()
    for prefix in accounts.CLEARING:
        found |= Q(account__number__startswith=prefix)
    return found


def _clearing_balances(ledger) -> list[dict]:
    """Chèques, cartes et virements internes : ce qui n'est pas encore revenu à zéro."""
    rows = (
        EntryLine.objects.filter(
            _clearing_filter(), entry__ledger=ledger, entry__status__in=Entry.BOOKED
        )
        .order_by("account__number")
        .values("account_id", number=F("account__number"), title=F("account__label"))
        .annotate(balance=Sum(F("debit") - F("credit")))
    )
    return [row for row in rows if row["balance"]]


# Caisse sous zéro (RG-TRE-04).


def watch(ledger, entry_ids) -> int:
    """Signale une caisse que ces écritures font passer sous zéro."""
    touched = (
        Account.objects.filter(
            Q(number__startswith=CASH_PREFIX) | Q(journals__type=Journal.Type.CASH),
            lines__entry__in=entry_ids,
        )
        .distinct()
        .order_by("number")
    )
    count = 0
    for account in touched:
        rows = booked(ledger, account)
        balance = total(rows)
        if balance >= 0 or balance - total(rows.filter(entry__in=entry_ids)) < 0:
            continue
        code = currency_of(ledger, account)
        people = {
            member.pk
            for place in ledgers.places(ledger.legal_entity_id)
            for member in notifications.holders(MANAGE, place.pk)
        }
        for pk in people:
            notifications.notify(
                pk,
                "cash_account.negative",
                account=f"{account.number} {account.label}",
                amount=f"{money.quantize(balance, code)} {code}",
            )
        count += 1
    return count


# Relevés.


def _incoherent(text, code="RELEVE_INCOHERENT"):
    raise Refused(text, code=code)


def import_statement(
    ledger_id,
    journal_id,
    *,
    name,
    content,
    template,
    starts_on=None,
    ends_on=None,
    opening=None,
    closing=None,
) -> TreasuryStatement:
    """Lit le fichier, vérifie la continuité et les soldes, puis enregistre les lignes."""
    template = bank_files.checked(template)
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        journal = journal_of(ledger, journal_id)
        fingerprint = hashlib.sha256(content).hexdigest()
        rows = TreasuryStatement.objects.filter(journal=journal)
        if known := rows.filter(file_hash=fingerprint).first():  # RG-TRE-01
            raise Refused(
                f"Ce fichier est déjà importé : « {known.name} ».", code="RELEVE_EN_DOUBLE"
            )
        lines, first, last_balance = bank_files.parse(content, template)
        code = currency_of(ledger, journal.account)
        starts_on, ends_on = starts_on or lines[0]["date"], ends_on or lines[-1]["date"]
        previous = _last(journal)
        if opening is None:
            opening = first if first is not None else previous and previous.closing_balance
        closing = last_balance if closing is None else closing
        if opening is None or closing is None:
            _incoherent("Écrivez le solde de départ et le solde final du relevé.")
        _check_dates(lines, starts_on, ends_on, previous)
        for value in (opening, closing, *(line["amount"] for line in lines)):
            if money.quantize(value, code) != value:
                _incoherent(f"{value} a trop de décimales pour {code}.")

        def shown(value):
            return f"{money.quantize(value, code)} {code}"

        if previous and opening != previous.closing_balance:
            raise Refused(
                f"Le relevé précédent finit à {shown(previous.closing_balance)} et celui-ci "
                f"commence à {shown(opening)}.",
                code="RELEVE_DISCONTINU",
            )
        moved = sum((line["amount"] for line in lines), ZERO)
        if gap := closing - opening - moved:
            _incoherent(
                f"Le solde de départ et les lignes font {shown(opening + moved)}, et non "
                f"{shown(closing)} : il y a {shown(abs(gap))} d'écart."
            )
        statement = TreasuryStatement(
            ledger=ledger,
            journal=journal,
            name=name.strip()[:200] or f"{journal.code} {ends_on:%d/%m/%Y}",
            currency=code,
            starts_on=starts_on,
            ends_on=ends_on,
            opening_balance=opening,
            closing_balance=closing,
            file_hash=fingerprint,
        )
        statement.save()
        if previous is None and opening:
            start = {"date": starts_on, "amount": opening, "label": "Solde de départ"}
            _write(statement, [start], 0)
        _write(statement, lines, 1)
        _remember(ledger, journal, template)
        audit.record("bank_statement.import", statement, after=_trace(statement, len(lines)))
        if parameters.get("accounting.bank_auto_match", None):
            _exact(ledger, statement)
        common.changed()
    return statement


def _check_dates(lines, starts_on, ends_on, previous) -> None:
    days = [line["date"] for line in lines]
    if min(days) < starts_on or max(days) > ends_on:
        _incoherent(
            f"Ce relevé a des lignes du {min(days):%d/%m/%Y} au {max(days):%d/%m/%Y} : corrigez "
            "la période."
        )
    if ends_on > periods.today():
        _incoherent("Un relevé ne finit pas dans l'avenir.")
    if previous and starts_on <= previous.ends_on:
        raise Refused(
            f"Le relevé précédent va jusqu'au {previous.ends_on:%d/%m/%Y} : celui-ci commence "
            "après.",
            code="RELEVE_DISCONTINU",
        )


def _write(statement, rows, start) -> None:
    user_id = current().user_id
    TreasuryLine.objects.bulk_create(
        [
            TreasuryLine(
                organisation_id=statement.organisation_id,
                created_by_id=user_id,
                updated_by_id=user_id,
                statement=statement,
                position=position,
                **row,
            )
            for position, row in enumerate(rows, start=start)
        ],
        batch_size=500,
    )


def _remember(ledger, journal, template) -> None:
    row = BankAccount.objects.filter(journal=journal).first() or BankAccount(
        ledger=ledger, journal=journal
    )
    row.template = template
    row.save()


def _trace(statement, lines) -> dict:
    return {
        "name": statement.name,
        "starts_on": statement.starts_on.isoformat(),
        "ends_on": statement.ends_on.isoformat(),
        "opening": str(statement.opening_balance),
        "closing": str(statement.closing_balance),
        "lines": lines,
    }


def _locked(ledger, statement_id, expected_version=None) -> TreasuryStatement:
    row = (
        TreasuryStatement.objects.select_for_update(of=("self",))
        .select_related("journal__account")
        .get(pk=statement_id, ledger=ledger)
    )
    if expected_version is not None:
        common.check_version(row, expected_version)
    return row


def opened(ledger, statement_id, expected_version=None) -> TreasuryStatement:
    row = _locked(ledger, statement_id, expected_version)
    if row.status != Status.OPEN:
        raise Refused("Cet état est arrêté : il ne change plus.", code="ETAT_ARRETE")
    return row


def remove(ledger_id, statement_id) -> None:
    """Un relevé importé par erreur : le dernier, sans rien de pointé."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        statement = opened(ledger, statement_id)
        if _last(statement.journal).pk != statement.pk:
            raise Refused("Un relevé plus récent suit celui-ci.", code="RELEVE_SUIVI")
        if PointedStatementLine.objects.filter(line__statement=statement).exists():
            raise Refused("Dépointez d'abord ses lignes.", code="LIGNE_POINTEE")
        audit.record(
            "bank_statement.delete", statement, before=_trace(statement, statement.lines.count())
        )
        statement.delete()
        common.changed()


# État de rapprochement.


@dataclass
class State:
    bank: Decimal
    book: Decimal
    bank_lines: list = field(default_factory=list)  # Au relevé, pas dans les livres.
    book_lines: list = field(default_factory=list)  # Dans les livres, pas au relevé.
    drafts: int = 0  # Pointées avec une écriture qui reste à valider.

    @property
    def gap(self) -> Decimal:
        apart = sum((line.amount for line in self.bank_lines), ZERO)
        waiting = sum((line.native for line in self.book_lines), ZERO)
        return (self.bank - apart) - (self.book - waiting)


def _later(journal, day):
    """Pointages qui ne comptent pas encore à cette date : l'un de leurs côtés vient après, ou
    leur écriture n'est pas validée."""
    return (
        Pointing.objects.filter(journal=journal)
        .filter(
            Q(bank_lines__line__statement__ends_on__gt=day)
            | Q(book_lines__line__entry__entry_date__gt=day)
            | Q(book_lines__line__entry__status__in=Entry.DRAFTS)
        )
        .values("pk")
    )


def _apart(rows, link, journal, day):
    """Lignes qu'aucun pointage n'explique à cette date."""
    held = link.objects.filter(line=OuterRef("pk")).exclude(pointing__in=_later(journal, day))
    return rows.exclude(Exists(held))


def state(ledger, statement) -> State:
    journal, day = statement.journal, statement.ends_on
    rows = booked(ledger, journal.account, day)
    bank_rows = TreasuryLine.objects.filter(statement__journal=journal, statement__ends_on__lte=day)
    drafts = Pointing.objects.filter(
        bank_lines__line__statement=statement, entry__status__in=Entry.DRAFTS
    )
    return State(
        bank=statement.closing_balance,
        book=total(rows),
        bank_lines=list(
            _apart(bank_rows, PointedStatementLine, journal, day).order_by("date", "position")
        ),
        book_lines=list(
            _apart(rows, PointedEntryLine, journal, day)
            .select_related("entry__journal", "entry__year")
            .order_by("entry__entry_date", "entry__number", "position")
        ),
        drafts=drafts.distinct().count(),
    )


def close(ledger_id, statement_id, *, expected_version, notes=None) -> TreasuryStatement:
    """Arrête l'état : écart nul, et une explication pour chaque ligne du relevé en suspens."""
    notes = {str(key): text.strip()[:300] for key, text in (notes or {}).items()}
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        statement = opened(ledger, statement_id, expected_version)
        earlier = TreasuryStatement.objects.filter(
            journal=statement.journal, starts_on__lt=statement.starts_on, status=Status.OPEN
        )
        if waiting := earlier.order_by("starts_on").first():
            raise Refused(f"Arrêtez d'abord « {waiting.name} ».", code="RELEVE_PRECEDENT")
        found = state(ledger, statement)
        if found.drafts:
            raise Refused(
                f"{found.drafts} écriture(s) créée(s) depuis ce relevé reste(nt) à valider.",
                code="ECRITURES_A_VALIDER",
            )
        for line in found.bank_lines:
            if text := notes.get(str(line.pk)):
                line.note = text
                if line.statement_id == statement.pk:
                    line.save(update_fields=["note", "updated_at"])
            if not line.note:
                raise Refused(
                    "Expliquez chaque opération du relevé qui reste en suspens.",
                    code="JUSTIFICATION_OBLIGATOIRE",
                )
        if found.gap:  # RG-TRE-03
            raise Refused(
                f"Il reste {money.quantize(abs(found.gap), statement.currency)} "
                f"{statement.currency} d'écart.",
                code="ECART_NON_NUL",
            )
        statement.state = frozen(found)
        statement.status = Status.CLOSED
        statement.closed_at, statement.closed_by_id = timezone.now(), current().user_id
        statement.version += 1
        statement.save()
        Pointing.objects.filter(journal=statement.journal, closed_with=None).exclude(
            pk__in=_later(statement.journal, statement.ends_on)
        ).update(closed_with=statement)
        audit.record(
            "bank_statement.close",
            statement,
            after={
                "name": statement.name,
                "bank": str(found.bank),
                "book": str(found.book),
                "outstanding": len(found.bank_lines) + len(found.book_lines),
            },
        )
        common.changed()
    return statement


def frozen(found) -> dict:
    return {
        "bank": str(found.bank),
        "book": str(found.book),
        "bank_lines": [
            {
                "id": str(line.pk),
                "date": line.date.isoformat(),
                "reference": line.reference,
                "label": line.label,
                "amount": str(line.amount),
                "note": line.note,
            }
            for line in found.bank_lines
        ],
        "book_lines": [
            {
                "id": str(line.pk),
                "entry_id": str(line.entry_id),
                "date": line.entry.entry_date.isoformat(),
                "reference": chain.name(line.entry),
                "label": line.label or line.entry.label,
                "amount": str(line.native),
            }
            for line in found.book_lines
        ],
    }


# Pointage.


def open_bank(statement):
    """Lignes à pointer : celles de ce relevé, et celles restées en suspens avant lui."""
    return (
        TreasuryLine.objects.filter(
            statement__journal=statement.journal,
            statement__starts_on__lte=statement.starts_on,
            pointed=None,
        )
        .select_related("statement")
        .order_by("date", "statement__starts_on", "position")
    )


def open_book(ledger, statement):
    """Lignes du compte pas encore pointées ; une remise du dernier jour se compte un peu après."""
    limit = statement.ends_on + datetime.timedelta(days=NEAR)
    return (
        booked(ledger, statement.journal.account, limit)
        .filter(pointed=None)
        .select_related("entry__journal", "entry__year")
        .order_by("entry__entry_date", "entry__number", "position")
    )


def pointings(statement):
    """Groupes de ce relevé, et écritures annulées que la banque n'a pas vues."""
    link = Prefetch(
        "bank_lines", PointedStatementLine.objects.select_related("line").order_by("line__date")
    )
    own = PointedStatementLine.objects.filter(pointing=OuterRef("pk"))
    kept = Q(closed_with=statement)
    if statement.status == Status.OPEN:
        kept |= Q(closed_with=None)
    return (
        Pointing.objects.filter(journal=statement.journal)
        .filter(Exists(own.filter(line__statement=statement)) | (~Exists(own) & kept))
        .select_related("entry")
        .prefetch_related(link)
        .order_by("-created_at", "id")
    )


def _point(ledger, statement, bank, book, *, origin, entry=None, settles=()) -> Pointing:
    group = Pointing(
        ledger=ledger,
        journal=statement.journal,
        origin=origin,
        entry=entry,
        settles=list(settles),
    )
    group.save()
    for link, rows in ((PointedStatementLine, bank), (PointedEntryLine, book)):
        link.objects.bulk_create(
            link(
                organisation_id=group.organisation_id,
                created_by_id=current().user_id,
                updated_by_id=current().user_id,
                pointing=group,
                line=line,
            )
            for line in rows
        )
    return group


def _shown(bank, book) -> dict:
    return {
        "bank": [f"{line.date.isoformat()} {line.amount} {line.label}"[:120] for line in bank],
        "book": [f"{chain.name(line.entry)} {line.native}" for line in book],
    }


def point(ledger_id, statement_id, *, line_ids, entry_line_ids) -> Pointing:
    """Une ligne pour plusieurs écritures, ou l'inverse ; les deux côtés font le même montant."""
    bank_ids, book_ids = set(line_ids), set(entry_line_ids)
    if not 0 < len(bank_ids) + len(book_ids) <= MAX_POINTED:
        raise Refused(f"Choisissez de 1 à {MAX_POINTED} lignes.", code="POINTAGE_INCOHERENT")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        statement = opened(ledger, statement_id)
        bank = list(open_bank(statement).filter(pk__in=bank_ids))
        book = list(open_book(ledger, statement).filter(pk__in=book_ids))
        if len(bank) != len(bank_ids) or len(book) != len(book_ids):
            raise Refused(
                "Une de ces lignes est déjà pointée, ou n'est pas validée : relisez la liste.",
                code="LIGNE_POINTEE",
            )
        gap = sum((line.amount for line in bank), ZERO) - sum((line.native for line in book), ZERO)
        if gap:
            raise Refused(
                f"Il y a {money.quantize(abs(gap), statement.currency)} {statement.currency} "
                "d'écart entre le relevé et les livres.",
                code="POINTAGE_DESEQUILIBRE",
            )
        group = _point(ledger, statement, bank, book, origin=Origin.MANUAL)
        audit.record("bank_pointing.create", group, after=_shown(bank, book))
        common.changed()
    return group


def point_exact(ledger_id, statement_id) -> int:
    """Même référence, même montant, et une seule réponse possible (9.2)."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        count = _exact(ledger, opened(ledger, statement_id))
        if count:
            common.changed()
    return count


def _exact(ledger, statement) -> int:
    bank = list(open_bank(statement)[:MAX_SHOWN])
    book = list(open_book(ledger, statement)[:MAX_SHOWN])
    by_bank, by_book = {row.pk: row for row in bank}, {row.pk: row for row in book}
    count = 0
    for row in proposals(bank, book):
        if row["confidence"] != HIGH:
            continue
        sides = [by_bank[pk] for pk in row["line_ids"]], [by_book[pk] for pk in row["entry_ids"]]
        group = _point(ledger, statement, *sides, origin=Origin.AUTOMATIC)
        audit.record("bank_pointing.create", group, after=_shown(*sides))
        count += 1
    return count


def undo(ledger_id, pointing_id, *, reason) -> None:
    """RG-TRE-02 : tracé, avec un motif. L'écriture créée avec lui part aussi, si elle est encore
    en brouillard."""
    if not reason.strip():
        raise Refused("Dépointer exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        group = (
            Pointing.objects.select_for_update(of=("self",))
            .select_related("entry", "journal__account")
            .get(pk=pointing_id, ledger=ledger)
        )
        if group.closed_with_id:
            raise Refused("L'état arrêté a retenu ce pointage.", code="ETAT_ARRETE")
        book = lines_of(ledger, group.journal.account).filter(pointed__pointing=group)
        before = _shown(
            [row.line for row in group.bank_lines.select_related("line")],
            list(book.select_related("entry__journal", "entry__year")),
        )
        audit.record(
            "bank_pointing.undo", group, before=before, after={"reason": reason.strip()[:300]}
        )
        entry = group.entry
        group.delete()
        if entry and entry.status in Entry.DRAFTS:
            entries.discard(entry)
        common.changed()


def before_correction(entry) -> None:
    """RG-TRE-02 : une ligne pointée ne se corrige pas sans dépointage."""
    held = (
        PointedEntryLine.objects.filter(line__entry=entry)
        .select_related("pointing__closed_with")
        .first()
    )
    if held is None:
        return
    if closed := held.pointing.closed_with:
        raise Refused(
            f"Cette écriture est pointée dans l'état arrêté « {closed.name} » : passez une "
            "nouvelle écriture.",
            code="ETAT_ARRETE",
        )
    raise Refused(
        "Cette écriture est pointée avec un relevé : dépointez-la d'abord.", code="LIGNE_POINTEE"
    )


# Propositions.


def _plain(text) -> str:
    return re.sub(r"[\W_]", "", text).upper()


def _keys(rows) -> dict:
    """{écriture: références qui la désignent} : la pièce, l'ordre de règlement, et la référence
    que l'encaissement a reçue de la banque ou de l'opérateur."""
    found = defaultdict(set)
    for row in rows:
        found[row.entry_id].add(row.entry.document_number)
    ids = list(found)
    for pk, number, reference in PaymentOrder.objects.filter(entry__in=ids).values_list(
        "entry_id", "number", "reference"
    ):
        found[pk] |= {number, reference}
    # Une écriture groupée réunit trop d'encaissements pour en désigner un.
    for pk, reference in SourceDocument.objects.filter(entry__in=ids, group=None).values_list(
        "entry_id", "event__payload__reference"
    ):
        found[pk].add(reference or "")
    return {pk: {key for text in texts if len(key := _plain(text)) >= 4} for pk, texts in
            found.items()}  # fmt: skip


def proposals(bank, book) -> list[dict]:
    """[{reason, confidence, line_ids, entry_ids}], les plus sûres d'abord. Forte : même référence
    et même montant, sans autre réponse possible."""
    keys = _keys(book)
    texts = {line.pk: _plain(f"{line.reference} {line.label}") for line in bank}
    left_bank, left_book = {row.pk: row for row in bank}, {row.pk: row for row in book}
    found = []

    def take(reason, confidence, lines, rows):
        found.append(
            {
                "reason": reason,
                "confidence": confidence,
                "line_ids": [line.pk for line in lines],
                "entry_ids": [row.pk for row in rows],
            }
        )
        for line in lines:
            left_bank.pop(line.pk)
        for row in rows:
            left_book.pop(row.pk)

    def same(line, limit=None, named=False):
        return [
            row
            for row in left_book.values()
            if row.native == line.amount
            and (limit is None or abs((row.entry.entry_date - line.date).days) <= limit)
            and (not named or any(key in texts[line.pk] for key in keys[row.entry_id]))
        ]

    named = {line.pk: same(line, named=True) for line in bank}
    asked = Counter(row.pk for rows in named.values() for row in rows)
    for line in bank:
        rows = named[line.pk]
        if len(rows) == 1 and asked[rows[0].pk] == 1:
            take("reference", HIGH, [line], rows)
    _from_before(left_bank, left_book, take)
    for limit in (NEAR, FAR):
        near = {line.pk: same(line, limit) for line in left_bank.values()}
        asked = Counter(row.pk for rows in near.values() for row in rows)
        for line in list(left_bank.values()):
            rows = [row for row in near[line.pk] if row.pk in left_book]
            if not rows:
                continue
            alone = len(near[line.pk]) == 1 and asked[rows[0].pk] == 1
            best = min(rows, key=lambda row: abs((row.entry.entry_date - line.date).days))
            take("montant", MEDIUM if alone and limit == NEAR else LOW, [line], [best])
    _by_day(left_bank, left_book, take)
    _cancelled(left_book, take)
    order = (HIGH, MEDIUM, LOW)
    return sorted(found, key=lambda row: order.index(row["confidence"]))


def _from_before(left_bank, left_book, take) -> None:
    """Le solde de départ du premier relevé : toutes les écritures d'avant."""
    for line in [line for line in left_bank.values() if line.position == 0]:
        rows = [row for row in left_book.values() if row.entry.entry_date < line.date]
        if rows and sum((row.native for row in rows), ZERO) == line.amount:
            take("depart", MEDIUM, [line], rows)


def _by_day(left_bank, left_book, take) -> None:
    """Un versement qui réunit toutes les entrées d'une journée."""
    for line in list(left_bank.values()):
        days = defaultdict(list)
        for row in left_book.values():
            if (row.native > 0) == (line.amount > 0):
                days[row.entry.entry_date].append(row)
        for day, rows in days.items():
            if (
                len(rows) > 1
                and 0 <= (line.date - day).days <= NEAR
                and sum((row.native for row in rows), ZERO) == line.amount
            ):
                take("journee", LOW, [line], rows)
                break


def _cancelled(left_book, take) -> None:
    """Une écriture et celle qui l'annule : la banque ne les verra jamais."""
    by_entry = defaultdict(list)
    for row in left_book.values():
        by_entry[row.entry_id].append(row)
    for row in list(left_book.values()):
        if row.entry.origin != Entry.Origin.NEGATIVE or row.pk not in left_book:
            continue
        other = next(
            (o for o in by_entry.get(row.entry.source_id, ()) if o.native == -row.native), None
        )
        if other and other.pk in left_book:
            take("annulation", MEDIUM, [], [other, row])


# Fermeture d'un mois (5.3).


def unreconciled(ledger, until) -> list[str]:
    """Comptes mouvementés dont aucun état arrêté ne va jusqu'à ce jour."""
    journals = Journal.objects.select_related("account").filter(
        ledger=ledger, status=Journal.Status.ACTIVE, type__in=RECONCILED
    )
    return [
        journal.label
        for journal in journals.order_by("code")
        if booked(ledger, journal.account, until).exists()
        and not TreasuryStatement.objects.filter(
            journal=journal, status=Status.CLOSED, ends_on__gte=until
        ).exists()
    ]


def clearing_lines(ledger, *, sites=None):
    """Lignes ouvertes des comptes de passage, sauf celles qu'un brouillard attend de solder."""
    held = {
        pk
        for settles in Pointing.objects.filter(
            ledger=ledger, entry__status__in=Entry.DRAFTS
        ).values_list("settles", flat=True)
        for row in settles
        for pk in row["line_ids"]
    }
    rows = matchings.open_lines(ledger).filter(_clearing_filter()).exclude(pk__in=held)
    return rows if sites is None else rows.filter(establishment_id__in=sites)

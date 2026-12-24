"""Lettrage : relier les lignes d'un tiers qui se compensent (section 8.2).

Un groupe est fait de parts de lignes et reste toujours équilibré : un règlement partiel lettre une
part de la facture, et le reste dû est ce qu'aucun groupe ne couvre. Les lignes d'une même pièce se
lettrent seules à la validation ; le reste se propose, et le comptable confirme.
"""

import datetime
import logging
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property

from django.db import transaction
from django.db.models import (
    Case,
    Count,
    DecimalField,
    Exists,
    F,
    Max,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, parameters
from apps.socle.services import money

from ..models import Entry, EntryLine, Journal, Ledger, Matching, MatchingLine, Period
from . import accounts, common, documents, entries, periods, posting

Origin = Matching.Origin
ZERO = Decimal(0)
MONEY = DecimalField(max_digits=24, decimal_places=4)
# Lignes choisies à la main : équilibrées ; en partie, le reste demeure dû ; ou soldées avec un
# écart de règlement, sous le seuil du dossier.
EXACT, PARTIAL, WRITE_OFF = "exact", "partiel", "solde"
MODES = (EXACT, PARTIAL, WRITE_OFF)
MAX_LINES, MAX_PROPOSALS, MAX_SUMS, MAX_LOOKED_AT = 200, 50, 4000, 30
HEAD = Coalesce("third_party__merged_into_id", "third_party_id")
logger = logging.getLogger(__name__)


def followed(path="account__") -> Q:
    """Comptes dont les lignes se compensent. Les comptes de passage en font partie, même dans un
    plan importé avant qu'ils se lettrent."""
    found = Q(**{f"{path}is_matchable": True})
    for prefix in accounts.CLEARING:
        found |= Q(**{f"{path}number__startswith": prefix})
    return found


def letters(number) -> str:
    """1 → A, 26 → Z, 27 → AA : le lettrage tel qu'il se lit sur un grand livre."""
    text = ""
    while number:
        number, rest = divmod(number - 1, 26)
        text = chr(65 + rest) + text
    return text


# Lignes ouvertes.


def _covered(field, on):
    parts = MatchingLine.objects.filter(line=OuterRef("pk"), matching__undone_at=None)
    if on is not None:  # À une date passée, un règlement plus tardif n'existait pas encore.
        parts = parts.filter(matching__settled_on__lte=on)
    total = parts.order_by().values("line").annotate(total=Sum(field)).values("total")
    return Coalesce(Subquery(total), Value(ZERO), output_field=MONEY)


def with_left(lines, on=None):
    """Annote ce qui reste ouvert : `left` en monnaie légale, `left_original` dans la devise de la
    ligne ; positifs au débit, négatifs au crédit."""
    original = Case(
        When(debit=0, then=-F("original_amount")), default=F("original_amount"), output_field=MONEY
    )
    return lines.annotate(
        head=HEAD,
        left=F("debit") - F("credit") - _covered("amount", on),
        left_original=original - _covered("original_amount", on),
    )


def open_lines(ledger):
    """Lignes validées des comptes lettrables qu'aucun groupe ne couvre en entier."""
    lines = EntryLine.objects.filter(
        followed(), entry__ledger=ledger, entry__status__in=Entry.BOOKED
    )
    return (
        with_left(lines)
        .exclude(left=0)
        .select_related("entry__journal", "entry__year", "account", "third_party")
        .order_by("entry__entry_date", "entry__provisional_number", "position")
    )


def _hands_off(lines):
    """Une ligne qu'une personne a délettrée ne se relettre pas seule."""
    undone = MatchingLine.objects.filter(
        line=OuterRef("pk"),
        matching__undone_at__isnull=False,
        matching__origin__in=(Origin.AUTOMATIC, Origin.MANUAL),
    )
    return lines.exclude(Exists(undone))


# Groupes.


@dataclass
class Share:
    line: EntryLine
    amount: Decimal
    original: Decimal | None
    whole: bool


class _Rules:
    """Les règles ne se chargent que si un écart est à compter."""

    def __init__(self, ledger):
        self.ledger = ledger

    @cached_property
    def loaded(self) -> posting.Rules:
        return posting.Rules(self.ledger)


def _currency(lines) -> str:
    """Devise commune des lignes, dans laquelle elles se compensent ; vide : monnaie légale."""
    codes = {line.currency for line in lines}
    return codes.pop() if len(codes) == 1 else ""


def _size(line, currency) -> Decimal:
    return abs(line.left_original if currency else line.left)


def _shares(ledger, lines, currency, limit) -> list[Share]:
    """Les lignes les plus anciennes d'abord, jusqu'à `limit` ; sans limite, toutes entières."""
    found, rest = [], limit
    for line in lines:
        size = _size(line, currency)
        if rest is None or size <= rest:
            found.append(Share(line, line.left, line.left_original, True))
        elif rest > 0:
            part = rest / size
            amount = money.quantize(line.left * part, ledger.currency)
            original = line.left_original
            if original is not None:
                original = money.quantize(original * part, line.currency)
            if not amount or original == 0:
                raise Refused("La part à lettrer est trop petite.", code="LETTRAGE_DESEQUILIBRE")
            found.append(Share(line, amount, original, False))
        else:
            break
        rest = None if rest is None else rest - size
    return found


def _absorb(ledger, shares, gap) -> Decimal:
    """La part d'une ligne lettrée à moitié est une proportion : son arrondi reste dû avec elle."""
    unit = Decimal(1).scaleb(-money.currency(ledger.currency).decimals)
    part = next((share for share in shares if not share.whole), None)
    if part is None or abs(gap) > unit * len(shares):
        return gap
    amount = part.amount - gap
    if amount * part.amount <= 0 or abs(amount) > abs(part.line.left):
        return gap
    part.amount = amount
    return ZERO


def tolerance() -> Decimal:
    return Decimal(parameters.get("accounting.settlement_tolerance", None))


def _written_off(ledger, larger, gap, currency) -> Decimal:
    """Valeur du petit écart à solder, en monnaie légale."""
    if currency:
        last = larger[-1]
        rate = abs(last.left / last.left_original)
        gap = money.quantize(gap * rate, ledger.currency)
    if abs(gap) > tolerance():
        raise Refused(
            f"L'écart de {money.quantize(abs(gap), ledger.currency)} {ledger.currency} dépasse le "
            "seuil des paramètres.",
            code="ECART_TROP_GRAND",
        )
    return gap


def _gap_entry(rules, account, party, last, day, gaps) -> Entry:
    """Écart de change ou de règlement (10.3) : au compte de la règle publiée, validé aussitôt."""
    ledger, rows, names = rules.ledger, [], []
    for name, kind, amount in gaps:
        if not amount:
            continue
        # Un débit de trop est une perte : créance encaissée pour moins, dette payée plus cher.
        version = rules.loaded.find(
            f"{kind}_{'loss' if amount > 0 else 'gain'}", day, last.establishment_id
        )
        rule = version.lines.all()[0]
        side, other = ("credit", "debit") if amount > 0 else ("debit", "credit")
        common_values = {"establishment_id": last.establishment_id}
        rows.append(
            {
                **common_values,
                "account_id": account.pk,
                "third_party_id": party and party.pk,
                side: abs(amount),
            }
        )
        rows.append(
            {
                **common_values,
                "account_id": posting.account_of(rule).pk,
                "third_party_id": rule.third_party_id,
                "department_id": rule.department_id,
                other: abs(amount),
            }
        )
        names.append(name)
    code = f" · {party.code}" if party else ""
    return entries.post(
        ledger,
        journal=documents.journal_for(ledger, Journal.Type.GENERAL),
        day=day,
        label=f"{' et '.join(names)} · {account.number}{code}",
        number="",
        rows=rows,
        book=True,
    )


def _match(rules, lines, *, mode, origin) -> Matching:
    """Crée un groupe avec ces lignes ouvertes, d'un même compte et d'un même tiers."""
    ledger = rules.ledger
    currency = _currency(lines)
    debits = [line for line in lines if line.left > 0]
    credits_ = [line for line in lines if line.left < 0]
    totals = [sum((_size(line, currency) for line in side), ZERO) for side in (debits, credits_)]
    gap = totals[0] - totals[1]
    if mode != WRITE_OFF and not (debits and credits_):
        raise Refused(
            "Choisissez au moins une ligne au débit et une au crédit.", code="LETTRAGE_DESEQUILIBRE"
        )
    if mode == EXACT and gap:
        code = currency or ledger.currency
        raise Refused(
            f"Il reste un écart de {money.quantize(abs(gap), code)} {code} entre ces lignes.",
            code="LETTRAGE_DESEQUILIBRE",
        )
    limit = min(totals) if mode == PARTIAL else None
    shares = [
        *_shares(ledger, debits, currency, limit),
        *_shares(ledger, credits_, currency, limit),
    ]
    rest = sum((share.amount for share in shares), ZERO)
    if rest and limit is not None:
        rest = _absorb(ledger, shares, rest)
    written = ZERO
    if mode == WRITE_OFF and gap:
        written = _written_off(ledger, debits if gap > 0 else credits_, gap, currency)
    account, party = lines[0].account, lines[0].third_party
    if party and party.merged_into_id:
        party = party.merged_into
    settled_on = max(share.line.entry.entry_date for share in shares)
    entry = None
    if rest:
        last = max(shares, key=lambda share: share.line.entry.entry_date).line
        gaps = (
            ("Écart de change", "exchange", rest - written),
            ("Écart de règlement", "settlement", written),
        )
        entry = _gap_entry(rules, account, party, last, settled_on, gaps)
        settled_on = max(settled_on, entry.entry_date)
        shares += [
            Share(line, line.debit - line.credit, None, True)
            for line in entry.lines.filter(account=account, third_party=party)
        ]
    top = Matching.objects.filter(account=account).aggregate(top=Max("number"))["top"] or 0
    group = Matching(
        ledger=ledger,
        account=account,
        third_party=party,
        number=top + 1,
        origin=origin,
        settled_on=settled_on,
        gap_entry=entry,
    )
    group.save()
    user_id = current().user_id
    MatchingLine.objects.bulk_create(
        MatchingLine(
            organisation_id=group.organisation_id,
            created_by_id=user_id,
            updated_by_id=user_id,
            matching=group,
            line=share.line,
            amount=share.amount,
            original_amount=share.original,
        )
        for share in shares
    )
    return group


def match(ledger_id, line_ids, *, mode=EXACT) -> Matching:
    """Lettrage confirmé par une personne."""
    wanted = set(line_ids)
    if len(wanted) > MAX_LINES:
        raise Refused(f"{MAX_LINES} lignes au plus par lettrage.", code="LETTRAGE_INCOHERENT")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        lines = list(open_lines(ledger).filter(pk__in=wanted))
        if (
            not lines
            or len(lines) != len(wanted)
            or len({(line.account_id, line.head) for line in lines}) > 1
        ):
            raise Refused(
                "Choisissez des lignes encore ouvertes, d'un seul compte et d'un seul tiers.",
                code="LETTRAGE_INCOHERENT",
            )
        group = _match(_Rules(ledger), lines, mode=mode, origin=Origin.MANUAL)
        audit.record(
            "third_party.match",
            group,
            after={
                "account": group.account.number,
                "letters": letters(group.number),
                "lines": len(lines),
                "mode": mode,
            },
        )
        common.changed()
    return group


# Lettrage automatique.


def _follow(rules, account_id, piece_id) -> int:
    """Lettre les lignes d'une même pièce : la facture, ses règlements et ses avoirs."""
    batches = defaultdict(list)
    lines = open_lines(rules.ledger).filter(account_id=account_id, piece_id=piece_id)
    for line in _hands_off(lines):
        batches[line.head, line.currency].append(line)
    count = 0
    for lines in batches.values():
        if len({line.left > 0 for line in lines}) == 2:
            _match(rules, lines, mode=PARTIAL, origin=Origin.AUTOMATIC)
            count += 1
    return count


def _mirror(rules, entry) -> int:
    """Une écriture et celle qui l'annule se compensent ligne à ligne."""
    count = 0
    lines = open_lines(rules.ledger)
    source = {line.position: line for line in lines.filter(entry_id=entry.source_id)}
    for line in lines.filter(entry=entry):
        other = source.get(line.position)
        if other and other.account_id == line.account_id and other.left == -line.left:
            _match(rules, [other, line], mode=EXACT, origin=Origin.CORRECTION)
            count += 1
    return count


def _tried(call, *args) -> tuple[int, str]:
    """Un écart sans règle, par exemple, laisse les lignes ouvertes : elles restent proposées."""
    try:
        with transaction.atomic():
            return call(*args), ""
    except Refused as error:
        return 0, str(error.detail)


MIRRORS = (Entry.Origin.NEGATIVE, Entry.Origin.REVERSAL)


def after_booking(ledger, entry) -> None:
    """À la validation d'une écriture. Un lettrage impossible n'empêche jamais de valider."""
    rules = _Rules(ledger)
    if entry.origin in MIRRORS:
        _tried(_mirror, rules, entry)
    pieces = (
        entry.lines.filter(piece_id__isnull=False, account__is_matchable=True)
        .order_by("account_id", "piece_id")
        .values_list("account_id", "piece_id")
        .distinct()
    )
    for account_id, piece_id in list(pieces):
        _, message = _tried(_follow, rules, account_id, piece_id)
        if message:
            logger.info("Lettrage laissé au comptable : %s", message)
    from . import bank_entries

    bank_entries.settle(rules, entry)


def run(ledger_id) -> dict:
    """Lettre tout ce qui suit une même pièce ; dit ce qui a empêché le reste."""
    count, blocked = 0, defaultdict(int)
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        rules = _Rules(ledger)
        corrections = Entry.objects.filter(
            pk__in=open_lines(ledger)
            .filter(entry__origin__in=MIRRORS)
            .order_by()
            .values("entry_id")
        )
        jobs = [(_mirror, (rules, entry)) for entry in corrections]
        pieces = (
            _hands_off(open_lines(ledger).filter(piece_id__isnull=False))
            .order_by()
            .values("account_id", "piece_id")
            .annotate(debits=Count("pk", Q(left__gt=0)), credits=Count("pk", Q(left__lt=0)))
            .filter(debits__gt=0, credits__gt=0)
        )
        jobs += [(_follow, (rules, row["account_id"], row["piece_id"])) for row in pieces]
        for call, args in jobs:
            made, message = _tried(call, *args)
            count += made
            if message:
                blocked[message] += 1
        if count:
            common.changed()
    return {
        "matched": count,
        "blocked": [{"message": text, "count": number} for text, number in blocked.items()],
    }


def run_all() -> int:
    """Chaque nuit : ce qui attendait une règle, ou date d'avant le lettrage."""
    active = Ledger.objects.filter(status=Ledger.Status.ACTIVE).values_list("pk", flat=True)
    return sum(run(pk)["matched"] for pk in list(active))


# Délettrage.


def _sealed(group) -> bool:
    return Period.objects.filter(
        year__ledger_id=group.ledger_id,
        kind=Period.Kind.MONTH,
        starts_on__lte=group.settled_on,
        ends_on__gte=group.settled_on,
        status=Period.Status.SEALED,
    ).exists()


def _undo(group, reason, day) -> None:
    group.undone_at, group.undone_by_id = timezone.now(), current().user_id
    group.undone_reason = reason[:300]
    group.save()
    audit.record(
        "third_party.unmatch",
        group,
        after={
            "account": group.account.number,
            "letters": letters(group.number),
            "reason": group.undone_reason,
        },
    )
    if entry := group.gap_entry:  # L'écart n'a plus lieu d'être : son écriture en négatif.
        entries.correct(
            group.ledger_id,
            entry.pk,
            expected_version=entry.version,
            reason=f"Délettrage : {reason}"[:300],
            entry_date=max(day, entry.entry_date),
        )


def undo(ledger_id, matching_id, *, reason) -> Matching:
    """Possible tant que le mois du lettrage n'est pas clôturé (8.2)."""
    if not reason.strip():
        raise Refused("Délettrer exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        common.lock(ledger_id, active=True)
        group = (
            Matching.objects.select_for_update(of=("self",))
            .select_related("account", "gap_entry")
            .get(pk=matching_id, ledger_id=ledger_id)
        )
        if group.undone_at:
            raise Refused("Ce lettrage est déjà défait.", code="LETTRAGE_DEFAIT")
        if group.origin == Origin.CORRECTION:
            raise Refused(
                "Ces lignes s'annulent l'une l'autre : elles restent lettrées.",
                code="LETTRAGE_CORRECTION",
            )
        if _sealed(group):
            raise Refused(
                f"Le mois du {group.settled_on:%d/%m/%Y} est clôturé : ce lettrage ne se défait "
                "plus.",
                code="PERIODE_SCELLEE",
            )
        _undo(group, reason.strip(), periods.today())
        common.changed()
    return group


def before_correction(entry, reason, day) -> None:
    """Une écriture corrigée ne règle plus rien : ses lettrages se défont, sauf un mois clôturé."""
    active = Matching.objects.filter(undone_at=None).select_related("account", "gap_entry")
    if group := active.filter(gap_entry=entry).first():
        raise Refused(
            f"Cette écriture vient du lettrage {letters(group.number)} du compte "
            f"{group.account.number} : défaites-le, elle s'annulera avec lui.",
            code="LETTRAGE_ACTIF",
        )
    for group in active.filter(parts__line__entry=entry).distinct():
        if group.origin != Origin.CORRECTION and not _sealed(group):
            _undo(group, f"Écriture corrigée : {reason}", day)


# Propositions (8.2) : la référence, puis le montant exact, puis une somme de lignes.


def _sum_of(target, lines, currency) -> list | None:
    """Au moins deux lignes dont la somme fait exactement `target`."""
    sums = {ZERO: ()}
    for line in lines[:MAX_LOOKED_AT]:
        size = _size(line, currency)
        for total, used in list(sums.items()):
            reached = total + size
            if reached == target and used:
                return [*used, line]
            if reached < target and reached not in sums and len(sums) < MAX_SUMS:
                sums[reached] = (*used, line)
    return None


def _reference(line) -> str:
    return line.entry.document_number.strip().casefold()


def _propose(reason, lines, currency) -> dict:
    gap = sum((line.left_original if currency else line.left for line in lines), ZERO)
    return {
        "reason": reason,
        "line_ids": [line.pk for line in lines],
        "currency": currency,
        "gap": gap,
    }


def proposals(lines) -> list[dict]:
    """Groupes proposés parmi les lignes ouvertes d'un compte et d'un tiers."""
    found = []
    by_currency = defaultdict(list)
    for line in lines:
        by_currency[line.currency].append(line)
    for currency, rows in by_currency.items():
        left = {line.pk: line for line in rows}

        def take(reason, group, currency=currency, left=left):
            found.append(_propose(reason, group, currency))
            for line in group:
                left.pop(line.pk, None)

        for key in (lambda line: line.piece_id, _reference):
            same = defaultdict(list)
            for line in left.values():
                if key(line):
                    same[key(line)].append(line)
            for group in same.values():
                if len({line.left > 0 for line in group}) == 2:
                    take("reference", group)
        for line in [line for line in left.values() if line.left < 0]:
            other = next(
                (
                    row
                    for row in left.values()
                    if row.left > 0 and _size(row, currency) == _size(line, currency)
                ),
                None,
            )
            if other:
                take("montant", [other, line])
        for line in sorted(left.values(), key=lambda row: -_size(row, currency)):
            if line.pk not in left:
                continue
            others = [row for row in left.values() if (row.left > 0) != (line.left > 0)]
            if group := _sum_of(_size(line, currency), others, currency):
                take("somme", [line, *group])
    return found[:MAX_PROPOSALS]


def waiting(ledger, sites) -> list[dict]:
    """Comptes et tiers qui ont des lignes ouvertes des deux côtés : il y a de quoi lettrer."""
    rows = (
        open_lines(ledger)
        .filter(establishment_id__in=sites)
        .order_by()
        .values("account_id", "head", "account__number", "account__label")
        .annotate(
            party_code=Max(Coalesce("third_party__merged_into__code", "third_party__code")),
            party_name=Max(Coalesce("third_party__merged_into__name", "third_party__name")),
            debits=Count("pk", Q(left__gt=0)),
            credits=Count("pk", Q(left__lt=0)),
            owed=Coalesce(Sum("left", filter=Q(left__gt=0)), Value(ZERO), output_field=MONEY),
            settled=Coalesce(-Sum("left", filter=Q(left__lt=0)), Value(ZERO), output_field=MONEY),
        )
        .filter(debits__gt=0, credits__gt=0)
        .order_by("account__number", "party_code")
    )
    return [
        {
            **{key: row[key] for key in ("account_id", "debits", "credits")},
            "number": row["account__number"],
            "label": row["account__label"],
            "third_party_id": row["head"],
            "code": row["party_code"] or "",
            "name": row["party_name"] or "",
            "debit": row["owed"],
            "credit": row["settled"],
        }
        for row in rows
    ]


def of_party(lines, third_party_id):
    """Les lignes d'un tiers, celles des fiches fusionnées en lui comprises."""
    if third_party_id is None:
        return lines.filter(third_party=None)
    return lines.filter(
        Q(third_party_id=third_party_id) | Q(third_party__merged_into_id=third_party_id)
    )


# Balance âgée (8.5).

CUSTOMERS, SUPPLIERS = "clients", "fournisseurs"
SIDES = {CUSTOMERS: (("41",), 1), SUPPLIERS: (("40", "48"), -1)}
BUCKETS = ("not_due", "days_30", "days_60", "days_90", "older")


def aging(ledger, side, *, on, sites) -> dict:
    """Ce qui reste dû à une date, par tiers et par retard ; `unallocated` : règlements, avances et
    avoirs pas encore rapprochés d'une facture."""
    prefixes, sign = SIDES[side]
    accounts = Q()
    for prefix in prefixes:
        accounts |= Q(account__number__startswith=prefix)
    lines = EntryLine.objects.filter(
        accounts,
        entry__ledger=ledger,
        third_party__isnull=False,
        establishment_id__in=sites,
        entry__entry_date__lte=on,
    )
    due = Coalesce("due_on", "entry__document_date")
    day = datetime.timedelta(days=1)
    limits = {
        "not_due": Q(due__gte=on),
        "days_30": Q(due__lt=on, due__gte=on - 30 * day),
        "days_60": Q(due__lt=on - 30 * day, due__gte=on - 60 * day),
        "days_90": Q(due__lt=on - 60 * day, due__gte=on - 90 * day),
        "older": Q(due__lt=on - 90 * day),
    }
    owed = Q(left__gt=0) if sign > 0 else Q(left__lt=0)

    def total(condition):
        return Coalesce(Sum(F("left") * sign, filter=condition), Value(ZERO), output_field=MONEY)

    found = (
        with_left(lines.filter(entry__status__in=Entry.BOOKED), on)
        .exclude(left=0)
        .annotate(due=due)
        .values("account_id", "head", number=F("account__number"))
        .annotate(
            code=Max(Coalesce("third_party__merged_into__code", "third_party__code")),
            name=Max(Coalesce("third_party__merged_into__name", "third_party__name")),
            unallocated=total(~owed),
            total=total(Q()),
            **{name: total(owed & limit) for name, limit in limits.items()},
        )
        .order_by("name", "number")
    )
    rows = [
        {
            "third_party_id": row["head"],
            **{
                key: row[key]
                for key in ("account_id", "number", "code", "name", "unallocated", "total")
            },
            **{key: row[key] for key in BUCKETS},
        }
        for row in found
    ]
    columns = (*BUCKETS, "unallocated", "total")
    return {
        "on": on,
        "rows": rows,
        "totals": {key: sum((row[key] for row in rows), ZERO) for key in columns},
        "drafts": lines.filter(entry__status__in=Entry.DRAFTS).count(),
    }

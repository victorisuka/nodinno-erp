"""Règlement des fournisseurs : préparer, approuver, exécuter, confirmer (section 8.4).

L'écriture naît à la confirmation, avec la référence de la banque ; Accounting publie alors le
règlement, et les Achats notent la facture payée. Un ordre retient ses factures jusqu'à sa fin.
"""

import datetime
import hashlib
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import (
    approvals,
    audit,
    csv_files,
    domain_events,
    modules,
    sequences,
)
from apps.purchasing.services import settlement
from apps.socle.services import money

from ..models import (
    EntryLine,
    ExpenseInvoice,
    Journal,
    PaymentLine,
    PaymentOrder,
    RuleLine,
    SourceDocument,
    ThirdParty,
)
from . import common, entries, expenses, integration, periods, posting, third_parties

KIND, SEQUENCE = "payment_order", "payment_order"
Status, Method = PaymentOrder.Status, PaymentOrder.Method
Line, Side = PaymentLine.Kind, RuleLine.Side
ZERO, MAX_LINES = Decimal(0), 200
JOURNALS = {
    Method.TRANSFER: Journal.Type.BANK,
    Method.CHEQUE: Journal.Type.BANK,
    Method.CASH: Journal.Type.CASH,
    Method.MOBILE: Journal.Type.MOBILE,
}
# Pourquoi une facture à payer ne peut pas entrer dans un ordre.
UNBOOKED, BUSY = "non_comptabilisee", "dans_un_ordre"


@dataclass
class Payable:
    """Ce qu'un ordre peut régler ou déduire."""

    kind: str
    object_id: object
    third_party: ThirdParty | None
    code: str
    name: str
    number: str
    currency: str
    amount: Decimal
    due_on: datetime.date | None = None
    problem: str = ""
    order: str = ""  # Numéro de l'ordre qui la retient.
    bank: str = ""  # Coordonnées bancaires, pour un virement.


# À payer.


def _purchases_open(establishment_id) -> bool:
    state = modules.situation().state(establishment_id, "purchasing")
    return state != modules.State.INACTIVE


def _signed(kind, amount) -> Decimal:
    return -amount if kind in PaymentLine.TAKEN else amount


def _booked(ledger, ids) -> dict:
    """{facture: son auxiliaire}, d'après l'écriture qui l'a comptée."""
    lines = (
        EntryLine.objects.filter(
            entry__ledger=ledger,
            piece_id__in=ids,
            third_party__isnull=False,
            account__number__startswith="40",
        )
        .select_related("third_party__account", "third_party__merged_into__account")
        .order_by("entry__created_at")
    )
    found = {}
    for line in lines:
        found.setdefault(line.piece_id, line.third_party.merged_into or line.third_party)
    return found


def _from_purchases(ledger, rows) -> list[Payable]:
    ids = [row.invoice.pk for row in rows]
    booked = _booked(ledger, ids)
    found = []
    for row in rows:
        invoice, party = row.invoice, booked.get(row.invoice.pk)
        for kind, amount in ((Line.INVOICE, row.due), (Line.CREDIT, row.refund)):
            if amount:
                found.append(
                    Payable(
                        kind=kind,
                        object_id=invoice.pk,
                        third_party=party,
                        code=invoice.supplier.code,
                        name=invoice.supplier.name,
                        number=invoice.supplier_number,
                        currency=invoice.currency,
                        amount=amount,
                        due_on=invoice.due_on,
                        problem="" if party else UNBOOKED,
                    )
                )
    return found


def _from_expenses(invoices) -> list[Payable]:
    return [
        _of_party(
            Line.EXPENSE,
            row.pk,
            row.third_party,
            row.supplier_number,
            row.currency,
            row.total - row.paid_amount,
            row.due_on,
        )
        for row in invoices
    ]


def _of_party(kind, object_id, party, number, currency, amount, due_on=None) -> Payable:
    party = party.merged_into or party
    return Payable(kind, object_id, party, party.code, party.name, number, currency, amount, due_on)


def _from_advances(ledger, establishment_id, ids=None, but=None) -> list[Payable]:
    """Avances versées et pas encore toutes reprises."""
    rows = PaymentLine.objects.filter(
        order__ledger=ledger,
        order__establishment_id=establishment_id,
        order__status=Status.CONFIRMED,
        kind=Line.ADVANCE,
        rejected=False,
    ).select_related("order", "third_party__merged_into", "third_party__account")
    if ids is not None:
        rows = rows.filter(pk__in=ids)
    used = (
        PaymentLine.objects.filter(
            kind=Line.DEDUCTION, rejected=False, object_id__in=[row.pk for row in rows]
        )
        .exclude(order__status=Status.CANCELLED)
        .exclude(order=but)
        .values("object_id")
        .annotate(total=Sum("amount"))
    )
    taken = {row["object_id"]: row["total"] for row in used}
    found = [
        _of_party(
            Line.DEDUCTION,
            row.pk,
            row.third_party,
            row.number or row.order.number,
            row.order.currency,
            row.amount - taken.get(row.pk, ZERO),
        )
        for row in rows
    ]
    return [row for row in found if row.amount > 0]


def _supplier_of(party) -> object | None:
    return party.source_id if party and party.source_module == third_parties.PURCHASING else None


def _with_banks(rows) -> None:
    suppliers = {_supplier_of(row.third_party) for row in rows} - {None}
    states = settlement.bank_states(suppliers)
    for row in rows:
        row.bank = states.get(_supplier_of(row.third_party), settlement.MISSING)


def payables(ledger, establishment_id) -> list[Payable]:
    """Factures bonnes à payer et avoirs ou avances à déduire, du plus ancien au plus récent."""
    found = []
    if _purchases_open(establishment_id):
        found += _from_purchases(ledger, settlement.payables(establishment_id))
    found += _from_expenses(
        ExpenseInvoice.objects.filter(
            ledger=ledger,
            establishment_id=establishment_id,
            status=ExpenseInvoice.Status.PAYABLE,
        ).select_related("third_party__merged_into")
    )
    found += _from_advances(ledger, establishment_id)
    held = dict(
        PaymentLine.objects.filter(
            active=True, object_id__in=[row.object_id for row in found]
        ).values_list("object_id", "order__number")
    )
    for row in found:
        if row.object_id in held:
            row.problem, row.order = BUSY, held[row.object_id]
    _with_banks(found)
    return sorted(found, key=lambda row: (row.due_on or datetime.date.min, row.name, row.number))


def _wanted(ledger, order, rows) -> dict:
    """{(nature, pièce): `Payable`} de ces lignes, relues sous verrou."""
    asked = defaultdict(list)
    for row in rows:
        if row["kind"] != Line.ADVANCE:
            asked[row["kind"]].append(row["object_id"])
    bills = settlement.known([*asked[Line.INVOICE], *asked[Line.CREDIT]])
    mine = [row for row in bills.values() if row.invoice.establishment_id == order.establishment_id]
    found = _from_purchases(ledger, mine)
    invoices = ExpenseInvoice.objects.select_for_update(of=("self",)).filter(
        pk__in=asked[Line.EXPENSE],
        ledger=ledger,
        establishment_id=order.establishment_id,
        status=ExpenseInvoice.Status.PAYABLE,
    )
    found += _from_expenses(invoices.select_related("third_party__merged_into"))
    found += _from_advances(
        ledger, order.establishment_id, asked[Line.DEDUCTION], order if order.pk else None
    )
    return {(row.kind, row.object_id): row for row in found}


# Préparer.


def _check(order, found, kind, object_id, amount) -> Payable:
    row = found.get((kind, object_id))
    if row is None or row.problem:
        raise Refused(
            f"La facture {row.number} n'est pas encore comptée : voyez « Pièces et anomalies »."
            if row and row.problem == UNBOOKED
            else "Une de ces pièces n'est plus à payer : relisez la liste.",
            code="FACTURE_NON_PAYABLE",
        )
    if row.currency != order.currency:
        raise Refused(
            f"{row.number} est en {row.currency}, et cet ordre en {order.currency}.",
            code="DEVISE_DIFFERENTE",
        )
    if amount > row.amount:  # RG-TIE-04
        raise Refused(
            f"Il reste {money.quantize(row.amount, row.currency)} {row.currency} sur "
            f"{row.number}, au plus.",
            code="MONTANT_TROP_GRAND",
        )
    return row


def _lines(ledger, order, rows) -> list[PaymentLine]:
    if not rows or len(rows) > MAX_LINES:
        raise Refused(f"Un ordre a de 1 à {MAX_LINES} lignes.", code="ORDRE_VIDE")
    found, lines = _wanted(ledger, order, rows), []
    for rank, row in enumerate(rows, start=1):
        amount, withheld = row["amount"], row.get("withheld") or ZERO
        if any(money.quantize(value, order.currency) != value for value in (amount, withheld)):
            raise Refused(
                f"Ligne {rank} : trop de décimales pour {order.currency}.", code="MONTANT_INVALIDE"
            )
        if (
            amount <= 0
            or not 0 <= withheld < amount
            or (withheld and row["kind"] in PaymentLine.TAKEN)
        ):
            raise Refused(f"Ligne {rank} : ce montant n'est pas possible.", code="MONTANT_INVALIDE")
        if row["kind"] == Line.ADVANCE:
            party = expenses.creditor(
                ledger,
                order.establishment_id,
                third_party_id=row.get("third_party_id"),
                supplier_id=row.get("supplier_id"),
            )
            number, object_id = (row.get("number") or "").strip()[:60], None
        else:
            object_id = row["object_id"]
            source = _check(order, found, row["kind"], object_id, amount)
            party, number = source.third_party, source.number
        lines.append(
            PaymentLine(
                position=rank,
                kind=row["kind"],
                third_party=party,
                object_id=object_id,
                number=number,
                amount=amount,
                withheld=withheld,
            )
        )
    _totals(order, lines)
    return lines


def _totals(order, lines) -> Decimal:
    """Chaque fournisseur reçoit quelque chose : une déduction ne dépasse pas ce qu'on lui doit."""
    nets = defaultdict(Decimal)
    for line in lines:
        nets[line.third_party_id] += _signed(line.kind, line.amount) - line.withheld
    for line in lines:
        if nets[line.third_party_id] <= 0:
            raise Refused(
                f"Les déductions de {line.third_party.name} dépassent ce qui lui est dû.",
                code="MONTANT_INVALIDE",
            )
    return sum(nets.values(), ZERO)


def total(order) -> Decimal:
    """Ce qui sort de la banque ou de la caisse."""
    return sum(
        (
            _signed(line.kind, line.amount) - line.withheld
            for line in order.lines.all()
            if not line.rejected
        ),
        ZERO,
    )


def _apply(ledger, order, data, rows) -> None:
    order.journal = Journal.objects.select_related("account").get(
        pk=data["journal_id"], ledger=ledger
    )
    order.method, order.planned_on = data["method"], data["planned_on"]
    order.currency = money.currency(data["currency"]).code
    order.note = (data.get("note") or "").strip()
    if (
        order.journal.type != JOURNALS[order.method]
        or order.journal.status != Journal.Status.ACTIVE
    ):
        raise Refused("Ce journal ne sert pas à ce moyen de paiement.", code="JOURNAL_INVALIDE")
    held = order.journal.account.currency
    if held and held != order.currency:
        raise Refused(f"Ce compte est tenu en {held}.", code="DEVISE_DIFFERENTE")
    user_id = str(current().user_id)
    if user_id not in order.authors:
        order.authors = [*order.authors, user_id]
    lines = _lines(ledger, order, rows)
    order.save()
    order.lines.all().delete()
    try:
        with transaction.atomic():
            for line in lines:
                line.order = order
                line.save()
    except IntegrityError as error:
        if "accounting_payment_once" not in str(error):
            raise
        raise Refused(
            "Une de ces pièces est déjà dans un autre ordre de règlement.",
            code="FACTURE_NON_PAYABLE",
        ) from None


def _trace(order) -> dict:
    return {
        "number": order.number,
        "total": str(money.quantize(total(order), order.currency)),
        "currency": order.currency,
        "status": order.status,
    }


def create(ledger_id, establishment_id, *, lines, **data) -> PaymentOrder:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        order = PaymentOrder(ledger=ledger, establishment_id=establishment_id)
        order.number = sequences.take(establishment_id, SEQUENCE)[0]
        _apply(ledger, order, data, lines)
        audit.record("payment_order.create", order, after=_trace(order))
        common.changed()
    return order


def _locked(ledger, order_id, expected_version=None) -> PaymentOrder:
    order = (
        PaymentOrder.objects.select_for_update(of=("self",))
        .select_related("journal__account", "establishment")
        .get(pk=order_id, ledger=ledger)
    )
    if expected_version is not None:
        common.check_version(order, expected_version)
    order.version += 1
    return order


def _expect(order, *statuses) -> None:
    if order.status not in statuses:
        raise Refused(
            "Cet ordre a changé d'étape : relisez-le.",
            code="ORDRE_FIGE",
        )


def update(ledger_id, order_id, *, expected_version, lines, **data) -> PaymentOrder:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        order = _locked(ledger, order_id, expected_version)
        _expect(order, Status.DRAFT)
        before = _trace(order)
        _apply(ledger, order, data, lines)
        audit.record("payment_order.edit", order, before=before, after=_trace(order))
        common.changed()
    return order


# Approuver.


def _lines_of(order) -> list[PaymentLine]:
    return list(
        order.lines.filter(rejected=False)
        .select_related("third_party__account")
        .order_by("position")
    )


def _recheck(ledger, order) -> None:
    """Un avoir, un autre règlement ou de nouvelles coordonnées ont pu arriver entre-temps."""
    lines = _lines_of(order)
    rows = [{"kind": line.kind, "object_id": line.object_id} for line in lines]
    found = _wanted(ledger, order, rows)
    for line in lines:
        if line.kind != Line.ADVANCE:
            _check(order, found, line.kind, line.object_id, line.amount)


def _banks(order) -> dict:
    """{fournisseur: état} ; un virement exige des coordonnées validées (RG-TIE-05)."""
    if order.method != Method.TRANSFER:
        return {}
    lines = _lines_of(order)
    states = settlement.bank_states({_supplier_of(line.third_party) for line in lines} - {None})
    for line in lines:
        state = states.get(_supplier_of(line.third_party), settlement.MISSING)
        if state not in (settlement.READY, settlement.CHANGED):
            raise Refused(
                f"{line.third_party.name} n'a pas de coordonnées bancaires validées dans sa "
                "fiche des Achats.",
                code="COORDONNEES_NON_VALIDEES",
            )
    return states


def submit(ledger_id, order_id, *, expected_version) -> PaymentOrder:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        order = _locked(ledger, order_id, expected_version)
        _expect(order, Status.DRAFT)
        _recheck(ledger, order)
        states = _banks(order)
        place = Establishment.objects.get(pk=order.establishment_id)
        amount = money.convert(total(order), order.currency, place.main_currency)["amount"]
        order.status, order.reason = Status.TO_APPROVE, ""
        order.save()
        parties = {line.third_party for line in _lines_of(order)}
        names = sorted(party.name for party in parties)
        title = names[0] if len(names) == 1 else f"{len(names)} fournisseurs"
        if settlement.CHANGED in states.values():
            title += " (coordonnées bancaires changées depuis moins de 30 jours)"
        suppliers = {_supplier_of(party) for party in parties} - {None}
        approvals.submit(
            KIND,
            establishment_id=order.establishment_id,
            object_id=order.pk,
            reference=order.number,
            title=title[:200],
            amount=amount,
            currency=place.main_currency,
            # Qui a créé la fiche d'un fournisseur n'approuve pas son paiement (18.1).
            authors=[*order.authors, *settlement.creators(suppliers)],
            version=order.version,
        )
        audit.record("payment_order.submit", order, after=_trace(order))
        common.changed()
    return order


def decided(approval) -> None:
    """Réponse du circuit, dans la transaction du dernier accord ou du refus."""
    ledger = common.lock(PaymentOrder.objects.get(pk=approval.object_id).ledger_id)
    order = _locked(ledger, approval.object_id)
    if order.status != Status.TO_APPROVE:
        return
    # Refusé ou renvoyé : il se corrige et recommence le circuit, ou s'annule.
    approved = approval.status == approvals.Status.APPROVED
    order.status = Status.APPROVED if approved else Status.DRAFT
    order.save()
    if approved:
        audit.record("payment_order.approved", order, after=_trace(order))
    common.changed()


def _release(order) -> None:
    order.lines.filter(active=True).update(active=False)


def cancel(ledger_id, order_id, *, expected_version, reason) -> PaymentOrder:
    """Avant la confirmation : rien n'est compté, et les factures redeviennent libres."""
    if not reason.strip():
        raise Refused("Donnez un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        order = _locked(ledger, order_id, expected_version)
        _expect(order, *PaymentOrder.ACTIVE)
        approvals.cancel(KIND, order.pk)
        order.status, order.reason = Status.CANCELLED, reason.strip()
        order.save()
        _release(order)
        audit.record("payment_order.cancel", order, after={**_trace(order), "reason": reason})
        common.changed()
    return order


# Exécuter.


def execute(ledger_id, order_id, *, expected_version) -> PaymentOrder:
    """L'ordre part à la banque, le chèque ou les espèces sont remis."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        order = _locked(ledger, order_id, expected_version)
        _expect(order, Status.APPROVED)
        _recheck(ledger, order)
        _banks(order)
        order.status = Status.EXECUTED
        order.executed_at, order.executed_by_id = timezone.now(), current().user_id
        order.save()
        audit.record("payment_order.execute", order, after=_trace(order))
        common.changed()
    return order


HEAD = ["Bénéficiaire", "Banque", "Compte", "SWIFT", "Montant", "Devise", "Date", "Référence"]


def take_file(ledger_id, order_id) -> tuple[bytes, str]:
    """Le fichier de virements, une seule fois. Il n'est pas gardé : les comptes n'y sont en clair
    que pour la banque. Son empreinte permet de vérifier plus tard celui qu'on a envoyé."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        order = _locked(ledger, order_id)
        _expect(order, Status.EXECUTED)
        if order.method != Method.TRANSFER:
            raise Refused("Cet ordre n'est pas un virement.", code="ORDRE_FIGE")
        if order.file_hash:
            raise Refused(
                "Le fichier a déjà été téléchargé. S'il est perdu, annulez l'ordre et refaites-le.",
                code="FICHIER_DEJA_TELECHARGE",
            )
        _banks(order)
        nets = defaultdict(Decimal)
        for line in _lines_of(order):
            nets[line.third_party] += _signed(line.kind, line.amount) - line.withheld
        rows = []
        for party, amount in nets.items():
            details = settlement.bank_details(_supplier_of(party))
            rows.append(
                [
                    details["holder"],
                    details["bank"],
                    details["account"],
                    details["swift"],
                    str(money.quantize(amount, order.currency)),
                    order.currency,
                    order.planned_on.isoformat(),
                    order.number,
                ]
            )
        content = csv_files.build(HEAD, rows)
        order.file_hash = hashlib.sha256(content).hexdigest()
        order.file_taken_at = timezone.now()
        order.save()
        audit.record("payment_order.take_file", order, after={"hash": order.file_hash})
        common.changed()
    return content, f"virements-{order.number}.csv"


# Confirmer.


def _advance_party(ledger, account, party) -> ThirdParty | None:
    """Un compte d'avances détaillé par tiers : le même fournisseur y a son auxiliaire."""
    if not account.is_control:
        return None
    card = integration.Party(
        party.source_module or "accounting",
        str(party.source_id or party.pk),
        party.code,
        party.name,
    )
    return third_parties.ensure(ledger, account, card)


def _book(ledger, order, day):
    rules, lines = posting.Rules(ledger), _lines_of(order)
    at = datetime.datetime.combine(day, datetime.time(23, 59, 59), datetime.UTC)
    rate = integration.Value(ZERO, order.currency, at=at).rate(ledger.currency)
    site, rows = order.establishment_id, []

    def add(side, account, amount, *, third_party=None, piece=None):
        if amount:
            rows.append(
                posting.Row(
                    side=side,
                    account=account,
                    department=None,
                    third_party=third_party,
                    party=None,
                    currency=order.currency,
                    rate=rate,
                    piece=piece if account.is_matchable else None,
                    original=amount,
                )
            )

    def account(kind):
        rule = rules.find(kind, day, site).lines.all()[0]
        return posting.account_of(rule), rule.third_party

    for line in lines:
        party = line.third_party.merged_into or line.third_party
        side = Side.CREDIT if line.kind in PaymentLine.TAKEN else Side.DEBIT
        if line.kind in (Line.ADVANCE, Line.DEDUCTION):
            target, _ = account("supplier_advance")
            piece = line.pk if line.kind == Line.ADVANCE else line.object_id
            own = _advance_party(ledger, target, party)
            add(side, target, line.amount, third_party=own, piece=piece)
        else:
            add(side, party.account, line.amount, third_party=party, piece=line.object_id)
    if withheld := sum((line.withheld for line in lines), ZERO):
        target, fixed = account("withholding")
        add(Side.CREDIT, target, withheld, third_party=fixed)
    add(Side.CREDIT, order.journal.account, total(order))
    names = sorted({line.third_party.name for line in lines})
    label = f"Règlement {order.number} · {names[0] if len(names) == 1 else len(names)}"
    return entries.post(
        ledger,
        journal=order.journal,
        day=day,
        label=(label if len(names) == 1 else f"{label} fournisseurs")[:200],
        number=order.number,
        rows=posting.manual(rules, rows, establishment_id=site, day=day),
    )


def confirm(
    ledger_id, order_id, *, expected_version, paid_on, reference, rejected=()
) -> PaymentOrder:
    """La banque a payé : l'écriture naît. `rejected` : lignes qu'elle a refusées."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        order = _locked(ledger, order_id, expected_version)
        _expect(order, Status.EXECUTED)
        if not reference.strip():
            raise Refused("Écrivez la référence du paiement.", code="REFERENCE_OBLIGATOIRE")
        if paid_on > periods.today():
            raise Refused("Un paiement ne se confirme pas d'avance.", code="DATE_INVALIDE")
        if rejected:
            asked = order.lines.filter(pk__in=rejected)
            if asked.count() != len(set(rejected)):
                raise PaymentLine.DoesNotExist
            asked.update(rejected=True)
        kept = _lines_of(order)
        if not kept:
            raise Refused("Toutes les lignes sont refusées : annulez l'ordre.", code="ORDRE_VIDE")
        _totals(order, kept)
        order.entry = _book(ledger, order, paid_on)
        order.status, order.reference, order.paid_on = (
            Status.CONFIRMED,
            reference.strip(),
            paid_on,
        )
        order.confirmed_by_id = current().user_id
        order.save()
        _release(order)
        _settle(order, kept, "accounting.supplier_invoice_paid", 1)
        audit.record(
            "payment_order.confirm",
            order,
            after={**_trace(order), "reference": order.reference, "rejected": len(set(rejected))},
        )
        common.changed()
    return order


def _settle(order, lines, kind, sign) -> None:
    """Le reste dû de chaque facture, ici et dans les Achats."""
    for line in lines:
        amount = sign * _signed(line.kind, line.amount)
        if line.kind == Line.EXPENSE:
            expenses.paid(line.object_id, amount)
        purchase = line.kind in (Line.INVOICE, Line.CREDIT)
        event = domain_events.publish(
            kind,
            {
                "payment_order_id": str(order.pk),
                "payment_line_id": str(line.pk),
                "number": order.number,
                "establishment_id": str(order.establishment_id),
                "kind": line.kind,
                # Facture des Achats ; vide pour des frais ou une avance.
                "invoice_id": str(line.object_id) if purchase else None,
                "third_party_id": str(line.third_party_id),
                "amount": str(money.quantize(amount, order.currency)),
                "currency": order.currency,
                "paid_on": order.paid_on.isoformat(),
                "method": order.method,
                "reference": order.reference,
                "confirmed_by": str(current().user_id),
            },
            producer="accounting",
        )
        # Tout de suite, dans la même transaction : un second ordre ne reprend pas ce reste dû.
        # Les Achats ignorent l'événement quand il leur arrive.
        settlement.on_paid(event)


def reverse(ledger_id, order_id, *, expected_version, reason) -> PaymentOrder:
    """La banque a rendu l'argent après la confirmation : tout l'ordre est annulé."""
    if not reason.strip():
        raise Refused("Donnez un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        order = _locked(ledger, order_id, expected_version)
        _expect(order, Status.CONFIRMED)
        lines = _lines_of(order)
        advances = [line.pk for line in lines if line.kind == Line.ADVANCE]
        if (
            PaymentLine.objects.filter(kind=Line.DEDUCTION, rejected=False, object_id__in=advances)
            .exclude(order__status=Status.CANCELLED)
            .exists()
        ):
            raise Refused(
                "Une avance de cet ordre est déjà déduite ailleurs : annulez d'abord cette "
                "déduction.",
                code="AVANCE_UTILISEE",
            )
        order.cancel_entry = entries.negate(
            ledger,
            order.entry,
            day=periods.today(),
            label=f"Règlement annulé {order.number}",
        )
        order.status, order.reason = Status.CANCELLED, reason.strip()
        order.save()
        _settle(order, lines, "accounting.supplier_payment_reversed", -1)
        audit.record("payment_order.reverse", order, after={**_trace(order), "reason": reason})
        common.changed()
    return order


# Achats.


def guard(invoice) -> None:
    """Une facture comptée se règle par un ordre : la noter payée à la main laisserait la dette."""
    if (
        SourceDocument.objects.filter(
            kind="purchasing.supplier_invoice_approved", object_id=invoice.pk
        )
        .exclude(status=SourceDocument.Status.DISCARDED)
        .exists()
    ):
        raise Refused(
            "Cette facture est dans la comptabilité : réglez-la avec un ordre de règlement.",
            code="REGLEMENT_COMPTABLE",
        )


def pending(establishment_id) -> list[str]:
    count = PaymentOrder.objects.filter(
        establishment_id=establishment_id, status__in=PaymentOrder.ACTIVE
    ).count()
    return [f"{count} ordre(s) de règlement en cours"] if count else []

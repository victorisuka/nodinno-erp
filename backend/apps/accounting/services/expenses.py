"""Factures de frais, sans commande : eau, loyer, honoraires (section 8.3).

La facture se compte dès qu'elle est soumise : la dette existe. Au-dessus du seuil, une autre
personne donne l'accord avant le paiement ; refusée, son écriture est annulée par une autre.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, notifications, parameters, uploads
from apps.purchasing.models import Supplier
from apps.purchasing.services import settlement
from apps.socle.models import Tax, TaxRate
from apps.socle.services import money

from ..models import (
    Account,
    Department,
    ExpenseInvoice,
    ExpenseLine,
    PaymentLine,
    RuleLine,
    RuleVersion,
    ThirdParty,
)
from . import accounts, common, documents, entries, integration, periods, posting, third_parties

Status = ExpenseInvoice.Status
Side = RuleLine.Side
ZERO, MAX_LINES, MAX_FOUND = Decimal(0), 50, 20
APPROVE = "expense_invoice.approve"
FIELDS = ("supplier_number", "label", "invoiced_on", "due_on", "currency")
DUPLICATE = "Cette facture de ce fournisseur est déjà saisie."
IN_PURCHASES = "Cette facture de ce fournisseur est déjà saisie dans les Achats."


# Fournisseurs.


def _party(module, supplier) -> integration.Party:
    return integration.Party(module, str(supplier.pk), supplier.code, supplier.name)


def _account(ledger) -> Account:
    """Compte des fournisseurs : celui de la règle publiée, sinon le seul 401 du plan."""
    line = (
        RuleLine.objects.filter(
            rule_version__rule__ledger=ledger,
            rule_version__rule__kind="supplier_invoice",
            rule_version__status=RuleVersion.Status.PUBLISHED,
            side=Side.CREDIT,
            account__isnull=False,
        )
        .select_related("account")
        .first()
    )
    if line:
        return line.account
    rows = accounts.with_children(ledger.accounts.filter(status=Account.Status.ACTIVE))
    found = list(rows.filter(number__startswith="401", is_control=True, subdivided=False)[:2])
    if len(found) != 1:
        raise Refused(
            "Publiez d'abord la règle « Facture fournisseur » : elle donne le compte des "
            "fournisseurs.",
            code="REGLE_ABSENTE",
        )
    return found[0]


def creditors(ledger, establishment_id, text="") -> list[dict]:
    """Tiers des comptes fournisseurs, puis fiches des Achats encore sans auxiliaire."""
    text = text.strip()
    named = Q(name__icontains=text) | Q(code__istartswith=text) if text else Q()
    if " " in text:  # « code nom », comme la liste le propose.
        code, name = text.split(" ", 1)
        named |= Q(code__iexact=code, name__istartswith=name.strip())
    rows = ThirdParty.objects.filter(
        named, ledger=ledger, status=ThirdParty.Status.ACTIVE, account__number__startswith="40"
    ).select_related("account")
    found = [
        {
            "third_party_id": row.pk,
            "supplier_id": row.source_id if row.source_module == third_parties.PURCHASING else None,
            "code": row.code,
            "name": row.name,
            "account_number": row.account.number,
        }
        for row in rows.order_by("name", "pk")[:MAX_FOUND]
    ]
    known = ThirdParty.objects.filter(ledger=ledger, source_module=third_parties.PURCHASING)
    others = (
        settlement.suppliers_of(establishment_id)
        .filter(named)
        .exclude(pk__in=known.values("source_id"))
    )
    found += [
        {
            "third_party_id": None,
            "supplier_id": row.pk,
            "code": row.code,
            "name": row.name,
            "account_number": "",
        }
        for row in others.order_by("name", "pk")[: MAX_FOUND - len(found)]
    ]
    return sorted(found, key=lambda row: row["name"].casefold())


def creditor(ledger, establishment_id, *, third_party_id=None, supplier_id=None) -> ThirdParty:
    """Le tiers choisi ; l'auxiliaire d'un fournisseur des Achats naît à sa première pièce."""
    if third_party_id:
        row = ThirdParty.objects.select_related("account").get(pk=third_party_id, ledger=ledger)
        row = row.merged_into or row
        if row.status != ThirdParty.Status.ACTIVE or not row.account.number.startswith("40"):
            raise Refused(
                f"{row.name} n'est pas un fournisseur actif.", code="FOURNISSEUR_INDISPONIBLE"
            )
        return row
    if not supplier_id:
        raise Refused("Choisissez le fournisseur.", code="FOURNISSEUR_OBLIGATOIRE")
    supplier = settlement.suppliers_of(establishment_id).filter(pk=supplier_id).first()
    if supplier is None:
        raise Supplier.DoesNotExist
    return third_parties.ensure(
        ledger, _account(ledger), _party(third_parties.PURCHASING, supplier)
    )


# Saisie.


def _lines(ledger, currency, rows) -> list[ExpenseLine]:
    if not rows or len(rows) > MAX_LINES:
        raise Refused(f"Une facture a de 1 à {MAX_LINES} lignes.", code="FACTURE_INCOMPLETE")
    found = []
    for rank, row in enumerate(rows, start=1):

        def refuse(message, code="FACTURE_INCOMPLETE", rank=rank):
            raise Refused(f"Ligne {rank} : {message}", code=code)

        account = Account.objects.get(pk=row["account_id"], ledger=ledger)
        if account.number[0] not in "26":
            refuse("choisissez un compte de charge ou d'immobilisation.", "COMPTE_INVALIDE")
        accounts.check_postable(account)
        department = None
        if row.get("department_id") and account.number[0] == "6":
            department = Department.objects.get(pk=row["department_id"], ledger=ledger)
        if account.number[0] == "6" and department is None:
            refuse("choisissez un service.", "AXE_OBLIGATOIRE")
        tax, tax_amount = (row.get("tax") or "").strip(), row.get("tax_amount") or ZERO
        if tax and not Tax.objects.filter(code=tax).exists():
            refuse(f"taxe inconnue : {tax}.", "TAXE_INCONNUE")
        if tax_amount and not tax:
            refuse("choisissez la taxe de ce montant.", "TAXE_INCONNUE")
        net = row["net"]
        if any(money.quantize(value, currency) != value for value in (net, tax_amount)):
            refuse(f"trop de décimales pour {currency}.", "MONTANT_INVALIDE")
        if net <= 0 or tax_amount < 0:
            refuse("le montant doit être positif.", "MONTANT_INVALIDE")
        found.append(
            ExpenseLine(
                position=rank,
                account=account,
                department=department,
                label=(row.get("label") or "").strip(),
                net=net,
                tax=tax,
                tax_amount=tax_amount,
                recoverable=bool(tax and row.get("recoverable")),
            )
        )
    return found


def _apply(ledger, invoice, data, rows) -> None:
    for name in FIELDS:
        if name in data:
            setattr(invoice, name, data[name])
    invoice.supplier_number = " ".join(invoice.supplier_number.split()).upper()
    invoice.label = invoice.label.strip()
    invoice.currency = money.currency(invoice.currency).code
    if not invoice.supplier_number or not invoice.label:
        raise Refused("Indiquez le numéro et l'objet de la facture.", code="FACTURE_INCOMPLETE")
    if invoice.invoiced_on > periods.today():
        raise Refused("La facture ne peut pas être à venir.", code="DATE_INVALIDE")
    if invoice.due_on < invoice.invoiced_on:
        raise Refused("L'échéance ne précède pas la facture.", code="DATE_INVALIDE")
    invoice.third_party = creditor(
        ledger,
        invoice.establishment_id,
        third_party_id=data.get("third_party_id"),
        supplier_id=data.get("supplier_id"),
    )
    _check_number(invoice)
    lines = _lines(ledger, invoice.currency, rows)
    total = sum((line.net + line.tax_amount for line in lines), ZERO)
    if total != data["total"]:
        raise Refused(
            f"Les lignes font {money.quantize(total, invoice.currency)} {invoice.currency}, et non "
            "le total de la facture.",
            code="TOTAL_DIFFERENT",
        )
    invoice.total = total
    user_id = str(current().user_id)
    if user_id not in invoice.authors:
        invoice.authors = [*invoice.authors, user_id]
    try:
        with transaction.atomic():
            invoice.save()
    except IntegrityError as error:
        if "accounting_expense_number" not in str(error):
            raise
        raise Refused(DUPLICATE, code="FACTURE_EN_DOUBLE") from None
    invoice.lines.all().delete()
    for line in lines:
        line.invoice = invoice
        line.save()


def _check_number(invoice) -> None:
    """Le couple fournisseur et numéro se contrôle ici et dans les Achats (8.3)."""
    party = invoice.third_party
    if party.source_module == third_parties.PURCHASING and settlement.number_used(
        party.source_id, invoice.supplier_number
    ):
        raise Refused(IN_PURCHASES, code="FACTURE_EN_DOUBLE")


def number_check(supplier_id, number) -> None:
    """Appelé par les Achats avant d'enregistrer une facture."""
    if (
        ExpenseInvoice.objects.filter(
            third_party__source_module=third_parties.PURCHASING,
            third_party__source_id=supplier_id,
            supplier_number=number,
        )
        .exclude(status=Status.CANCELLED)
        .exists()
    ):
        raise Refused(
            "Cette facture de ce fournisseur est déjà saisie dans les factures de frais.",
            code="FACTURE_EN_DOUBLE",
        )


def _trace(invoice) -> dict:
    return {
        "number": invoice.supplier_number,
        "supplier": invoice.third_party.name,
        "total": str(money.quantize(invoice.total, invoice.currency)),
        "currency": invoice.currency,
        "status": invoice.status,
    }


def create(ledger_id, establishment_id, *, lines, **data) -> ExpenseInvoice:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        invoice = ExpenseInvoice(ledger=ledger, establishment_id=establishment_id)
        _apply(ledger, invoice, data, lines)
        audit.record("expense_invoice.create", invoice, after=_trace(invoice))
        common.changed()
    return invoice


def _locked(ledger, invoice_id, expected_version=None) -> ExpenseInvoice:
    invoice = (
        ExpenseInvoice.objects.select_for_update(of=("self",))
        .select_related("third_party__account", "file")
        .get(pk=invoice_id, ledger=ledger)
    )
    if expected_version is not None:
        common.check_version(invoice, expected_version)
    return invoice


def _draft(invoice) -> None:
    if invoice.status != Status.DRAFT:
        raise Refused(
            "Une facture soumise ne se modifie plus : annulez-la, puis saisissez-la de nouveau.",
            code="FACTURE_FIGEE",
        )


def update(ledger_id, invoice_id, *, expected_version, lines, **data) -> ExpenseInvoice:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        invoice = _locked(ledger, invoice_id, expected_version)
        _draft(invoice)
        before = _trace(invoice)
        invoice.version += 1
        _apply(ledger, invoice, data, lines)
        audit.record("expense_invoice.edit", invoice, before=before, after=_trace(invoice))
        common.changed()
    return invoice


def attach(ledger_id, invoice_id, content) -> ExpenseInvoice:
    body, content_type, extension = uploads.checked(content)
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        invoice = _locked(ledger, invoice_id)
        _draft(invoice)
        before = invoice.file
        invoice.file = files.store(
            body, name=f"{invoice.supplier_number}.{extension}", content_type=content_type
        )
        invoice.version += 1
        invoice.save()
        if before:
            files.remove(before)
        common.changed()
    return invoice


def delete(ledger_id, invoice_id) -> None:
    """Un brouillon n'a rien produit."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        invoice = _locked(ledger, invoice_id)
        _draft(invoice)
        audit.record("expense_invoice.delete", invoice, before=_trace(invoice))
        stored = invoice.file
        invoice.delete()
        if stored:
            files.remove(stored)
        common.changed()


# Écriture et accord.


def _value(invoice) -> integration.Value:
    at = datetime.datetime.combine(invoice.invoiced_on, datetime.time(23, 59, 59), datetime.UTC)
    return integration.Value(invoice.total, invoice.currency, at=at)


def rate_of(code, day) -> Decimal | None:
    """Taux du Socle à cette date (RG-FIS-03)."""
    rows = TaxRate.objects.filter(tax__code=code, valid_from__lte=day).exclude(valid_to__lte=day)
    return rows.values_list("value", flat=True).first()


def _book(ledger, invoice):
    """Charge et taxe récupérable, contre le fournisseur ; sa facture suit le lettrage."""
    rules = posting.Rules(ledger)
    rate = _value(invoice).rate(ledger.currency)
    day, site, rows = invoice.invoiced_on, invoice.establishment_id, []

    def add(side, account, amount, *, department=None, third_party=None, piece=None, taxes=()):
        if amount:
            rows.append(
                posting.Row(
                    side=side,
                    account=account,
                    department=department,
                    third_party=third_party,
                    party=None,
                    currency=invoice.currency,
                    rate=rate,
                    piece=piece,
                    original=amount,
                    taxes=list(taxes),
                )
            )

    taxes = {}
    for line in invoice.lines.select_related("account", "department"):
        lost = ZERO if line.recoverable else line.tax_amount
        add(Side.DEBIT, line.account, line.net + lost, department=line.department)
        if line.recoverable:
            base, amount = taxes.get(line.tax, (ZERO, ZERO))
            taxes[line.tax] = (base + line.net, amount + line.tax_amount)
    for tax, (base, amount) in taxes.items():
        rule = rules.find("expense_tax", day, site, tax=tax).lines.all()[0]
        part = integration.TaxPart(tax, rate_of(tax, day), base, amount)
        add(
            Side.DEBIT,
            posting.account_of(rule),
            amount,
            third_party=rule.third_party,
            taxes=[part],
        )
    party = invoice.third_party
    add(Side.CREDIT, party.account, invoice.total, third_party=party, piece=invoice.pk)
    return entries.post(
        ledger,
        journal=documents.journal_for(ledger, integration.PURCHASES),
        day=day,
        label=f"{invoice.label} · {party.name}"[:200],
        number=invoice.supplier_number,
        rows=posting.manual(rules, rows, establishment_id=site, day=day, due_on=invoice.due_on),
    )


def _limit(key) -> Decimal:
    return Decimal(parameters.get(key, None))


def submit(ledger_id, invoice_id, *, expected_version) -> ExpenseInvoice:
    """Compte la facture, et demande l'accord au-dessus du seuil."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        invoice = _locked(ledger, invoice_id, expected_version)
        _draft(invoice)
        _check_number(invoice)
        legal = money.quantize(
            invoice.total * _value(invoice).rate(ledger.currency), ledger.currency
        )
        if invoice.file_id is None and legal > _limit("accounting.attachment_threshold"):
            raise Refused("Joignez la facture reçue.", code="DOCUMENT_OBLIGATOIRE")
        invoice.entry = _book(ledger, invoice)
        alone = legal <= _limit("accounting.expense_approval_threshold")
        invoice.status = Status.PAYABLE if alone else Status.TO_APPROVE
        invoice.version += 1
        invoice.save()
        audit.record("expense_invoice.submit", invoice, after=_trace(invoice))
        if not alone:
            for member in notifications.holders(APPROVE, invoice.establishment_id):
                if str(member.user_id) not in invoice.authors:
                    notifications.notify(
                        member.pk,
                        "expense_invoice.to_approve",
                        number=invoice.supplier_number,
                        name=invoice.third_party.name,
                    )
        common.changed()
    return invoice


def _waiting(ledger, invoice_id, expected_version) -> ExpenseInvoice:
    invoice = _locked(ledger, invoice_id, expected_version)
    if invoice.status != Status.TO_APPROVE:
        raise Refused("Cette facture n'attend pas d'accord.", code="FACTURE_FIGEE")
    if str(current().user_id) in invoice.authors:
        raise Refused(
            "Vous avez saisi cette facture : une autre personne donne l'accord.",
            code="AUTO_APPROBATION",
        )
    invoice.decided_by_id, invoice.decided_at = current().user_id, timezone.now()
    invoice.version += 1
    return invoice


def _tell_author(invoice, kind) -> None:
    common.notify_user(
        invoice.created_by_id, kind, number=invoice.supplier_number, name=invoice.third_party.name
    )


def approve(ledger_id, invoice_id, *, expected_version) -> ExpenseInvoice:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        invoice = _waiting(ledger, invoice_id, expected_version)
        invoice.status = Status.PAYABLE
        invoice.save()
        audit.record("expense_invoice.approve", invoice, after=_trace(invoice))
        _tell_author(invoice, "expense_invoice.approved")
        common.changed()
    return invoice


def _undo(ledger, invoice, reason) -> None:
    if not reason.strip():
        raise Refused("Donnez un motif.", code="MOTIF_OBLIGATOIRE")
    invoice.cancel_entry = entries.negate(
        ledger,
        invoice.entry,
        day=periods.today(),
        label=f"Annulation {invoice.supplier_number} · {invoice.third_party.name}"[:200],
    )
    invoice.status, invoice.reason = Status.CANCELLED, reason.strip()
    invoice.save()


def refuse(ledger_id, invoice_id, *, expected_version, reason) -> ExpenseInvoice:
    """L'écriture est annulée par son contraire ; une nouvelle saisie remplace la facture."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        invoice = _waiting(ledger, invoice_id, expected_version)
        _undo(ledger, invoice, reason)
        audit.record(
            "expense_invoice.refuse", invoice, after={**_trace(invoice), "reason": invoice.reason}
        )
        _tell_author(invoice, "expense_invoice.refused")
        common.changed()
    return invoice


def cancel(ledger_id, invoice_id, *, expected_version, reason) -> ExpenseInvoice:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        invoice = _locked(ledger, invoice_id, expected_version)
        if invoice.status not in (Status.TO_APPROVE, Status.PAYABLE):
            raise Refused("Cette facture ne s'annule pas.", code="FACTURE_FIGEE")
        if (
            invoice.paid_amount
            or PaymentLine.objects.filter(object_id=invoice.pk, active=True).exists()
        ):
            raise Refused(
                "Cette facture est réglée, ou dans un ordre de règlement.", code="FACTURE_REGLEE"
            )
        invoice.version += 1
        _undo(ledger, invoice, reason)
        audit.record(
            "expense_invoice.cancel", invoice, after={**_trace(invoice), "reason": invoice.reason}
        )
        common.changed()
    return invoice


def paid(invoice_id, amount) -> None:
    """Règlement confirmé, ou annulé avec un montant négatif ; dossier verrouillé."""
    invoice = ExpenseInvoice.objects.select_for_update().get(pk=invoice_id)
    invoice.paid_amount += amount
    invoice.status = Status.PAID if invoice.paid_amount == invoice.total else Status.PAYABLE
    invoice.version += 1
    invoice.save()

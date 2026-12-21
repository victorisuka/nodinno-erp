"""Encaissements, affectations, acomptes et compte client (spécifications du Socle, 6 ; lot L4).

Un encaissement fait entrer l'argent ; une affectation dit quelle part règle quelle facture
(décision S6). Rien ne se supprime ni ne se modifie : seules des lignes s'ajoutent
(RG-PAI-01). Contrepassation et remboursement : lot L5 ; caisses et espèces : lot L6.
"""

import re
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, sequences

from ..models import Customer, Invoice, Payment, PaymentAllocation, PaymentMethod
from . import customers, money

Status = Payment.Status
Kind = PaymentMethod.Kind
DUE = (Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID)
AVAILABLE = (Status.VALIDATED, Status.PARTIALLY_ALLOCATED)
# Champs de détail admis par moyen ; jamais de numéro de carte complet (RG-PAI-05).
DETAILS = {
    Kind.CASH: (),
    Kind.CARD: ("last4", "terminal"),
    Kind.TRANSFER: ("bank",),
    Kind.CHEQUE: ("bank", "cheque_date"),
    Kind.MOBILE_MONEY: ("operator", "phone"),
}
# 13 à 19 chiffres, espaces ou tirets compris : la forme d'un numéro de carte.
CARD_NUMBER = re.compile(r"(?:\d[ -]?){12,18}\d")
METHOD_FIELDS = (
    "name",
    "accounting_account",
    "needs_validation",
    "comment_required",
    "max_amount",
    "active",
)


def cash_session_open(establishment_id) -> bool:
    """Une session de caisse est-elle ouverte (RG-PAI-03) ? Les caisses arrivent au lot L6."""
    return False


# Moyens de paiement.


def add_method(
    *,
    establishment_id,
    code,
    name,
    kind,
    currency,
    accounting_account="",
    needs_validation=None,
    comment_required=False,
    max_amount=None,
) -> PaymentMethod:
    establishment = Establishment.objects.get(pk=establishment_id)
    currency = money.currency(currency).code
    accepted = establishment.accepted_currencies or [establishment.main_currency]
    if currency not in accepted:
        raise Refused(
            f"L'établissement n'accepte pas la devise {currency}.", code="DEVISE_NON_ACCEPTEE"
        )
    if needs_validation is None:
        needs_validation = kind in (Kind.CHEQUE, Kind.TRANSFER)
    with transaction.atomic():
        try:
            with transaction.atomic():
                method = PaymentMethod.objects.create(
                    establishment=establishment,
                    code=code.strip().upper(),
                    name=name.strip(),
                    kind=kind,
                    currency=currency,
                    accounting_account=accounting_account,
                    needs_validation=needs_validation,
                    comment_required=comment_required,
                    max_amount=max_amount,
                )
        except IntegrityError:
            raise Refused(f"Le code {code} existe déjà.", code="CODE_EXISTANT") from None
        audit.record(
            "payment_method.create",
            method,
            after={"code": method.code, "kind": kind, "currency": currency},
        )
    return method


def update_method(method_id, **changes) -> PaymentMethod:
    """Le code, le type et la devise ne changent pas : ils sont copiés sur les encaissements."""
    with transaction.atomic():
        method = PaymentMethod.objects.select_for_update().get(pk=method_id)
        before = {field: str(getattr(method, field)) for field in changes}
        for field, value in changes.items():
            if field not in METHOD_FIELDS:
                raise Refused(f"Champ non modifiable : {field}.")
            setattr(method, field, value)
        method.save()
        audit.record(
            "payment_method.edit",
            method,
            before=before,
            after={field: str(getattr(method, field)) for field in changes},
        )
    return method


# Calculs.


def allocated(payment) -> Decimal:
    total = payment.allocations.aggregate(total=Sum("amount"))["total"]
    return total or Decimal(0)


def available(payment) -> Decimal:
    """Part encore libre : c'est un crédit du client (section 6.3)."""
    if payment.status not in AVAILABLE:
        return Decimal(0)
    return payment.amount - allocated(payment)


def paid(invoice) -> Decimal:
    total = invoice.allocations.aggregate(total=Sum("invoice_amount"))["total"]
    return total or Decimal(0)


def balance_due(invoice) -> Decimal:
    if invoice.status not in DUE:
        return Decimal(0)
    return invoice.total - paid(invoice)


# Encaissement.


def _no_card_number(*values) -> None:
    for value in values:
        if value and CARD_NUMBER.search(str(value)):
            raise Refused(
                "Ne saisissez jamais un numéro de carte : seulement les 4 derniers chiffres.",
                code="DONNEE_CARTE_INTERDITE",
            )


def _details(method, details) -> dict:
    details = {key: str(value).strip() for key, value in (details or {}).items() if value}
    unknown = set(details) - set(DETAILS[method.kind])
    if unknown:
        raise Refused(f"Détail non admis pour ce moyen : {', '.join(sorted(unknown))}.")
    if "last4" in details and not re.fullmatch(r"\d{4}", details["last4"]):
        raise Refused(
            "Les 4 derniers chiffres de la carte, pas davantage.", code="DONNEE_CARTE_INTERDITE"
        )
    _no_card_number(*details.values())
    return details


def _replay(existing, *, method_id, amount, customer_id) -> Payment:
    """Même clé : même encaissement, jamais un second (RG-PAI-10)."""
    same = (
        str(existing.method_id) == str(method_id)
        and existing.amount == Decimal(amount)
        and str(existing.customer_id) == str(customers.resolve(customer_id).pk)
    )
    if not same:
        raise Refused(
            "Cette clé d'idempotence a déjà servi pour un autre encaissement.",
            code="CLE_IDEMPOTENCE_REUTILISEE",
        )
    return existing


def record(
    *,
    establishment_id,
    customer_id,
    method_id,
    amount,
    idempotency_key,
    reference="",
    details=None,
    comment="",
    value_date=None,
    origin_type="",
    origin_id="",
    allocations=None,
    oldest_first=False,
) -> tuple[Payment, bool]:
    """Service enregistrer_paiement / poster_acompte (section 11.2).

    Renvoie l'encaissement et `True` s'il vient d'être créé, `False` s'il existait déjà
    avec cette clé. Sans affectation, c'est un acompte : un crédit sur le compte du client.
    """
    key = (idempotency_key or "").strip()
    if not key:
        raise Refused("Clé d'idempotence obligatoire.", code="CLE_IDEMPOTENCE_OBLIGATOIRE")
    existing = Payment.objects.filter(idempotency_key=key).first()
    if existing:
        return _replay(existing, method_id=method_id, amount=amount, customer_id=customer_id), False
    try:
        with transaction.atomic():
            payment = _create(
                establishment_id=establishment_id,
                customer_id=customer_id,
                method_id=method_id,
                amount=amount,
                key=key,
                reference=reference,
                details=details,
                comment=comment,
                value_date=value_date,
                origin_type=origin_type,
                origin_id=origin_id,
            )
            if allocations or oldest_first:
                if payment.status == Status.RECORDED:
                    raise Refused(
                        "Cet encaissement doit d'abord être validé.",
                        code="ENCAISSEMENT_NON_VALIDE",
                    )
                allocate(payment.pk, allocations or [], oldest_first=oldest_first)
                payment.refresh_from_db()
    except IntegrityError:
        # Deux envois simultanés : le second retrouve l'encaissement du premier.
        existing = Payment.objects.filter(idempotency_key=key).first()
        if existing is None:
            raise
        return _replay(existing, method_id=method_id, amount=amount, customer_id=customer_id), False
    return payment, True


def _create(
    *,
    establishment_id,
    customer_id,
    method_id,
    amount,
    key,
    reference,
    details,
    comment,
    value_date,
    origin_type,
    origin_id,
) -> Payment:
    method = PaymentMethod.objects.filter(
        pk=method_id, establishment_id=establishment_id, active=True
    ).first()
    if method is None:
        raise Refused("Moyen de paiement inconnu ou inactif.", code="MOYEN_INCONNU")
    customer = customers.resolve(customer_id)
    if customer.status == Customer.Status.ANONYMISED:
        raise Refused("Ce client est anonymisé.", code="CLIENT_INACTIF")
    amount = Decimal(amount)
    rounded = money.quantize(amount, method.currency)
    if amount <= 0 or rounded != amount:
        raise Refused(
            f"Montant invalide pour la devise {method.currency}.", code="MONTANT_INVALIDE"
        )
    if method.max_amount is not None and amount > method.max_amount:
        raise Refused(
            f"Montant au-delà du plafond de ce moyen ({method.max_amount}).",
            code="PLAFOND_MOYEN",
        )
    if method.comment_required and not comment.strip():
        raise Refused(
            "Un commentaire est obligatoire pour ce moyen.", code="COMMENTAIRE_OBLIGATOIRE"
        )
    if method.kind == Kind.CASH and not cash_session_open(establishment_id):
        raise Refused(
            "Aucune session de caisse ouverte : les espèces ne peuvent pas être encaissées.",
            code="CAISSE_FERMEE",
        )
    _no_card_number(reference, comment)
    details = _details(method, details)
    establishment = Establishment.objects.get(pk=establishment_id)
    main = establishment.main_currency or method.currency
    now = timezone.now()
    rate = money.rate(method.currency, main, now)  # TAUX_CHANGE_ABSENT si aucun (RG-PAI-11).
    number, _value, _period = sequences.take(establishment.pk, "payment", at=now)
    validated = not method.needs_validation
    payment = Payment.objects.create(
        number=number,
        establishment=establishment,
        customer=customer,
        method=method,
        amount=amount,
        currency=method.currency,
        main_currency=main,
        exchange_rate=rate,
        status=Status.VALIDATED if validated else Status.RECORDED,
        received_at=now,
        value_date=value_date,
        reference=reference.strip(),
        details=details,
        comment=comment.strip(),
        origin_type=origin_type,
        origin_id=str(origin_id or ""),
        idempotency_key=key,
        validated_at=now if validated else None,
    )
    audit.record(
        "payment.create",
        payment,
        after={
            "number": number,
            "amount": str(amount),
            "currency": method.currency,
            "method": method.code,
            "status": payment.status,
        },
    )
    if validated:
        _validated_event(payment)
    return payment


def _validated_event(payment) -> None:
    events.emit(
        "payment.validated",
        payload={"payment_id": str(payment.pk), "number": payment.number},
    )


def validate(payment_id, *, user_id) -> Payment:
    """Chèque ou virement vérifié : l'argent devient disponible pour l'affectation."""
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)
        if payment.status != Status.RECORDED:
            raise Refused("Cet encaissement est déjà validé.", code="DEJA_VALIDE")
        payment.status = Status.VALIDATED
        payment.validated_at = timezone.now()
        payment.validated_by_id = user_id
        payment.save()
        audit.record(
            "payment.validate",
            payment,
            before={"status": Status.RECORDED},
            after={"status": Status.VALIDATED},
        )
        _validated_event(payment)
    return payment


# Affectation.


def _eligible(payment):
    """Factures que ce client peut régler : les siennes, ou celles des personnes de sa société."""
    return Invoice.objects.filter(
        establishment_id=payment.establishment_id, status__in=DUE, kind=Invoice.Kind.INVOICE
    ).filter(customer_id__in=_payers(payment.customer_id))


def _payers(customer_id):
    return [
        customer_id,
        *Customer.objects.filter(company_id=customer_id).values_list("pk", flat=True),
    ]


def _share(payment, invoice, free, wanted):
    """Montant pris sur l'encaissement et montant porté sur la facture, au taux du paiement."""
    rate = money.rate(payment.currency, invoice.currency, payment.received_at)
    due = invoice.total - paid(invoice)
    full = money.quantize(due / rate, payment.currency)  # Ce qu'il faut pour solder.
    if full == 0:
        full = Decimal(1).scaleb(-money.currency(payment.currency).decimals)
    if wanted is not None and Decimal(wanted) > full:
        raise Refused(
            f"Montant supérieur au restant dû ({full} {payment.currency}).",
            code="AFFECTATION_EXCESSIVE",
        )
    amount = min(free, full if wanted is None else Decimal(wanted))
    if amount <= 0:
        return None
    if amount >= full:
        return min(amount, full), due, rate  # Solde exact, sans reliquat d'arrondi.
    covered = min(money.quantize(amount * rate, invoice.currency), due)
    return amount, covered, rate


def allocate(payment_id, items, *, oldest_first=False) -> list[PaymentAllocation]:
    """Impute une part de l'encaissement sur une ou plusieurs factures (section 6.4).

    `items` : [{"invoice_id", "amount"}], montants dans la devise de l'encaissement ;
    sans montant, le dû de la facture ou ce qui reste. `oldest_first` règle les plus
    anciennes factures dues du client avec ce qui reste.
    """
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)
        if payment.status not in AVAILABLE:
            raise Refused(
                "Cet encaissement n'est pas disponible pour une affectation.",
                code="ENCAISSEMENT_NON_VALIDE"
                if payment.status == Status.RECORDED
                else "AFFECTATION_EXCESSIVE",
            )
        eligible = _eligible(payment)
        if oldest_first:
            ordered = eligible.order_by("issue_date", "number_value").values_list("pk", flat=True)
            items = [{"invoice_id": pk, "amount": None} for pk in ordered]
        created = []
        free = payment.amount - allocated(payment)
        for item in items:
            if free <= 0:
                if oldest_first:
                    break
                raise Refused(
                    "Plus rien à affecter sur cet encaissement.", code="AFFECTATION_EXCESSIVE"
                )
            invoice = eligible.select_for_update().filter(pk=item["invoice_id"]).first()
            if invoice is None:
                raise Refused(
                    "Facture introuvable, déjà réglée ou d'un autre client.",
                    code="AFFECTATION_EXCESSIVE",
                )
            wanted = item.get("amount")
            if wanted is not None and Decimal(wanted) > free:
                raise Refused(
                    f"Il ne reste que {free} {payment.currency} sur cet encaissement.",
                    code="AFFECTATION_EXCESSIVE",
                )
            share = _share(payment, invoice, free, wanted)
            if share is None:
                continue
            amount, covered, rate = share
            if covered > invoice.total - paid(invoice):
                raise Refused("Montant supérieur au restant dû.", code="AFFECTATION_EXCESSIVE")
            created.append(
                PaymentAllocation.objects.create(
                    payment=payment,
                    invoice=invoice,
                    amount=amount,
                    invoice_amount=covered,
                    rate=rate,
                )
            )
            free -= amount
            invoice.status = (
                Invoice.Status.PAID
                if paid(invoice) >= invoice.total
                else Invoice.Status.PARTIALLY_PAID
            )
            invoice.save(update_fields=["status", "updated_at"])
        if not created:
            raise Refused("Aucune facture due à régler.", code="AFFECTATION_EXCESSIVE")
        payment.status = Status.ALLOCATED if free <= 0 else Status.PARTIALLY_ALLOCATED
        payment.save(update_fields=["status", "updated_at"])
        audit.record(
            "payment.allocate",
            payment,
            after={
                "allocations": [
                    {"invoice": str(a.invoice_id), "amount": str(a.amount)} for a in created
                ]
            },
        )
        events.emit("payment.allocated", payload={"payment_id": str(payment.pk)})
    return created


# Compte client (section 6.3, E51).


def _totals(rows, field, totals):
    for currency, value in rows:
        entry = totals.setdefault(currency, {"credit": Decimal(0), "due": Decimal(0)})
        entry[field] += value


def account(customer_id, establishment_id) -> dict:
    """Crédits disponibles, factures dues et solde net, par devise, dans l'établissement."""
    customer = customers.resolve(customer_id)
    credits = [
        (payment, available(payment))
        for payment in Payment.objects.filter(
            customer=customer, establishment_id=establishment_id, status__in=AVAILABLE
        )
        .select_related("method")
        .order_by("received_at")
    ]
    credits = [(p, a) for p, a in credits if a > 0]
    dues = [
        (invoice, balance_due(invoice))
        for invoice in Invoice.objects.filter(
            customer=customer, establishment_id=establishment_id, status__in=DUE
        ).order_by("issue_date", "number_value")
    ]
    totals = {}
    _totals(((p.currency, a) for p, a in credits), "credit", totals)
    _totals(((i.currency, d) for i, d in dues), "due", totals)
    return {
        "customer": customer,
        "credits": credits,
        "invoices": dues,
        "totals": [
            {
                "currency": currency,
                "credit": values["credit"],
                "due": values["due"],
                # Positif : le client doit ; négatif : il a un crédit.
                "net": values["due"] - values["credit"],
            }
            for currency, values in sorted(totals.items())
        ],
    }


def statement(customer_id, establishment_id, start=None, end=None) -> list[dict]:
    """Relevé : factures au débit, encaissements validés au crédit, solde cumulé par devise."""
    customer = customers.resolve(customer_id)
    entries = []
    invoices = Invoice.objects.filter(
        customer=customer, establishment_id=establishment_id, kind=Invoice.Kind.INVOICE
    ).exclude(status__in=[Invoice.Status.DRAFT, Invoice.Status.CANCELLED])
    for invoice in invoices:
        entries.append((invoice.issue_date, 0, invoice.currency, invoice.number, invoice.total, 0))
    payments = Payment.objects.filter(customer=customer, establishment_id=establishment_id).exclude(
        status=Status.RECORDED
    )
    for payment in payments:
        day = timezone.localtime(payment.received_at).date()
        entries.append((day, 1, payment.currency, payment.number, 0, payment.amount))
    entries.sort(key=lambda e: (e[0], e[1], e[3]))
    balances, lines = {}, []
    for day, _order, currency, reference, debit, credit in entries:
        balance = balances.get(currency, Decimal(0)) + debit - credit
        balances[currency] = balance
        if (start and day < start) or (end and day > end):
            continue
        lines.append(
            {
                "date": day,
                "reference": reference,
                "currency": currency,
                "debit": debit,
                "credit": credit,
                "balance": balance,
            }
        )
    return lines


def anonymisation_blockers(customer) -> list[str]:
    """Un client qui doit de l'argent, ou à qui on en doit, ne s'anonymise pas (RG-CLI-08)."""
    reasons = []
    if any(balance_due(i) > 0 for i in Invoice.objects.filter(customer=customer, status__in=DUE)):
        reasons.append("factures non soldées")
    if any(
        available(p) > 0 for p in Payment.objects.filter(customer=customer, status__in=AVAILABLE)
    ):
        reasons.append("crédit disponible sur son compte")
    return reasons


# Reçu (section 8 : document conservé une fois produit).


def receipt(payment_id) -> Payment:
    from apps.core.services import files

    from .. import pdf

    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)
        if payment.receipt_id is None:
            if payment.status == Status.RECORDED:
                raise Refused(
                    "Le reçu est disponible après validation.", code="ENCAISSEMENT_NON_VALIDE"
                )
            content = pdf.render_receipt(payment)
            stored = files.store(
                content, name=f"{payment.number}.pdf", content_type="application/pdf"
            )
            payment.receipt = stored
            payment.save(update_fields=["receipt", "updated_at"])
    return payment

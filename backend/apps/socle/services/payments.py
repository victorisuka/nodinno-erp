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

from apps.core.context import current as context_current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, sequences

from ..models import (
    ApprovalRequest,
    Customer,
    Invoice,
    Payment,
    PaymentAllocation,
    PaymentMethod,
    PaymentOperation,
)
from . import customers, money, published

Status = Payment.Status
Kind = PaymentMethod.Kind
Operation = PaymentOperation.Kind
REFUND = "payment_refund"
DUE = (Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID)
AVAILABLE = (Status.VALIDATED, Status.PARTIALLY_ALLOCATED)
# Champs de détail admis par moyen ; jamais de numéro de carte complet (RG-PAI-05).
DETAILS = {
    Kind.CASH: (),
    Kind.CARD: ("last4", "terminal"),
    Kind.TRANSFER: ("bank",),
    Kind.CHEQUE: ("bank", "cheque_date"),
    Kind.MOBILE_MONEY: ("operator", "phone"),
    Kind.GIFT_CARD: ("code",),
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


# Origine d'un encaissement qui vend un bon cadeau : un passif, jamais un crédit client.
GIFT_SALE = "bon_cadeau"


def _session(establishment_id):
    """Session de caisse ouverte du caissier connecté, s'il en a une (RG-PAI-03)."""
    from . import cash

    return cash.current(establishment_id, context_current().user_id)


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
    """Affecté, net des libérations (avoir, contrepassation)."""
    total = payment.allocations.aggregate(total=Sum("amount"))["total"]
    return total or Decimal(0)


def refunded(payment) -> Decimal:
    total = payment.operations.filter(kind=Operation.REFUND).aggregate(total=Sum("amount"))
    return total["total"] or Decimal(0)


def available(payment) -> Decimal:
    """Part encore libre : c'est un crédit du client (section 6.3)."""
    if payment.status not in AVAILABLE or payment.origin_type == GIFT_SALE:
        return Decimal(0)
    return payment.amount - allocated(payment) - refunded(payment)


def paid(invoice) -> Decimal:
    total = invoice.allocations.aggregate(total=Sum("invoice_amount"))["total"]
    return total or Decimal(0)


def credited(invoice) -> Decimal:
    """Total des avoirs émis sur la facture (section 5.6)."""
    total = (
        Invoice.objects.filter(original_invoice=invoice, kind=Invoice.Kind.CREDIT_NOTE)
        .exclude(status=Invoice.Status.DRAFT)
        .aggregate(total=Sum("total"))["total"]
    )
    return total or Decimal(0)


def balance_due(invoice) -> Decimal:
    if invoice.kind != Invoice.Kind.INVOICE or invoice.status not in DUE:
        return Decimal(0)
    return invoice.total - paid(invoice) - credited(invoice)


def refresh_invoice(invoice) -> None:
    """État d'une facture émise, d'après ses affectations et ses avoirs (section 5.2)."""
    settled, credit = paid(invoice), credited(invoice)
    if credit >= invoice.total:
        status = Invoice.Status.CANCELLED
    elif settled + credit >= invoice.total:
        status = Invoice.Status.PAID
    elif settled > 0:
        status = Invoice.Status.PARTIALLY_PAID
    else:
        status = Invoice.Status.ISSUED
    if status != invoice.status:
        invoice.status = status
        invoice.save(update_fields=["status", "updated_at"])


def refresh_payment(payment) -> None:
    """État d'un encaissement validé, d'après ce qui est affecté et remboursé (section 6.2)."""
    if payment.status in (Status.RECORDED, Status.REVERSED):
        return
    if payment.origin_type == GIFT_SALE:
        status = Status.ALLOCATED
        if status != payment.status:
            payment.status = status
            payment.save(update_fields=["status", "updated_at"])
        return
    used, given_back = allocated(payment), refunded(payment)
    if given_back >= payment.amount or (given_back > 0 and used + given_back >= payment.amount):
        status = Status.REFUNDED  # Rendu au client, en tout ou en partie (section 6.2).
    elif used + given_back >= payment.amount:
        status = Status.ALLOCATED
    elif used + given_back > 0:
        status = Status.PARTIALLY_ALLOCATED
    else:
        status = Status.VALIDATED
    if status != payment.status:
        payment.status = status
        payment.save(update_fields=["status", "updated_at"])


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
    tendered=None,
    change_currency=None,
    tip=0,
) -> tuple[Payment, bool]:
    """Service enregistrer_paiement / poster_acompte (section 11.2).

    En espèces, `tendered` est le montant remis par le client et `change_currency` la devise
    de la monnaie rendue, au taux du jour (RG-DEV-04). `tip` s'ajoute au montant : il passe par
    la caisse ou la banque, sans jamais régler une facture ni créditer le client.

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
                tendered=tendered,
                change_currency=change_currency,
                tip=tip,
            )
            made = []
            if allocations or oldest_first:
                if payment.status == Status.RECORDED:
                    raise Refused(
                        "Cet encaissement doit d'abord être validé.",
                        code="ENCAISSEMENT_NON_VALIDE",
                    )
                made = allocate(
                    payment.pk, allocations or [], oldest_first=oldest_first, direct=True
                )
                payment.refresh_from_db()
            if payment.status != Status.RECORDED:
                _validated_event(payment, made)
            if made:
                published.payment_allocated(payment, made, direct=True)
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
    tendered=None,
    change_currency=None,
    tip=0,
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
    tip = Decimal(tip or 0)
    if tip < 0 or money.quantize(tip, method.currency) != tip:
        raise Refused("Pourboire invalide pour cette devise.", code="MONTANT_INVALIDE")
    if tip and method.kind == Kind.GIFT_CARD:
        raise Refused(
            "Un pourboire ne se paie pas avec un bon cadeau.", code="POURBOIRE_IMPOSSIBLE"
        )
    if method.max_amount is not None and amount + tip > method.max_amount:
        raise Refused(
            f"Montant au-delà du plafond de ce moyen ({method.max_amount}).",
            code="PLAFOND_MOYEN",
        )
    if method.comment_required and not comment.strip():
        raise Refused(
            "Un commentaire est obligatoire pour ce moyen.", code="COMMENTAIRE_OBLIGATOIRE"
        )
    session = _session(establishment_id)
    if method.kind == Kind.CASH:
        if session is None:
            raise Refused(
                "Ouvrez votre session de caisse pour encaisser des espèces.",
                code="CAISSE_FERMEE",
            )
        if method.currency not in session.register.currencies:
            raise Refused(
                f"La caisse {session.register.code} n'accepte pas le {method.currency}.",
                code="DEVISE_NON_ACCEPTEE",
            )
    elif tendered is not None:
        raise Refused("La monnaie ne se rend qu'en espèces.", code="RENDU_IMPOSSIBLE")
    if method.kind == Kind.GIFT_CARD and origin_type == GIFT_SALE:
        raise Refused(
            "Un bon cadeau ne s'achète pas avec un autre bon cadeau.", code="BON_POUR_BON"
        )
    _no_card_number(reference, comment)
    details = _details(method, details)
    if method.kind == Kind.GIFT_CARD and not details.get("code"):
        raise Refused("Saisissez le code du bon cadeau.", code="BON_INCONNU")
    change = cash_change(method, amount + tip, tendered, change_currency, session)
    if change:
        details.update({k: str(v) for k, v in change.items()})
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
        tip=tip,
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
        cash_session=session,
    )
    if method.kind == Kind.CASH:
        from . import cash

        received = Decimal(change["tendered"]) if change else amount + tip
        cash.move(session, cash.Move.PAYMENT, received, method.currency, payment=payment)
        if change and Decimal(change["change"]):
            cash.move(
                session,
                cash.Move.CHANGE,
                -Decimal(change["change"]),
                change["change_currency"],
                payment=payment,
            )
    if method.kind == Kind.GIFT_CARD:
        from . import gift_cards

        gift_cards.redeem(payment, details["code"])
    if origin_type == GIFT_SALE and validated:
        payment.status = Status.ALLOCATED  # Un passif : jamais un crédit du client.
        payment.save(update_fields=["status", "updated_at"])
    audit.record(
        "payment.create",
        payment,
        after={
            "number": number,
            "amount": str(amount),
            **({"tip": str(tip)} if tip else {}),
            "currency": method.currency,
            "method": method.code,
            "status": payment.status,
        },
    )
    return payment


def cash_change(method, amount, tendered, change_currency, session) -> dict | None:
    """Monnaie rendue, éventuellement dans une autre devise, au taux du jour (RG-PAI-04)."""
    if tendered is None or method.kind != Kind.CASH:
        return None
    tendered = Decimal(tendered)
    if money.quantize(tendered, method.currency) != tendered or tendered < amount:
        raise Refused(
            "Le montant remis ne couvre pas l'encaissement.", code="MONTANT_REMIS_INSUFFISANT"
        )
    code = (change_currency or method.currency).upper()
    if code not in session.register.currencies:
        raise Refused(
            f"La caisse n'a pas de {code} pour rendre la monnaie.", code="DEVISE_NON_ACCEPTEE"
        )
    due_back = tendered - amount
    change = (
        due_back
        if code == method.currency
        else money.quantize(due_back * money.rate(method.currency, code), code, cash=True)
    )
    return {
        "tendered": money.quantize(tendered, method.currency),
        "change": money.quantize(change, code),
        "change_currency": code,
    }


def _validated_event(payment, allocations=()) -> None:
    events.emit(
        "payment.validated",
        payload={"payment_id": str(payment.pk), "number": payment.number},
    )
    published.payment_validated(payment, allocations)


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


def _eligible(payment, any_customer=False):
    """Factures que ce client peut régler : les siennes, ou celles des personnes de sa société."""
    due = Invoice.objects.filter(
        establishment_id=payment.establishment_id, status__in=DUE, kind=Invoice.Kind.INVOICE
    )
    return due if any_customer else due.filter(customer_id__in=_payers(payment.customer_id))


def _payers(customer_id):
    return [
        customer_id,
        *Customer.objects.filter(company_id=customer_id).values_list("pk", flat=True),
    ]


def _full(due, rate, currency) -> Decimal:
    """Ce qu'il faut dans cette devise pour solder `due` ; au moins sa plus petite unité."""
    full = money.quantize(due / rate, currency)
    return full or Decimal(1).scaleb(-money.currency(currency).decimals)


def to_settle(invoice, currency) -> Decimal:
    """Reste à payer d'une facture, dans la devise d'un moyen de paiement, au taux du moment."""
    return _full(balance_due(invoice), money.rate(currency, invoice.currency), currency)


def _share(payment, invoice, free, wanted):
    """Montant pris sur l'encaissement et montant porté sur la facture, au taux du paiement."""
    rate = money.rate(payment.currency, invoice.currency, payment.received_at)
    due = balance_due(invoice)
    full = _full(due, rate, payment.currency)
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


def allocate(
    payment_id, items, *, oldest_first=False, any_customer=False, direct=False
) -> list[PaymentAllocation]:
    """Impute une part de l'encaissement sur une ou plusieurs factures (section 6.4).

    `items` : [{"invoice_id", "amount"}], montants dans la devise de l'encaissement ;
    sans montant, le dû de la facture ou ce qui reste. `oldest_first` règle les plus
    anciennes factures dues du client avec ce qui reste. `any_customer` : réservé à une vente du
    client de passage refaite au nom du vrai client. `direct` : avec l'encaissement lui-même, qui
    publie alors les deux faits.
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
        eligible = _eligible(payment, any_customer)
        if oldest_first:
            ordered = eligible.order_by("issue_date", "number_value").values_list("pk", flat=True)
            items = [{"invoice_id": pk, "amount": None} for pk in ordered]
        created = []
        free = available(payment)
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
            if covered > balance_due(invoice):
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
            refresh_invoice(invoice)
        if not created:
            raise Refused("Aucune facture due à régler.", code="AFFECTATION_EXCESSIVE")
        refresh_payment(payment)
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
        if not direct:
            published.payment_allocated(payment, created)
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
            customer=customer,
            establishment_id=establishment_id,
            status__in=DUE,
            kind=Invoice.Kind.INVOICE,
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


# Libération, contrepassation et remboursement (section 6.5).


def release(invoice, amount, *, credit_note=None, operation=None) -> Decimal:
    """Rend à leurs encaissements `amount` (devise de la facture), affectations récentes d'abord.

    Des lignes négatives s'ajoutent ; la part libérée redevient un crédit du client.
    Renvoie ce qui a été libéré.
    """
    left = Decimal(amount)
    touched = []
    rows = PaymentAllocation.objects.select_related("payment").filter(
        invoice=invoice, release_of__isnull=True
    )
    if operation is not None:
        rows = rows.filter(payment=operation.payment)
    for row in rows.order_by("-created_at"):
        if left <= 0:
            break
        done = row.releases.aggregate(a=Sum("amount"), i=Sum("invoice_amount"))
        free_amount = row.amount + (done["a"] or 0)
        free_invoice = row.invoice_amount + (done["i"] or 0)
        if free_invoice <= 0:
            continue
        take = min(free_invoice, left)
        back = (
            free_amount
            if take == free_invoice
            else min(free_amount, money.quantize(take / row.rate, row.payment.currency))
        )
        PaymentAllocation.objects.create(
            payment=row.payment,
            invoice=invoice,
            amount=-back,
            invoice_amount=-take,
            rate=row.rate,
            release_of=row,
            credit_note=credit_note,
            operation=operation,
        )
        touched.append(row.payment)
        left -= take
    for payment in {p.pk: p for p in touched}.values():
        payment.refresh_from_db()
        refresh_payment(payment)
    return Decimal(amount) - left


def released_by(credit_note) -> list[PaymentAllocation]:
    """Montants (négatifs) rendus à leurs encaissements par un avoir (interface des modules)."""
    rows = PaymentAllocation.objects.filter(credit_note=credit_note).select_related(
        "payment__customer", "invoice__customer"
    )
    return list(rows.order_by("created_at", "id"))


def _operation_key(key):
    key = (key or "").strip()
    if not key:
        raise Refused("Clé d'idempotence obligatoire.", code="CLE_IDEMPOTENCE_OBLIGATOIRE")
    return key


def reverse(payment_id, *, reason, idempotency_key, unpaid_cheque=False) -> PaymentOperation:
    """Contrepassation : une écriture inverse annule l'encaissement, l'original reste visible.

    Le jour même de l'encaissement (date d'exploitation de l'établissement), ou à tout moment
    pour un chèque revenu impayé, qui rouvre le dû des factures réglées (RG-PAI-08).
    """
    key = _operation_key(idempotency_key)
    existing = PaymentOperation.objects.filter(idempotency_key=key).first()
    if existing:
        return existing
    if not (reason or "").strip():
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        payment = Payment.objects.select_for_update().select_related("method").get(pk=payment_id)
        if payment.status == Status.REVERSED:
            raise Refused("Cet encaissement est déjà contrepassé.", code="DEJA_CONTREPASSE")
        if refunded(payment) > 0:
            raise Refused(
                "Un encaissement déjà remboursé ne se contrepasse plus.",
                code="CONTREPASSATION_IMPOSSIBLE",
            )
        establishment = payment.establishment
        same_day = sequences.operating_date(establishment, payment.received_at) == (
            sequences.operating_date(establishment)
        )
        if unpaid_cheque and payment.method.kind != Kind.CHEQUE:
            raise Refused("Seul un chèque peut revenir impayé.", code="CONTREPASSATION_IMPOSSIBLE")
        if not same_day and not unpaid_cheque:
            raise Refused(
                "Une contrepassation se fait le jour même ; après, passez par un avoir "
                "ou un remboursement.",
                code="CONTREPASSATION_IMPOSSIBLE",
            )
        if payment.method.kind == Kind.CASH:
            session = payment.cash_session
            if session is None or session.status != "ouverte":
                raise Refused(
                    "La session de caisse de cet encaissement est fermée : passez par un "
                    "remboursement.",
                    code="CONTREPASSATION_IMPOSSIBLE",
                )
        if payment.origin_type == GIFT_SALE:
            from . import gift_cards

            gift_cards.cancel_sale(payment)
        operation = PaymentOperation.objects.create(
            payment=payment,
            kind=Operation.REVERSAL,
            amount=payment.amount,
            reason=reason.strip(),
            idempotency_key=key,
        )
        invoices = {a.invoice_id: a.invoice for a in payment.allocations.select_related("invoice")}
        for invoice in invoices.values():
            Invoice.objects.select_for_update().filter(pk=invoice.pk).first()
            covered = PaymentAllocation.objects.filter(payment=payment, invoice=invoice).aggregate(
                total=Sum("invoice_amount")
            )["total"] or Decimal(0)
            if covered > 0:
                release(invoice, covered, operation=operation)
            refresh_invoice(invoice)
        if payment.method.kind == Kind.CASH:
            from . import cash

            for movement in payment.cash_movements.all():
                cash.move(
                    payment.cash_session,
                    cash.Move.REVERSAL,
                    -movement.amount,
                    movement.currency,
                    reason=operation.reason,
                    payment=payment,
                )
        before = payment.status
        payment.status = Status.REVERSED
        payment.save(update_fields=["status", "updated_at"])
        audit.record(
            "payment.reverse",
            payment,
            before={"status": before},
            after={
                "status": Status.REVERSED,
                "reason": operation.reason,
                "unpaid_cheque": unpaid_cheque,
            },
        )
        events.emit(
            "payment.reversed", payload={"payment_id": str(payment.pk), "number": payment.number}
        )
        published.payment_reversed(payment, operation, unpaid_cheque)
    return operation


def _threshold(payment) -> Decimal:
    from apps.core.services import parameters

    return Decimal(
        parameters.get("socle.refund_approval_threshold", establishment_id=payment.establishment_id)
    )


def _refund(payment, amount, reason, key, reference="", approval=None) -> PaymentOperation:
    if payment.status not in (*AVAILABLE, Status.ALLOCATED):
        raise Refused("Cet encaissement ne peut pas être remboursé.", code="REMBOURSEMENT_EXCESSIF")
    if amount > available(payment):
        raise Refused(
            f"Remboursement au-delà de la part libre de l'encaissement ({available(payment)} "
            f"{payment.currency}) : créditez d'abord la facture par un avoir.",
            code="REMBOURSEMENT_EXCESSIF",
        )
    if payment.method.kind == Kind.GIFT_CARD:
        raise Refused(
            "Un paiement par bon cadeau ne se rembourse pas en argent.",
            code="REMBOURSEMENT_IMPOSSIBLE",
        )
    session = None
    if payment.method.kind == Kind.CASH:
        session = _session(payment.establishment_id)
        if session is None:
            raise Refused(
                "Ouvrez votre session de caisse pour rembourser en espèces.",
                code="CAISSE_FERMEE",
            )
    operation = PaymentOperation.objects.create(
        payment=payment,
        kind=Operation.REFUND,
        amount=amount,
        reason=reason,
        reference=reference,
        approval=approval,
        idempotency_key=key,
    )
    if session is not None:
        from . import cash

        cash.move(
            session, cash.Move.REFUND, -amount, payment.currency, reason=reason, payment=payment
        )
    refresh_payment(payment)
    audit.record(
        "payment.refund",
        payment,
        after={"amount": str(amount), "reason": reason, "approval": str(approval and approval.pk)},
    )
    events.emit(
        "payment.refunded",
        payload={"payment_id": str(payment.pk), "amount": str(amount)},
    )
    published.payment_refunded(payment, operation)
    return operation


def refund(payment_id, *, amount, reason, idempotency_key, user_id, reference=""):
    """Rend de l'argent par le moyen d'origine (workflow 9.4).

    Renvoie l'opération, ou la demande d'approbation si le montant dépasse le seuil de
    l'établissement (contre-valeur en devise principale) : un autre responsable décide.
    """
    key = _operation_key(idempotency_key)
    existing = PaymentOperation.objects.filter(idempotency_key=key).first()
    if existing:
        return existing
    pending = ApprovalRequest.objects.filter(kind=REFUND, details__idempotency_key=key).first()
    if pending:
        return pending
    if not (reason or "").strip():
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    amount = Decimal(amount)
    with transaction.atomic():
        payment = Payment.objects.select_for_update().select_related("method").get(pk=payment_id)
        if payment.method.kind == Kind.GIFT_CARD:
            raise Refused(
                "Un paiement par bon cadeau ne se rembourse pas en argent.",
                code="REMBOURSEMENT_IMPOSSIBLE",
            )
        if amount <= 0 or money.quantize(amount, payment.currency) != amount:
            raise Refused("Montant invalide.", code="MONTANT_INVALIDE")
        if amount > available(payment):
            raise Refused(
                f"Remboursement au-delà de la part libre ({available(payment)} "
                f"{payment.currency}).",
                code="REMBOURSEMENT_EXCESSIF",
            )
        if amount * payment.exchange_rate > _threshold(payment):
            request = ApprovalRequest.objects.create(
                kind=REFUND,
                object_id=payment.pk,
                requested_by_id=user_id,
                value=amount,
                reason=reason.strip()[:300],
                # La clé et la référence voyagent avec la demande jusqu'à la décision.
                details={"idempotency_key": key, "reference": reference},
            )
            audit.record(
                "payment.refund_request",
                request,
                after={"payment": payment.number, "amount": str(amount)},
            )
            return request
        return _refund(payment, amount, reason.strip(), key, reference)


def decide_refund(request_id, *, user_id, approve: bool, note=""):
    """Qui demande ne décide jamais (décision A4) ; l'accord exécute le remboursement."""
    with transaction.atomic():
        request = ApprovalRequest.objects.select_for_update().get(pk=request_id, kind=REFUND)
        if request.status != ApprovalRequest.Status.PENDING:
            raise Refused("Cette demande a déjà été traitée.", code="DEMANDE_TRAITEE")
        if str(request.requested_by_id) == str(user_id):
            raise Refused(
                "Vous ne pouvez pas approuver votre propre demande.",
                code="SEPARATION_DES_TACHES",
            )
        request.status = (
            ApprovalRequest.Status.APPROVED if approve else ApprovalRequest.Status.REFUSED
        )
        request.decided_by_id = user_id
        request.decided_at = timezone.now()
        operation = None
        if approve:
            payment = (
                Payment.objects.select_for_update()
                .select_related("method")
                .get(pk=request.object_id)
            )
            operation = _refund(
                payment,
                request.value,
                request.reason,
                request.details["idempotency_key"],
                request.details.get("reference", ""),
                request,
            )
        request.note = note[:300]
        request.save()
        audit.record(
            "payment.refund_decision",
            request,
            after={"status": request.status, "note": note},
        )
    return request, operation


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


def by_origin(origin_type, origin_id) -> list[Payment]:
    """Encaissements liés à un objet d'un module (acompte d'une réservation…), hors contrepassés.

    Interface de service pour les modules (décision S7) : ils ne lisent pas les tables du Socle.
    """
    return list(
        Payment.objects.filter(origin_type=origin_type, origin_id=str(origin_id))
        .exclude(status=Status.REVERSED)
        .order_by("received_at")
    )


def received(payment) -> Decimal:
    """Montant encaissé, net des remboursements."""
    return payment.amount - refunded(payment) if payment.status != Status.RECORDED else Decimal(0)


def can_settle(payment, customer_id) -> bool:
    """Cet encaissement peut-il régler une facture de ce client (le sien, ou sa société) ?"""
    return customer_id in _payers(payment.customer_id)


def outstanding(customer_id, currency) -> Decimal:
    """Factures dues d'un client dans toute l'organisation : son plafond vaut partout."""
    total = Decimal(0)
    for invoice in Invoice.objects.filter(
        customer_id=customer_id, status__in=DUE, kind=Invoice.Kind.INVOICE
    ):
        due = balance_due(invoice)
        if due > 0:
            total += (
                due
                if invoice.currency == currency
                else money.convert(due, invoice.currency, currency)["amount"]
            )
    return total

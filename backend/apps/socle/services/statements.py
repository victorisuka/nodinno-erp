"""Relevé de compte d'un client dans un établissement, à l'écran et en PDF (6.3, décision 0038).

Le solde du relevé est toujours celui du compte client : ce que le client doit, moins ses
crédits. Deux règlements ne se voient pas dans les pièces seules et ont leurs propres lignes :
celui de la facture d'un autre (une société pour son employé) et celui dans une autre devise.
"""

from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import F, Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment

from .. import pdf
from ..models import Invoice, Payment, PaymentAllocation, PaymentOperation
from . import customers, documents, languages, money, payments

# Nature d'une ligne : les pièces, les opérations sur un encaissement, puis les affectations.
INVOICE, CREDIT_NOTE = Invoice.Kind.INVOICE.value, Invoice.Kind.CREDIT_NOTE.value
PAYMENT, ALLOCATION = "encaissement", "affectation"
KINDS = {
    INVOICE: ("Facture", "Invoice"),
    CREDIT_NOTE: ("Avoir", "Credit note"),
    PAYMENT: ("Paiement reçu", "Payment received"),
    PaymentOperation.Kind.REFUND.value: ("Remboursement", "Refund"),
    PaymentOperation.Kind.REVERSAL.value: ("Paiement annulé", "Payment reversed"),
    ALLOCATION: ("Paiement affecté", "Payment applied"),
}


def _entries(customer, hotel) -> list[dict]:
    zone = ZoneInfo(hotel.timezone or "UTC")
    scope = {"customer": customer, "establishment": hotel}
    found = []

    def add(rank, day, kind, reference, currency, amount):
        """`amount` positif : le client doit plus ; négatif : il doit moins."""
        found.append(
            {
                "order": (day, rank, reference),
                "date": day,
                "kind": kind,
                "reference": reference,
                "currency": currency,
                "debit": max(amount, Decimal(0)),
                "credit": max(-amount, Decimal(0)),
            }
        )

    def local(moment):
        return timezone.localdate(moment, zone)

    for piece in Invoice.objects.filter(**scope).exclude(status=Invoice.Status.DRAFT):
        sign = -1 if piece.kind == CREDIT_NOTE else 1
        add(0, piece.issue_date, piece.kind, piece.number, piece.currency, sign * piece.total)
    received = (
        Payment.objects.filter(**scope)
        .exclude(status=Payment.Status.RECORDED)
        # La vente d'un bon cadeau n'est pas un crédit du compte : le bon le porte.
        .exclude(origin_type=payments.GIFT_SALE)
        .prefetch_related("operations")
    )
    for payment in received:
        number, currency = payment.number, payment.currency
        add(1, local(payment.received_at), PAYMENT, number, currency, -payment.amount)
        for operation in payment.operations.all():
            day = local(operation.created_at)
            add(2, day, operation.kind, number, currency, operation.amount)
    shares = (
        PaymentAllocation.objects.filter(
            Q(payment__customer=customer) | Q(invoice__customer=customer),
            payment__establishment=hotel,
        )
        .exclude(payment__customer=F("invoice__customer"), payment__currency=F("invoice__currency"))
        .select_related("payment", "invoice")
    )
    for share in shares:
        payment, invoice = share.payment, share.invoice
        reference, day = f"{payment.number} > {invoice.number}", local(share.created_at)
        if payment.customer_id == customer.pk:
            add(3, day, ALLOCATION, reference, payment.currency, share.amount)
        if invoice.customer_id == customer.pk:
            add(3, day, ALLOCATION, reference, invoice.currency, -share.invoice_amount)
    return sorted(found, key=lambda entry: entry["order"])


def _customer(customer_id):
    customer = customers.resolve(customer_id)
    if customer.walk_in_establishment_id:
        raise Refused(
            "Le client de passage réunit plusieurs personnes : il n'a pas de relevé.",
            code="RELEVE_IMPOSSIBLE",
        )
    return customer


def _by_currency(entries, start, end) -> list[dict]:
    if start and end and start > end:
        raise Refused("La période est inversée.", code="PERIODE_INVALIDE")
    accounts = {}
    for entry in entries:
        if end and entry["date"] > end:
            continue
        account = accounts.setdefault(
            entry["currency"],
            {
                "currency": entry["currency"],
                "opening": Decimal(0),
                "debit": Decimal(0),
                "credit": Decimal(0),
                "closing": Decimal(0),
                "lines": [],
            },
        )
        account["closing"] += entry["debit"] - entry["credit"]
        if start and entry["date"] < start:
            account["opening"] = account["closing"]
            continue
        account["debit"] += entry["debit"]
        account["credit"] += entry["credit"]
        account["lines"].append({**entry, "balance": account["closing"]})
    return [a for _, a in sorted(accounts.items()) if a["lines"] or a["closing"]]


def accounts(customer_id, establishment_id, start=None, end=None) -> list[dict]:
    """Par devise : solde au début, lignes de la période, totaux et solde à la fin."""
    hotel = Establishment.objects.get(pk=establishment_id)
    return _by_currency(_entries(_customer(customer_id), hotel), start, end)


def balances(customer_id, establishment_id, *ends) -> list[list[dict]]:
    """Soldes non nuls par devise à chacune de ces dates ; `None` : aujourd'hui compris."""
    hotel = Establishment.objects.get(pk=establishment_id)
    entries = _entries(_customer(customer_id), hotel)
    return [
        [
            {"currency": account["currency"], "amount": account["closing"]}
            for account in _by_currency(entries, None, end)
            if account["closing"]
        ]
        for end in ends
    ]


def document(customer_id, establishment_id, start=None, end=None, *, language="") -> dict:
    """Le relevé en PDF, dans la langue du client sauf choix contraire. Il n'est pas conservé :
    il se refait à tout moment depuis les pièces, qui ne changent pas."""
    customer = _customer(customer_id)
    hotel = Establishment.objects.get(pk=establishment_id)
    language = languages.code(language) if language else languages.of(customer, hotel)
    today = timezone.localdate(timezone.now(), ZoneInfo(hotel.timezone or "UTC"))
    end = end or today
    rows = _by_currency(_entries(customer, hotel), start, end)

    def text(value, currency):
        return str(money.quantize(value, currency))

    dues = []
    if end >= today:  # Ce qui reste dû se connaît aujourd'hui, pas à une date passée.
        dues = [
            {
                "number": invoice.number,
                "due": invoice.due_date.isoformat() if invoice.due_date else "",
                "late": max((today - invoice.due_date).days, 0) if invoice.due_date else 0,
                "currency": invoice.currency,
                "balance": text(balance, invoice.currency),
            }
            for invoice, balance in payments.account(customer.pk, hotel.pk)["invoices"]
            if balance > 0
        ]
    content = {
        "language": language,
        "day": today.isoformat(),
        "start": start.isoformat() if start else "",
        "end": end.isoformat(),
        "customer": {"number": customer.number, "name": customer.display_name},
        "hotel": {key: getattr(hotel, key) for key in ("name", "address", "phone", "email")},
        "accounts": [
            {
                "currency": a["currency"],
                **{k: text(a[k], a["currency"]) for k in ("opening", "debit", "credit", "closing")},
                "lines": [
                    {
                        "date": line["date"].isoformat(),
                        "label": languages.say(language, *KINDS[line["kind"]]),
                        "reference": line["reference"],
                        **{k: text(line[k], a["currency"]) for k in ("debit", "credit", "balance")},
                    }
                    for line in a["lines"]
                ],
            }
            for a in rows
        ],
        "dues": dues,
    }
    letterhead = documents.letterhead(
        hotel, documents.STATEMENT, language, fallback=("header", "color", "bank_details")
    )
    prefix = languages.say(language, "releve", "statement")
    return {
        "name": f"{prefix}-{customer.number}-{end.isoformat()}.pdf",
        "content": content,
        "pdf": pdf.render_statement(content, letterhead),
    }

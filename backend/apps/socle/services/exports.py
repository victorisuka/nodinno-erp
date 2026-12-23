"""Exports vers un tableur : factures, encaissements et caisses d'une période (décision 0040).

Chaque ligne garde sa devise ; rien n'est converti, sinon par la contre-valeur au taux déjà figé
sur la pièce. Un avoir, un remboursement et une contrepassation sont négatifs : une somme de
colonne, devise par devise, est juste. Chaque export laisse une trace dans l'audit.
"""

import datetime
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Sum
from django.utils import timezone

from apps.core.models import Establishment, User
from apps.core.services import audit, spreadsheet
from apps.core.services.spreadsheet import DATE, MOMENT, MONEY, NUMBER, TEXT, Sheet, limited

from ..models import (
    CashMovement,
    CashSession,
    Invoice,
    InvoiceLine,
    InvoiceLineTax,
    Payment,
    PaymentAllocation,
    PaymentMethod,
    PaymentOperation,
    SalesFamily,
    Tax,
)
from . import money, payments
from .cash_reports import LABELS, LINES

INVOICE_KINDS = {"facture": "Facture", "avoir": "Avoir"}
INVOICE_STATUSES = {
    "emise": "Émise",
    "partiellement_reglee": "Partiellement réglée",
    "soldee": "Soldée",
    "annulee": "Annulée",
}
PAYMENT_STATUSES = {
    "saisi": "Saisi (à valider)",
    "valide": "Validé",
    "partiellement_affecte": "Partiellement affecté",
    "affecte": "Affecté",
    "contrepasse": "Contrepassé",
    "rembourse": "Remboursé",
}
K = PaymentMethod.Kind
METHOD_KINDS = {
    K.CASH: "Espèces",
    K.CARD: "Carte",
    K.TRANSFER: "Virement",
    K.CHEQUE: "Chèque",
    K.MOBILE_MONEY: "Mobile money",
    K.GIFT_CARD: "Bon cadeau",
}
OPERATIONS = {"contrepassation": "Contrepassation", "remboursement": "Remboursement"}
SESSIONS = {"fermee": "Fermée", "validee": "Validée"}


class _Hotel:
    """Dates et heures au fuseau de l'établissement, sans fuseau dans le fichier."""

    def __init__(self, establishment_id):
        self.place = Establishment.objects.get(pk=establishment_id)
        self.zone = ZoneInfo(self.place.timezone or "UTC")

    def moment(self, value):
        return timezone.localtime(value, self.zone).replace(tzinfo=None) if value else None

    def between(self, field, start, end) -> dict:
        """Du début du premier jour à la fin du dernier."""
        midnight = datetime.time.min
        after = datetime.datetime.combine(end + datetime.timedelta(days=1), midnight, self.zone)
        first = datetime.datetime.combine(start, midnight, self.zone)
        return {f"{field}__gte": first, f"{field}__lt": after}


def _finish(hotel, action, prefix, sheets, start, end) -> dict:
    """Le fichier et sa trace : qui a sorti quelle période, jamais le contenu."""
    audit.record(
        action,
        hotel.place,
        after={"from": str(start), "to": str(end), "rows": sum(len(s.rows) for s in sheets)},
    )
    return {
        "name": f"{prefix}-{start.isoformat()}-{end.isoformat()}.xlsx",
        "sheets": sheets,
        "content": spreadsheet.build(sheets),
    }


def _sums(queryset, key, field) -> dict:
    """Une seule requête pour toutes les pièces, au lieu d'une par ligne."""
    rows = queryset.order_by().values(key).annotate(total=Sum(field))
    return {row[key]: row["total"] for row in rows}


def _main(amount, piece):
    """Contre-valeur au taux figé sur la pièce ; vide s'il manque, jamais inventée."""
    if not piece.main_currency or piece.exchange_rate is None:
        return None
    return money.quantize(amount * piece.exchange_rate, piece.main_currency)


def _order(prefix="") -> list:
    """Par date ; le même jour, les factures avant les avoirs."""
    return [f"{prefix}issue_date", f"-{prefix}kind", f"{prefix}number_value"]


def invoices(establishment_id, start, end) -> dict:
    """Pièces émises : une ligne par pièce, puis le détail des taxes et des lignes."""
    hotel = _Hotel(establishment_id)
    pieces = Invoice.objects.filter(
        establishment_id=establishment_id, issue_date__gte=start, issue_date__lte=end
    ).exclude(status=Invoice.Status.DRAFT)
    paid = _sums(PaymentAllocation.objects.filter(invoice__in=pieces), "invoice", "invoice_amount")
    credited = _sums(
        Invoice.objects.filter(original_invoice__in=pieces, kind=Invoice.Kind.CREDIT_NOTE).exclude(
            status=Invoice.Status.DRAFT
        ),
        "original_invoice",
        "total",
    )
    families = dict(SalesFamily.objects.values_list("code", "name"))
    by_id, rows = {}, []
    for piece in limited(pieces.select_related("customer", "original_invoice").order_by(*_order())):
        sign = -1 if piece.kind == Invoice.Kind.CREDIT_NOTE else 1
        by_id[piece.pk] = piece, sign
        due = (
            piece.total - paid.get(piece.pk, 0) - credited.get(piece.pk, 0)
            if piece.kind == Invoice.Kind.INVOICE and piece.status in payments.DUE
            else Decimal(0)
        )
        rows.append(
            [
                piece.number,
                INVOICE_KINDS[piece.kind],
                piece.issue_date,
                piece.due_date,
                INVOICE_STATUSES[piece.status] if sign > 0 else "Émis",
                piece.customer_snapshot.get("number") or piece.customer.number,
                piece.customer_snapshot.get("name") or piece.customer.display_name,
                piece.original_invoice.number if piece.original_invoice_id else "",
                piece.reason,
                piece.currency,
                sign * piece.total_ht,
                sign * piece.total_tax,
                sign * piece.total,
                due,
                piece.exchange_rate,
                piece.main_currency,
                _main(sign * piece.total, piece),
            ]
        )
    # Les nuitées facturées avant la décision 0040 ne portent pas le type de leur taxe.
    kinds = dict(Tax.objects.values_list("code", "kind"))
    taxes = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for tax in limited(
        InvoiceLineTax.objects.filter(line__invoice__in=pieces)
        .select_related("line")
        .order_by(*_order("line__invoice__"), "tax_code", "line__position")
    ):
        kind = tax.kind or kinds.get(tax.tax_code, "")
        entry = taxes[tax.line.invoice_id, tax.tax_code, tax.tax_name, kind, tax.rate]
        entry[0] += tax.line.total_ht
        entry[1] += tax.amount
    tax_rows = []
    for (invoice_id, code, name, kind, rate), (base, amount) in taxes.items():
        piece, sign = by_id[invoice_id]
        percent = kind != Tax.Kind.FIXED
        tax_rows.append(
            [
                piece.number,
                piece.issue_date,
                code,
                name,
                rate if percent else None,
                None if percent else rate,
                piece.currency,
                sign * base,
                sign * amount,
            ]
        )
    line_rows = []
    for line in limited(
        InvoiceLine.objects.filter(invoice__in=pieces).order_by(*_order("invoice__"), "position")
    ):
        piece, sign = by_id[line.invoice_id]
        line_rows.append(
            [
                piece.number,
                piece.issue_date,
                line.label,
                families.get(line.family, line.family),
                line.quantity.normalize(),
                line.unit_price,
                piece.currency,
                sign * line.total_ht,
                sign * line.total_tax,
                sign * line.total,
            ]
        )
    sheets = [
        Sheet(
            "Factures et avoirs",
            [
                ("Numéro", TEXT),
                ("Type", TEXT),
                ("Date", DATE),
                ("Échéance", DATE),
                ("État", TEXT),
                ("N° client", TEXT),
                ("Client", TEXT),
                ("Facture d'origine", TEXT),
                ("Motif", TEXT),
                ("Devise", TEXT),
                ("Hors taxe", MONEY),
                ("Taxes", MONEY),
                ("Total", MONEY),
                ("Reste dû", MONEY),
                ("Taux de change", NUMBER),
                ("Devise principale", TEXT),
                ("Total en devise principale", MONEY),
            ],
            rows,
        ),
        Sheet(
            "Taxes",
            [
                ("Pièce", TEXT),
                ("Date", DATE),
                ("Code", TEXT),
                ("Taxe", TEXT),
                ("Taux (%)", NUMBER),
                ("Montant fixe", MONEY),
                ("Devise", TEXT),
                ("Hors taxe des lignes", MONEY),
                ("Taxe due", MONEY),
            ],
            tax_rows,
        ),
        Sheet(
            "Lignes",
            [
                ("Pièce", TEXT),
                ("Date", DATE),
                ("Désignation", TEXT),
                ("Famille", TEXT),
                ("Quantité", NUMBER),
                ("Prix unitaire", MONEY),
                ("Devise", TEXT),
                ("Hors taxe", MONEY),
                ("Taxes", MONEY),
                ("Total", MONEY),
            ],
            line_rows,
        ),
    ]
    return _finish(hotel, "invoice.export", "factures", sheets, start, end)


def receipts(establishment_id, start, end) -> dict:
    """Encaissements reçus, puis remboursements, contrepassations et affectations faits pendant
    la période, même sur un encaissement plus ancien."""
    hotel = _Hotel(establishment_id)
    received = Payment.objects.filter(
        establishment_id=establishment_id, **hotel.between("received_at", start, end)
    )
    used = _sums(PaymentAllocation.objects.filter(payment__in=received), "payment", "amount")
    back = _sums(
        PaymentOperation.objects.filter(payment__in=received, kind="remboursement"),
        "payment",
        "amount",
    )
    rows = []
    for payment in limited(received.select_related("customer", "method").order_by("received_at")):
        gift = payment.origin_type == payments.GIFT_SALE
        free = (
            payment.amount - used.get(payment.pk, 0) - back.get(payment.pk, 0)
            if payment.status in payments.AVAILABLE and not gift
            else Decimal(0)
        )
        rows.append(
            [
                payment.number,
                hotel.moment(payment.received_at),
                payment.value_date,
                payment.customer.number,
                payment.customer.display_name,
                payment.method.name,
                METHOD_KINDS[payment.method.kind],
                "Vente d'un bon cadeau" if gift else "",
                payment.reference,
                PAYMENT_STATUSES[payment.status],
                payment.currency,
                payment.amount,
                payment.tip,
                free,
                payment.exchange_rate,
                payment.main_currency,
                _main(payment.amount, payment),
            ]
        )
    operations = [
        [
            hotel.moment(operation.created_at),
            OPERATIONS[operation.kind],
            operation.payment.number,
            operation.payment.customer.display_name,
            operation.payment.method.name,
            operation.reason,
            operation.reference,
            operation.payment.currency,
            -operation.amount,
        ]
        for operation in limited(
            PaymentOperation.objects.filter(
                payment__establishment_id=establishment_id,
                **hotel.between("created_at", start, end),
            )
            .select_related("payment__customer", "payment__method")
            .order_by("created_at")
        )
    ]
    shares = [
        [
            hotel.moment(share.created_at),
            share.payment.number,
            share.invoice.number,
            share.payment.currency,
            share.amount,
            share.invoice.currency,
            share.invoice_amount,
            share.rate,
        ]
        for share in limited(
            PaymentAllocation.objects.filter(
                payment__establishment_id=establishment_id,
                **hotel.between("created_at", start, end),
            )
            .select_related("payment", "invoice")
            .order_by("created_at")
        )
    ]
    sheets = [
        Sheet(
            "Encaissements",
            [
                ("Numéro", TEXT),
                ("Reçu le", MOMENT),
                ("Date de valeur", DATE),
                ("N° client", TEXT),
                ("Client", TEXT),
                ("Moyen de paiement", TEXT),
                ("Type", TEXT),
                ("Nature", TEXT),
                ("Référence", TEXT),
                ("État", TEXT),
                ("Devise", TEXT),
                ("Montant", MONEY),
                ("Pourboire en plus", MONEY),
                ("Non affecté", MONEY),
                ("Taux de change", NUMBER),
                ("Devise principale", TEXT),
                ("Montant en devise principale", MONEY),
            ],
            rows,
        ),
        Sheet(
            "Remboursements",
            [
                ("Date", MOMENT),
                ("Opération", TEXT),
                ("Encaissement", TEXT),
                ("Client", TEXT),
                ("Moyen de paiement", TEXT),
                ("Motif", TEXT),
                ("Référence", TEXT),
                ("Devise", TEXT),
                ("Montant", MONEY),
            ],
            operations,
        ),
        Sheet(
            "Affectations",
            [
                ("Date", MOMENT),
                ("Encaissement", TEXT),
                ("Facture", TEXT),
                ("Devise du paiement", TEXT),
                ("Montant du paiement", MONEY),
                ("Devise de la facture", TEXT),
                ("Montant sur la facture", MONEY),
                ("Taux", NUMBER),
            ],
            shares,
        ),
    ]
    return _finish(hotel, "payment.export", "encaissements", sheets, start, end)


def cash_sessions(establishment_id, start, end) -> dict:
    """Sessions fermées pendant la période, par devise, et leurs mouvements. Une session encore
    ouverte n'y est pas : elle montrerait l'attendu que le comptage à l'aveugle cache."""
    hotel = _Hotel(establishment_id)
    sessions = CashSession.objects.filter(
        establishment_id=establishment_id,
        status__in=SESSIONS,
        **hotel.between("closed_at", start, end),
    )
    found = limited(
        sessions.select_related("register").prefetch_related("counts").order_by("closed_at")
    )
    people = {s.opened_by_id for s in found} | {s.validated_by_id for s in found}
    names = {
        user.pk: f"{user.first_name} {user.last_name}".strip()
        for user in User.objects.filter(pk__in=people - {None})
    }
    moves = CashMovement.objects.filter(session__in=sessions)
    totals = {
        (row["session"], row["currency"], row["kind"]): row["total"]
        for row in moves.order_by()
        .values("session", "currency", "kind")
        .annotate(total=Sum("amount"))
    }
    rows = [
        [
            session.register.code,
            session.register.name,
            names.get(session.opened_by_id, ""),
            hotel.moment(session.opened_at),
            hotel.moment(session.closed_at),
            SESSIONS[session.status],
            count.currency,
            count.opening_float,
            *(totals.get((session.pk, count.currency, kind.value), Decimal(0)) for kind in LABELS),
            count.expected,
            count.counted,
            count.difference,
            session.discrepancy_reason,
            names.get(session.validated_by_id, ""),
            hotel.moment(session.validated_at),
        ]
        for session in found
        for count in sorted(session.counts.all(), key=lambda c: c.currency)
    ]
    movements = [
        [
            hotel.moment(move.created_at),
            move.session.register.code,
            names.get(move.session.opened_by_id, ""),
            LINES[move.kind],
            move.payment.number if move.payment_id else "",
            move.reason,
            move.reference,
            move.currency,
            move.amount,
        ]
        for move in limited(
            moves.select_related("session__register", "payment").order_by("created_at")
        )
    ]
    sheets = [
        Sheet(
            "Sessions de caisse",
            [
                ("Caisse", TEXT),
                ("Nom", TEXT),
                ("Caissier", TEXT),
                ("Ouverte le", MOMENT),
                ("Fermée le", MOMENT),
                ("État", TEXT),
                ("Devise", TEXT),
                ("Fonds de départ", MONEY),
                *((label, MONEY) for label in LABELS.values()),
                ("Attendu", MONEY),
                ("Compté", MONEY),
                ("Écart", MONEY),
                ("Motif de l'écart", TEXT),
                ("Validée par", TEXT),
                ("Validée le", MOMENT),
            ],
            rows,
        ),
        Sheet(
            "Mouvements",
            [
                ("Date", MOMENT),
                ("Caisse", TEXT),
                ("Caissier", TEXT),
                ("Mouvement", TEXT),
                ("Encaissement", TEXT),
                ("Motif", TEXT),
                ("Justificatif", TEXT),
                ("Devise", TEXT),
                ("Montant", MONEY),
            ],
            movements,
        ),
    ]
    return _finish(hotel, "cash_session.export", "caisses", sheets, start, end)

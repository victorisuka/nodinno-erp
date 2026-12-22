"""Rapport de caisse à imprimer et à signer (spécifications du Socle, 7 ; décision 0039).

Il reprend une session fermée : ses mouvements et son comptage ne changent plus. Rien n'est
conservé, le rapport se refait à l'identique ; seule la validation s'y ajoute ensuite.
"""

from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Sum
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import User

from .. import pdf
from ..models import CashMovement, CashSession
from . import cash, documents, money

Status = CashSession.Status
Move = CashMovement.Kind
LABELS = {
    Move.PAYMENT: "Espèces reçues",
    Move.CHANGE: "Monnaie rendue",
    Move.REFUND: "Remboursements",
    Move.REVERSAL: "Contrepassations",
    Move.DEPOSIT: "Dépôts",
    Move.WITHDRAWAL: "Retraits",
    Move.EXPENSE: "Dépenses de petite caisse",
}
LINES = {
    Move.PAYMENT: "Encaissement",
    Move.CHANGE: "Monnaie rendue",
    Move.REFUND: "Remboursement",
    Move.REVERSAL: "Contrepassation",
    Move.DEPOSIT: "Dépôt",
    Move.WITHDRAWAL: "Retrait",
    Move.EXPENSE: "Dépense",
}


def _name(user_id) -> str:
    user = User.objects.filter(pk=user_id).first() if user_id else None
    return f"{user.first_name} {user.last_name}".strip() if user else ""


def _count(count, totals) -> dict:
    """Une devise : du fonds de départ à l'écart, puis le détail des coupures comptées."""
    code = count.currency

    def text(value):
        return str(money.quantize(value, code))

    faces = [
        {
            "face": row["face"],
            "quantity": row["quantity"],
            "amount": text(Decimal(row["face"]) * row["quantity"]),
        }
        for row in count.denominations
    ]
    detailed = sum((Decimal(face["amount"]) for face in faces), Decimal(0))
    return {
        "currency": code,
        "opening": text(count.opening_float),
        "moves": {kind.value: text(totals.get((code, kind.value), 0)) for kind in LABELS},
        "expected": text(count.expected),
        "counted": text(count.counted),
        "difference": text(count.difference),
        "faces": faces,
        "other": text(count.counted - detailed),
    }


def report(session) -> dict:
    """Contenu et PDF du rapport d'une session fermée ou validée."""
    if session.status not in (Status.CLOSED, Status.VALIDATED):
        # Avant le comptage, il montrerait l'attendu que le comptage à l'aveugle cache.
        raise Refused("Le rapport s'imprime une fois la session fermée.", code="SESSION_NON_FERMEE")
    hotel = session.establishment
    zone = ZoneInfo(hotel.timezone or "UTC")

    def moment(value, pattern="%d/%m/%Y %H:%M"):
        return timezone.localtime(value, zone).strftime(pattern) if value else ""

    rows = session.movements.order_by().values("currency", "kind").annotate(total=Sum("amount"))
    totals = {(row["currency"], row["kind"]): row["total"] for row in rows}
    content = {
        "hotel": {key: getattr(hotel, key) for key in ("name", "address", "phone", "email")},
        "register": {"code": session.register.code, "name": session.register.name},
        "cashier": _name(session.opened_by_id),
        "opened_at": moment(session.opened_at),
        "closed_at": moment(session.closed_at),
        "handover": session.previous_id is not None,
        "forced_by": _name(session.forced_by_id),
        "validated_by": _name(session.validated_by_id),
        "validated_at": moment(session.validated_at),
        "reason": session.discrepancy_reason,
        "note": session.validation_note,
        "printed_at": moment(timezone.now()),
        "labels": {kind.value: label for kind, label in LABELS.items()},
        "counts": [_count(count, totals) for count in session.counts.order_by("currency")],
        "other_methods": [
            {**row, "total": str(row["total"])} for row in cash.other_methods(session)
        ],
        "movements": [
            {
                "at": moment(move.created_at, "%d/%m %H:%M"),
                "label": LINES[move.kind],
                "number": move.payment.number if move.payment_id else "",
                "detail": " · ".join(v for v in (move.reason, move.reference) if v),
                "amount": str(move.amount),
                "currency": move.currency,
            }
            for move in session.movements.select_related("payment").order_by("created_at")
        ],
    }
    letterhead = documents.letterhead(hotel, documents.CASH_REPORT, fallback=("color",))
    day = timezone.localtime(session.closed_at, zone).date().isoformat()
    return {
        "name": f"caisse-{session.register.code}-{day}.pdf",
        "content": content,
        "pdf": pdf.render_cash_report(content, letterhead),
    }

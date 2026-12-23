"""Rapprochement des virements, chèques et paiements mobiles avec les relevés (6.5, L7).

Le relevé s'importe en fichier CSV (spécifications 16.2 : « import de fichier d'abord,
connecteur plus tard »). Chaque ligne est pointée contre un encaissement : automatiquement
quand la référence et le montant concordent, à la main sinon. Un montant différent reste
pointé avec son écart, signalé (EF-SOC-11).
"""

import csv
import datetime
import io
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import BankStatement, Payment, PaymentMethod, StatementLine

Status = StatementLine.Status
RECONCILED_KINDS = (
    PaymentMethod.Kind.TRANSFER,
    PaymentMethod.Kind.CHEQUE,
    PaymentMethod.Kind.MOBILE_MONEY,
    PaymentMethod.Kind.CARD,
)
MAX_BYTES = 2 * 1024 * 1024
MAX_LINES = 5000
HEADERS = {
    "date": ("date", "date_operation", "date valeur", "date_valeur"),
    "amount": ("montant", "amount", "credit", "crédit"),
    "reference": ("reference", "référence", "ref", "transaction"),
    "label": ("libelle", "libellé", "label", "description"),
}


def _decimal(raw: str) -> Decimal:
    text = (raw or "").replace("\u00a0", "").replace(" ", "")
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    elif "," in text:
        text = text.replace(",", "")  # 1,234.50
    try:
        return Decimal(text)
    except InvalidOperation as error:
        raise ValueError(raw) from error


def _date(raw: str) -> datetime.date:
    raw = (raw or "").strip()
    for pattern in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise ValueError(raw)


def parse(content: bytes) -> list[dict]:
    """Lignes d'un CSV avec en-tête : date, montant, référence, libellé (`;` ou `,`)."""
    if len(content) > MAX_BYTES:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code="RELEVE_INVALIDE")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0] if text else "", delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = list(reader)
    if not rows:
        raise Refused("Le relevé est vide.", code="RELEVE_INVALIDE")
    header = [h.strip().lower() for h in rows[0]]
    columns = {}
    for name, aliases in HEADERS.items():
        found = next((i for i, h in enumerate(header) if h in aliases), None)
        if found is not None:
            columns[name] = found
    if "date" not in columns or "amount" not in columns:
        raise Refused(
            "Colonnes attendues : date ; montant ; référence ; libellé.", code="RELEVE_INVALIDE"
        )
    lines = []
    for number, row in enumerate(rows[1 : MAX_LINES + 1], start=2):
        if not any(cell.strip() for cell in row):
            continue

        def cell(name, row=row):
            index = columns.get(name)
            return row[index].strip() if index is not None and index < len(row) else ""

        try:
            lines.append(
                {
                    "date": _date(cell("date")),
                    "amount": _decimal(cell("amount")),
                    "reference": cell("reference")[:200],
                    "label": cell("label")[:300],
                }
            )
        except ValueError as error:
            raise Refused(
                f"Ligne {number} illisible : « {error} ».", code="RELEVE_INVALIDE"
            ) from None
    return lines


def _candidates(method):
    return Payment.objects.filter(method=method, statement_lines__isnull=True).exclude(
        status=Payment.Status.REVERSED
    )


def _point(line, payment, *, user_id=None) -> None:
    line.payment = payment
    line.difference = line.amount - payment.collected
    line.status = Status.MATCHED if line.difference == 0 else Status.GAP
    if line.difference == 0:
        line.difference = None
    line.matched_by_id = user_id
    line.matched_at = timezone.now()
    line.save()


def import_statement(*, establishment_id, method_id, name, content, user_id=None) -> BankStatement:
    """Importe le relevé et pointe ce qui concorde : même référence et même montant."""
    method = PaymentMethod.objects.filter(pk=method_id, establishment_id=establishment_id).first()
    if method is None:
        raise Refused("Moyen de paiement inconnu.", code="MOYEN_INCONNU")
    if method.kind not in RECONCILED_KINDS:
        raise Refused(
            "Seuls les virements, chèques, cartes et paiements mobiles se rapprochent.",
            code="RAPPROCHEMENT_IMPOSSIBLE",
        )
    parsed = parse(content)
    with transaction.atomic():
        statement = BankStatement.objects.create(
            establishment_id=establishment_id,
            method=method,
            name=(name or "Relevé")[:200],
            currency=method.currency,
        )
        free = list(_candidates(method).select_for_update(of=("self",)))
        by_reference = {}
        for payment in free:
            if payment.reference:
                by_reference.setdefault(payment.reference.strip().lower(), []).append(payment)
        matched = 0
        for position, row in enumerate(parsed, start=1):
            line = StatementLine.objects.create(statement=statement, position=position, **row)
            options = (
                by_reference.get(row["reference"].strip().lower(), []) if row["reference"] else []
            )
            exact = next((p for p in options if p.collected == row["amount"]), None)
            if exact is not None:
                _point(line, exact, user_id=user_id)
                options.remove(exact)
                matched += 1
        audit.record(
            "reconciliation.import",
            statement,
            after={"method": method.code, "lines": len(parsed), "matched": matched},
        )
    return statement


def match(line_id, payment_id, *, user_id) -> StatementLine:
    """Pointage manuel ; un montant différent est pointé en écart, visible."""
    with transaction.atomic():
        line = StatementLine.objects.select_for_update().select_related("statement").get(pk=line_id)
        if line.payment_id:
            raise Refused("Cette ligne est déjà pointée.", code="DEJA_POINTE")
        payment = _candidates(line.statement.method).filter(pk=payment_id).first()
        if payment is None:
            raise Refused(
                "Encaissement introuvable, déjà pointé ou d'un autre moyen.",
                code="RAPPROCHEMENT_IMPOSSIBLE",
            )
        try:
            with transaction.atomic():
                _point(line, payment, user_id=user_id)
        except IntegrityError:
            raise Refused("Cet encaissement est déjà pointé.", code="DEJA_POINTE") from None
        audit.record(
            "reconciliation.match",
            line,
            after={
                "payment": payment.number,
                "status": line.status,
                "difference": str(line.difference) if line.difference is not None else None,
            },
        )
    return line


def unmatch(line_id, *, user_id) -> StatementLine:
    with transaction.atomic():
        line = StatementLine.objects.select_for_update().get(pk=line_id)
        if not line.payment_id:
            raise Refused("Cette ligne n'est pas pointée.", code="NON_POINTE")
        before = {"payment": str(line.payment_id), "status": line.status}
        line.payment = None
        line.difference = None
        line.status = Status.OPEN
        line.matched_by_id = user_id
        line.matched_at = timezone.now()
        line.save()
        audit.record("reconciliation.unmatch", line, before=before, after={"status": Status.OPEN})
    return line


def suggestions(line) -> list:
    """Encaissements non pointés du même moyen, du plus proche en montant puis en date."""
    rows = list(_candidates(line.statement.method).order_by("-received_at")[:200])
    return sorted(
        rows,
        key=lambda p: (
            abs(p.collected - line.amount),
            abs((timezone.localdate(p.received_at) - line.date).days),
        ),
    )[:10]


def unmatched_payments(method_id):
    return _candidates(PaymentMethod.objects.get(pk=method_id)).order_by("received_at")

"""Empreintes des écritures validées (décision C5).

L'empreinte d'une écriture couvre son en-tête, ses lignes, ses justificatifs et l'empreinte de
la précédente. La chaîne se tient par journal et par exercice, dans l'ordre des numéros.
"""

import datetime
import hashlib
import json

from ..models import Entry


def _date(value):
    return value and value.isoformat()


def _amount(value, digits=4):
    return None if value is None else f"{value:.{digits}f}"


def _id(value):
    return value and str(value)


def digest(entry, lines, files) -> str:
    content = {
        "ledger": _id(entry.ledger_id),
        "journal": _id(entry.journal_id),
        "year": _id(entry.year_id),
        "period": _id(entry.period_id),
        "number": entry.number,
        "entry_date": _date(entry.entry_date),
        "document_date": _date(entry.document_date),
        "document_number": entry.document_number,
        "label": entry.label,
        "origin": entry.origin,
        "source": _id(entry.source_id),
        "reason": entry.reason,
        "reverses_on": _date(entry.reverses_on),
        "created_by": _id(entry.created_by_id),
        "validated_by": _id(entry.validated_by_id),
        "validated_at": entry.validated_at.astimezone(datetime.UTC).isoformat(),
        "lines": [
            [
                line.position,
                _id(line.account_id),
                _id(line.third_party_id),
                _id(line.establishment_id),
                _id(line.department_id),
                line.label,
                _amount(line.debit),
                _amount(line.credit),
                line.currency,
                _amount(line.original_amount),
                _amount(line.rate, 10),
                _date(line.rate_date),
                _date(line.due_on),
            ]
            for line in lines
        ],
        "files": sorted(row.file.sha256 for row in files),
        "previous": entry.previous_hash,
    }
    if entry.is_late:  # Ajouté après les premières empreintes, qui restent valables.
        content["late"] = True
    if entry.work:
        content["work"] = entry.work
    if any(line.piece_id for line in lines):
        content["pieces"] = [_id(line.piece_id) for line in lines]
    if taxes := [
        [line.position, tax.code, _amount(tax.rate), _amount(tax.base), _amount(tax.amount)]
        for line in lines
        for tax in line.taxes.all()
    ]:
        content["taxes"] = sorted(taxes, key=str)
    text = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def last(journal_id, year_id) -> tuple[int, str]:
    """Dernier numéro de la série, et son empreinte. Le dossier doit être verrouillé."""
    found = (
        Entry.objects.filter(journal_id=journal_id, year_id=year_id, number__isnull=False)
        .order_by("-number")
        .values_list("number", "hash")
        .first()
    )
    return found or (0, "")


def broken(entries) -> list[Entry]:
    """Écritures validées dont le contenu, le numéro ou le lien avec la précédente a changé."""
    rows = (
        entries.filter(status__in=Entry.BOOKED)
        .select_related("journal", "year")
        .prefetch_related("lines__taxes", "files__file")
        .order_by("journal_id", "year_id", "number")
    )
    found, previous = [], None
    for entry in rows.iterator(chunk_size=500):
        series = (entry.journal_id, entry.year_id)
        if previous and previous[0] == series and previous[1] == entry.number - 1:
            expected = previous[2]
        elif entry.number == 1:
            expected = ""
        else:  # Début d'une sélection, ou trou dans la série : la précédente fait foi.
            before = Entry.objects.filter(
                journal_id=entry.journal_id, year_id=entry.year_id, number=entry.number - 1
            ).first()
            expected = before.hash if before else None
        lines = sorted(entry.lines.all(), key=lambda line: line.position)
        if entry.previous_hash != expected or entry.hash != digest(entry, lines, entry.files.all()):
            found.append(entry)
        previous = (series, entry.number, entry.hash)
    return found


def name(entry) -> str:
    """Référence lisible : journal, année et numéro."""
    if entry.number is None:
        return f"{entry.journal.code}-B{entry.provisional_number}"
    return f"{entry.journal.code}-{entry.year.ends_on.year}-{entry.number:06d}"

"""Lecture d'un relevé CSV : chaque banque et chaque opérateur a ses colonnes (9.2).

Le modèle de colonnes est choisi une fois, puis gardé avec le compte. Rien n'est deviné en silence :
une ligne illisible arrête l'import, avec son rang.
"""

import datetime
from decimal import Decimal

from apps.core.errors_identity import Refused
from apps.core.services import csv_files

ZERO = Decimal(0)
MAX_BYTES, MAX_LINES, MAX_HEAD, SAMPLE = 2 * 1024 * 1024, 5000, 30, 5
# Titres reconnus, pour proposer les colonnes au premier relevé d'un compte.
TITLES = {
    "date": (
        "date", "date opération", "date operation", "date_operation", "date de l'opération",
        "date comptable", "completion time", "transaction date",
    ),
    "amount": ("montant", "amount", "montant net"),
    "debit": ("débit", "debit", "withdrawn", "sortie", "retrait"),
    "credit": ("crédit", "credit", "paid in", "entrée", "entree", "versement"),
    "fee": ("frais", "commission", "fee", "fees", "charges"),
    "balance": ("solde", "balance"),
    "reference": (
        "référence", "reference", "réf", "ref", "receipt no.", "transaction id", "transaction",
        "n° opération", "numéro",
    ),
    "label": ("libellé", "libelle", "label", "description", "details", "détails", "motif"),
}  # fmt: skip
FIELDS = tuple(TITLES)
DAY_FIRST = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%Y/%m/%d")
MONTH_FIRST = ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y", "%Y-%m-%d", "%Y/%m/%d")


def _refuse(text):
    raise Refused(text, code="RELEVE_INVALIDE")


def _rows(content, header=0):
    if len(content) > MAX_BYTES:
        _refuse("Fichier trop volumineux (2 Mo au plus).")
    if b"\0" in content:
        _refuse("Ce fichier n'est pas un CSV : exportez le relevé au format CSV.")
    rows = csv_files.rows(content, header)
    if not any(any(cell.strip() for cell in row) for row in rows):
        _refuse("Le relevé est vide.")
    return rows


def preview(content, header_row=None) -> dict:
    """Titres, premières lignes et colonnes reconnues, avant l'import."""
    if header_row is None:
        header_row = 1
        for rank in range(MAX_HEAD):
            rows = _rows(content, rank)
            if rank >= len(rows):
                break
            found = csv_files.columns(rows[rank], TITLES)
            if "date" in found and found.keys() & {"amount", "debit", "credit"}:
                header_row = rank + 1
                break
    rows = _rows(content, header_row - 1)
    if header_row > len(rows):
        _refuse(f"Ce fichier n'a pas de ligne {header_row}.")
    header = [title.strip() for title in rows[header_row - 1]]
    found = csv_files.columns(header, TITLES)
    if {"debit", "credit"} <= found.keys():
        found.pop("amount", None)
    return {
        "header_row": header_row,
        "header": [title for title in header if title],
        "sample": [row for row in rows[header_row : header_row + SAMPLE] if any(row)],
        "columns": {name: header[rank] for name, rank in found.items()},
    }


def checked(template) -> dict:
    """Le modèle tel qu'il sera gardé."""
    columns = {name: title for name, title in template["columns"].items() if title}
    if "date" not in columns or not columns.keys() & {"amount", "debit", "credit"}:
        _refuse("Indiquez la colonne de la date, et celle du montant ou du débit et du crédit.")
    if "amount" in columns and columns.keys() & {"debit", "credit"}:
        _refuse("Choisissez le montant, ou le débit et le crédit, mais pas les deux.")
    return {
        "columns": columns,
        "header_row": template.get("header_row") or 1,
        "month_first": bool(template.get("month_first")),
    }


def _date(raw, patterns) -> datetime.date:
    raw = raw.strip().replace("T", " ").split(" ")[0]
    for pattern in patterns:
        try:
            return datetime.datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise ValueError(raw)


def _amount(cell) -> Decimal:
    """Positif : entré sur le compte. Une sortie s'écrit au débit, avec ou sans signe."""
    if raw := cell("amount"):
        return csv_files.decimal(raw)
    debit, credit = cell("debit"), cell("credit")
    return (csv_files.decimal(credit) if credit else ZERO) - (
        abs(csv_files.decimal(debit)) if debit else ZERO
    )


def parse(content, template) -> tuple[list[dict], Decimal | None, Decimal | None]:
    """(lignes, solde de départ, solde final) ; les soldes quand le relevé en a la colonne."""
    first = template["header_row"] - 1
    rows = _rows(content, first)
    if first >= len(rows):
        _refuse(f"Ce fichier n'a pas de ligne {first + 1}.")
    titles = {title.strip(): rank for rank, title in reversed(list(enumerate(rows[first])))}
    columns = template["columns"]
    if missing := sorted(title for title in columns.values() if title not in titles):
        _refuse(f"Colonne introuvable dans ce fichier : {', '.join(missing)}.")
    patterns = MONTH_FIRST if template["month_first"] else DAY_FIRST
    body = rows[first + 1 :]
    if len(body) > MAX_LINES:
        _refuse(f"{MAX_LINES} lignes au plus par relevé : découpez la période.")
    found = []
    for number, row in enumerate(body, start=first + 2):
        if not any(cell.strip() for cell in row):
            continue

        def cell(name, row=row):
            rank = titles.get(columns.get(name))
            return row[rank].strip() if rank is not None and rank < len(row) else ""

        try:
            day, amount = _date(cell("date"), patterns), _amount(cell)
            fee = abs(csv_files.decimal(cell("fee"))) if cell("fee") else ZERO
            balance = csv_files.decimal(cell("balance")) if cell("balance") else None
        except ValueError as error:
            _refuse(f"Ligne {number} illisible : « {error} ».")
        texts = {"reference": cell("reference")[:200], "label": cell("label")[:300]}
        parts = [{"date": day, "amount": amount, **texts}] if amount else []
        if fee:
            # L'opérateur prend ses frais sur la même ligne : une opération à part, à compter.
            label = f"Frais · {texts['label'] or texts['reference']}"[:300]
            parts.append({"date": day, "amount": -fee, **texts, "label": label})
        found.append((parts, amount - fee, balance))
    lines = [line for parts, _, _ in found for line in parts]
    if not lines:
        _refuse("Ce relevé n'a aucune opération.")
    if lines[0]["date"] > lines[-1]["date"]:  # La plus récente d'abord.
        found.reverse()
        lines = [line for parts, _, _ in found for line in parts]
    opening = closing = None
    if found[0][2] is not None and found[-1][2] is not None:
        opening, closing = found[0][2] - found[0][1], found[-1][2]
    return lines, opening, closing

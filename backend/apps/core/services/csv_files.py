"""Fichiers CSV : lecture de ceux des utilisateurs, écriture des exports des modules."""

import csv
import io
from decimal import Decimal


def rows(content: bytes) -> list[list[str]]:
    """Toutes les lignes, en-tête compris ; UTF-8 ou latin-1, « ; », « , » ou tabulation."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0] if text else "", delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel
    return list(csv.reader(io.StringIO(text), dialect))


def columns(header, names: dict) -> dict[str, int]:
    """{champ: rang} d'après les titres acceptés de chaque champ, majuscules ou non."""
    titles = [title.strip().lower() for title in header]
    found = {}
    for name, accepted in names.items():
        rank = next((i for i, title in enumerate(titles) if title in accepted), None)
        if rank is not None:
            found[name] = rank
    return found


def _safe(value):
    """Un texte saisi ne devient jamais une formule dans un tableur."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return "" if value is None else value


def build(header, lines) -> bytes:
    """Export lisible par un tableur français : « ; », virgule décimale et UTF-8 annoncé."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(header)
    for line in lines:
        writer.writerow(
            [
                f"{cell:f}".replace(".", ",") if isinstance(cell, Decimal) else _safe(cell)
                for cell in line
            ]
        )
    return buffer.getvalue().encode("utf-8-sig")

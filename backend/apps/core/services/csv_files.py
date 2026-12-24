"""Fichiers CSV : lecture de ceux des utilisateurs, écriture des exports des modules."""

import csv
import datetime
import io
from decimal import Decimal, InvalidOperation


def rows(content: bytes, header: int = 0) -> list[list[str]]:
    """Toutes les lignes, en-tête compris ; UTF-8 ou latin-1, « ; », « , » ou tabulation.
    `header` : rang des titres, quand d'autres lignes les précèdent."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    try:
        found = text.splitlines()[header : header + 1]
        dialect = csv.Sniffer().sniff(found[0] if found else "", delimiters=";,\t")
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


def decimal(raw: str) -> Decimal:
    """Montant d'un tableur : « 1 234,50 », « 1.234,50 », « 1,234.50 » ; sinon ValueError.

    Quand les deux séparateurs sont là, le dernier est celui des décimales.
    """
    text = (raw or "").replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    if text.rfind(",") > text.rfind("."):
        if "." in text:
            text = text.replace(".", "")
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        found = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(raw) from error
    if not found.is_finite():
        raise ValueError(raw)
    return found


def date(raw: str) -> datetime.date:
    raw = (raw or "").strip()
    for pattern in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise ValueError(raw)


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

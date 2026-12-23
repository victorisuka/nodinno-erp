"""Lecture d'un fichier CSV reçu d'un utilisateur, commune aux imports des modules."""

import csv
import io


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

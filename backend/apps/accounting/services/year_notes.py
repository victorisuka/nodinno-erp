"""Notes annexes : tableaux calculés, et textes que le comptable rédige (section 13.1).

La numérotation est celle de Nodinno. Un montant ne se saisit jamais (RG-ETA-05) : seuls les textes
se rédigent, et ils se figent avec l'exercice.
"""

from dataclasses import dataclass

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import FiscalYear, YearNote
from . import common, matchings, reports
from .reports import ZERO

TEXT, MOVES, AMOUNTS, DUE = "texte", "mouvements", "montants", "echeances"
MAX_TEXT = 8000


@dataclass(frozen=True)
class Note:
    code: str
    label: str
    kind: str
    accounts: tuple[str, ...] = ()
    but: tuple[str, ...] = ()
    credit: bool = False  # Un solde créditeur se lit positif.


NOTES = (
    Note("regles", "Règles et méthodes comptables", TEXT),
    Note("faits", "Faits marquants de l'exercice", TEXT),
    Note("immobilisations", "Immobilisations, valeur brute", MOVES, ("2",), ("28", "29")),
    Note("amortissements", "Amortissements", MOVES, ("28",), credit=True),
    Note("depreciations", "Dépréciations", MOVES, ("29", "39", "49", "59"), credit=True),
    Note("stocks", "Stocks", MOVES, ("3",), ("39",)),
    Note("creances", "Créances sur les clients, par échéance", DUE),
    Note("dettes", "Dettes envers les fournisseurs, par échéance", DUE),
    Note("tresorerie", "Trésorerie", AMOUNTS, ("5",), ("59",)),
    Note("capitaux", "Capitaux propres et ressources assimilées", MOVES,
         ("10", "11", "12", "13", "14", "15"), credit=True),
    Note("emprunts", "Emprunts, dettes financières et provisions", MOVES,
         ("16", "17", "19"), credit=True),
    Note("ventes", "Chiffre d'affaires", AMOUNTS, ("70",), credit=True),
    Note("autres_produits", "Autres produits", AMOUNTS,
         ("71", "72", "73", "75", "77", "78", "79"), credit=True),
    Note("achats", "Achats et variations de stocks", AMOUNTS, ("60",)),
    Note("services", "Transports et services extérieurs", AMOUNTS, ("61", "62", "63")),
    Note("impots", "Impôts et taxes", AMOUNTS, ("64",)),
    Note("autres_charges", "Autres charges", AMOUNTS, ("65",)),
    Note("personnel", "Charges de personnel", AMOUNTS, ("66",)),
    Note("effectif", "Effectif et engagements envers le personnel", TEXT),
    Note("financier", "Charges financières", AMOUNTS, ("67",)),
    Note("dotations", "Dotations", AMOUNTS, ("68", "69")),
    Note("hors_activites", "Charges et produits hors activités ordinaires", AMOUNTS,
         ("81", "82", "83", "84", "85", "86", "88"), credit=True),
    Note("engagements", "Engagements hors bilan", TEXT),
    Note("corrections", "Corrections d'erreurs d'exercices antérieurs", TEXT),
    Note("evenements", "Événements postérieurs à la clôture", TEXT),
)  # fmt: skip
CODES = {note.code: note for note in NOTES}


def _rows(note, found) -> list[dict]:
    sign = -1 if note.credit else 1
    rows = []
    for row in found:
        number = row["number"]
        if not number.startswith(note.accounts) or (note.but and number.startswith(note.but)):
            continue
        rose, fell = (row["credit"], row["debit"]) if note.credit else (row["debit"], row["credit"])
        rows.append(
            {
                "number": number,
                "label": row["label"],
                "opening": sign * (row["opening_debit"] - row["opening_credit"]),
                "rose": rose,
                "fell": fell,
                "closing": sign * (row["closing_debit"] - row["closing_credit"]),
            }
        )
    return rows


def _table(note, now, before) -> tuple[list[str], list[dict]]:
    """(titres des colonnes, lignes et total)."""
    if note.kind == MOVES:
        keys, head = (
            ("opening", "rose", "fell", "closing"),
            ["Ouverture", "Augmentations", "Diminutions", "Clôture"],
        )
        rows = [
            {"number": row["number"], "label": row["label"], "amounts": [row[key] for key in keys]}
            for row in _rows(note, now)
        ]
    else:
        old = {row["number"]: row["closing"] for row in _rows(note, before or ())}
        new = _rows(note, now)
        names = {row["number"]: row["label"] for row in (*_rows(note, before or ()), *new)}
        amounts = {row["number"]: row["closing"] for row in new}
        head = ["Exercice", "Exercice précédent"]
        rows = [
            {
                "number": number,
                "label": names[number],
                "amounts": [
                    amounts.get(number, ZERO),
                    None if before is None else old.get(number, ZERO),
                ],
            }
            for number in sorted(names)
        ]
    return head, [row for row in rows if any(row["amounts"])]


def _due(ledger, year, sites, code) -> tuple[list[str], list[dict]]:
    side = matchings.CUSTOMERS if code == "creances" else matchings.SUPPLIERS
    totals = matchings.aging(ledger, side, on=year.ends_on, sites=sites)["totals"]
    names = {
        "not_due": "Non échu",
        "days_30": "Échu depuis 1 à 30 jours",
        "days_60": "Échu depuis 31 à 60 jours",
        "days_90": "Échu depuis 61 à 90 jours",
        "older": "Échu depuis plus de 90 jours",
        "unallocated": "Règlements et avoirs à rapprocher",
    }
    rows = [
        {"number": "", "label": label, "amounts": [totals[key]]}
        for key, label in names.items()
        if totals[key]
    ]
    return ["Montant"], rows


def compute(ledger, year, sites) -> list[dict]:
    options = {"sites": sites}
    now = reports.balance(ledger, start=year.starts_on, end=year.ends_on, **options)["rows"]
    last = FiscalYear.objects.filter(ledger=ledger, ends_on__lt=year.starts_on)
    last = last.order_by("-ends_on").first()
    before = last and reports.balance(ledger, start=last.starts_on, end=last.ends_on, **options)
    texts = dict(YearNote.objects.filter(year=year).values_list("code", "text"))
    found = []
    for rank, note in enumerate(NOTES, start=1):
        head, rows, total = [], [], []
        if note.kind == DUE:
            head, rows = _due(ledger, year, sites, note.code)
        elif note.kind != TEXT:
            head, rows = _table(note, now, before and before["rows"])
        for column in zip(*(row["amounts"] for row in rows), strict=True):
            total.append(None if None in column else sum(column, ZERO))
        found.append(
            {
                "number": rank,
                "code": note.code,
                "label": note.label,
                "kind": note.kind,
                "text": texts.get(note.code, ""),
                "head": head,
                "rows": rows,
                "total": total,
            }
        )
    return found


def write(ledger_id, year_id, code, text) -> None:
    if code not in CODES:
        raise Refused("Note inconnue.", code="NOTE_INCONNUE")
    text = text.strip()
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = FiscalYear.objects.get(pk=year_id, ledger=ledger)
        if year.status == FiscalYear.Status.CLOSED:
            raise Refused("Cet exercice est clôturé.", code="EXERCICE_CLOTURE")
        row = YearNote.objects.filter(year=year, code=code).first()
        before = row.text if row else ""
        if not text:
            if row:
                row.delete()
        else:
            row = row or YearNote(year=year, code=code)
            row.text = text
            row.save()
        audit.record(
            "fiscal_year.note",
            year,
            before={"note": code, "text": before[:500]},
            after={"note": code, "text": text[:500]},
        )
        common.changed()


def missing(year) -> list[str]:
    """Textes attendus et pas encore rédigés."""
    written = set(YearNote.objects.filter(year=year).values_list("code", flat=True))
    return [note.label for note in NOTES if note.kind == TEXT and note.code not in written]

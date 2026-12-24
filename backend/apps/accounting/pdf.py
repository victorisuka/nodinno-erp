"""Livres et états en PDF (13.1, article 67) : identifiés, datés, pages numérotées.

Un grand livre compte des milliers de lignes : elles sont tracées directement, sans la mise en
page de ReportLab, bien plus lente.
"""

import io
import textwrap
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import getFont
from reportlab.pdfgen.canvas import Canvas

MARGIN, ROW = 12 * mm, 4.2 * mm
PLAIN, BOLD, SIZE = "Helvetica", "Helvetica-Bold", 7.5
INK, PALE = colors.HexColor("#1f2937"), colors.HexColor("#eef2f5")


def figure(value, *, zero=False) -> str:
    """« 1 234,50 » ; un zéro reste vide, sauf pour un solde (`zero`)."""
    if value is None or value == "" or not ((value := Decimal(value)) or zero):
        return ""
    whole, _, cents = f"{value:,f}".partition(".")
    return whole.replace(",", "\u00a0") + (f",{cents}" if cents else "")


def _width(text, font) -> float:
    """Largeur en points : lue dans la table de la police, bien plus vite que `stringWidth`."""
    widths = getFont(font).widths
    return sum(widths[byte] for byte in text.encode("cp1252", "replace")) * SIZE / 1000


def _cut(text, width, font) -> str:
    # Hors de cette table de caractères, les polices intégrées ne savent rien écrire.
    text = str(text).encode("cp1252", "replace").decode("cp1252")
    if _width(text, font) <= width:
        return text
    while text and _width(f"{text}…", font) > width:
        text = text[: max(0, len(text) - 1 - len(text) // 12)]
    return f"{text}…"


class Book:
    """Un document fait de tableaux ; chaque page répète le titre et les colonnes."""

    def __init__(self, title, *, company, lines, foot, wide=False, word=""):
        self.buffer = io.BytesIO()
        self.size = landscape(A4) if wide else A4
        self.canvas = Canvas(self.buffer, pagesize=self.size)
        self.canvas.setTitle(title)
        self.title, self.company, self.lines = title, company, lines
        self.foot, self.word = foot, word
        self.columns, self.page, self.y = (), 0, 0
        self._start()

    def _start(self):
        canvas, (width, height) = self.canvas, self.size
        self.page += 1
        if self.word:
            canvas.saveState()
            canvas.setFont(BOLD, 64)
            canvas.setFillColor(colors.Color(0.7, 0.1, 0.1, alpha=0.1))
            canvas.translate(width / 2, height / 2)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, self.word)
            canvas.restoreState()
        canvas.setFillColor(INK)
        y = height - MARGIN
        canvas.setFont(BOLD, 12)
        canvas.drawString(MARGIN, y - 8, self.title)
        canvas.setFont(BOLD, 9)
        canvas.drawRightString(width - MARGIN, y - 8, _cut(self.company, width / 2, BOLD))
        canvas.setFont(PLAIN, SIZE)
        y -= 20
        for line in self.lines:
            canvas.drawString(MARGIN, y, _cut(line, width - 2 * MARGIN, PLAIN))
            y -= 10
        canvas.drawString(MARGIN, 7 * mm, _cut(self.foot, width - 60 * mm, PLAIN))
        canvas.drawRightString(width - MARGIN, 7 * mm, f"Page {self.page}")
        self.y = y - 4
        self._head()

    def turn(self):
        """Page neuve, sans tableau en cours."""
        self.columns = ()
        self.canvas.showPage()
        self._start()

    def _head(self):
        if self.columns:
            self.row([name for name, *_ in self.columns], bold=True, shade=True)

    def table(self, *columns):
        """(titre, largeur en mm, vrai pour un nombre) ; mis à l'échelle de la page."""
        room = self.size[0] - 2 * MARGIN
        scale = room / sum(width for _, width, _ in columns)
        self.columns = [(name, width * scale, right) for name, width, right in columns]
        if self.y < 40 * mm:
            self.canvas.showPage()
            self._start()
        else:
            self.y -= 4
            self._head()

    def row(self, cells, *, bold=False, shade=False, indent=0):
        if self.y < 16 * mm:
            self.canvas.showPage()
            self._start()
        canvas, font = self.canvas, BOLD if bold else PLAIN
        if shade:
            canvas.setFillColor(PALE)
            canvas.rect(MARGIN, self.y - ROW, self.size[0] - 2 * MARGIN, ROW, stroke=0, fill=1)
            canvas.setFillColor(INK)
        canvas.setFont(font, SIZE)
        x, base = MARGIN, self.y - ROW + 3.4
        for rank, ((_, width, right), cell) in enumerate(zip(self.columns, cells, strict=True)):
            if cell not in (None, ""):
                shift = indent if rank == 1 else 0
                text = _cut(cell, width - 4 - shift, font)
                if right:
                    canvas.drawString(x + width - 2 - _width(text, font), base, text)
                else:
                    canvas.drawString(x + 2 + shift, base, text)
            x += width
        self.y -= ROW

    def heading(self, text):
        """Titre d'un groupe, sur toute la largeur."""
        if self.y < 22 * mm:  # Pas seul en bas d'une page.
            self.canvas.showPage()
            self._start()
        self.y -= 3
        self.canvas.setFont(BOLD, SIZE + 1)
        room = self.size[0] - 2 * MARGIN
        self.canvas.drawString(MARGIN + 2, self.y - ROW + 3.4, _cut(text, room, BOLD))
        self.y -= ROW

    def text(self, *lines):
        for line in lines:
            if self.y < 20 * mm:
                self.canvas.showPage()
                self._start()
            self.canvas.setFont(PLAIN, 9)
            self.canvas.drawString(MARGIN, self.y - 12, _cut(line, 400 * mm, PLAIN))
            self.y -= 14

    def done(self) -> bytes:
        self.canvas.save()
        return self.buffer.getvalue()


def journal(book: Book, rows) -> bytes:
    """Livre-journal : par journal, dans l'ordre des numéros. `rows` : reports.journal_rows."""
    book.table(
        ("Numéro", 27, False), ("Date", 16, False), ("Pièce", 33, False), ("Compte", 15, False),
        ("Intitulé", 40, False), ("Tiers", 32, False), ("Libellé", 48, False),
        ("Débit", 24, True), ("Crédit", 24, True),
    )  # fmt: skip
    code, total, whole = None, [Decimal(0)] * 2, [Decimal(0)] * 2

    def close():
        if code is not None:
            book.row(["", "", "", "", "", "", f"Total {code}", *map(figure, total)], bold=True)

    for cells in rows:
        if cells[0] != code:
            close()
            code, total = cells[0], [Decimal(0)] * 2
            book.heading(f"Journal {code}")
        amounts = cells[12:14]
        total = [a + b for a, b in zip(total, amounts, strict=True)]
        whole = [a + b for a, b in zip(whole, amounts, strict=True)]
        book.row(
            [
                cells[1],
                cells[2],
                cells[4],
                cells[5],
                cells[6],
                cells[8],
                cells[11],
                *map(figure, amounts),
            ]
        )
    close()
    book.row(["", "", "", "", "", "", "Total", *map(figure, whole)], bold=True, shade=True)
    return book.done()


def ledger(book: Book, rows) -> bytes:
    """Grand livre : par compte, avec le solde après chaque ligne (reports.ledger_rows)."""
    book.table(
        ("Date", 16, False), ("Numéro", 27, False), ("Pièce", 33, False), ("Tiers", 38, False),
        ("Libellé", 62, False), ("Débit", 25, True), ("Crédit", 25, True), ("Solde", 27, True),
    )  # fmt: skip
    number = None
    for cells in rows:
        if cells[0] != number:
            number = cells[0]
            book.heading(f"{number} {cells[1]}")
        book.row(
            [
                cells[2],
                *(cells[i] for i in (4, 5, 7, 10)),
                *map(figure, cells[11:13]),
                figure(cells[13], zero=True),
            ]
        )
    return book.done()


def balance(book: Book, rows) -> bytes:
    """Balance générale, avec ses totaux (reports.balance_rows)."""
    book.table(
        ("Compte", 18, False), ("Intitulé", 74, False), ("Ouverture débit", 29, True),
        ("Ouverture crédit", 29, True), ("Mouvements débit", 29, True),
        ("Mouvements crédit", 29, True), ("Solde débit", 29, True), ("Solde crédit", 29, True),
    )  # fmt: skip
    totals = [Decimal(0)] * 6
    for cells in rows:
        totals = [a + b for a, b in zip(totals, cells[2:], strict=True)]
        book.row([*cells[:2], *map(figure, cells[2:])])
    book.row(["", "Total", *map(figure, totals)], bold=True, shade=True)
    return book.done()


def statements(book: Book, found: dict) -> bytes:
    """Bilan et compte de résultat, sur la page de la table de correspondance."""

    def rows(items, pick):
        for item in items:
            main = item["kind"] != "poste"
            grand = item["kind"] == "total_general"
            values = [figure(item[key]) for key in pick]
            book.row(
                [item["code"], item["label"], *values],
                bold=main,
                shade=grand,
                indent=0 if main else 8,
            )

    amounts = (("Montant", 32, True), ("Exercice précédent", 32, True))
    if found["assets"] is not None:
        book.heading("Bilan – Actif")
        book.table(
            ("Code", 12, False), ("Poste", 75, False), ("Brut", 27, True),
            ("Amort. et dépréc.", 27, True), ("Net", 27, True), ("Exercice précédent", 32, True),
        )  # fmt: skip
        rows(found["assets"], ("gross", "depreciation", "amount", "previous"))
        book.turn()
        book.heading("Bilan – Passif")
        book.table(("Code", 12, False), ("Poste", 124, False), *amounts)
        rows(found["liabilities"], ("amount", "previous"))
        book.turn()
    book.heading("Compte de résultat")
    book.table(("Code", 12, False), ("Poste", 124, False), *amounts)
    rows(found["income"], ("amount", "previous"))
    return book.done()


def inventory(book: Book, works, unit) -> None:
    """Résumé des travaux d'inventaire ; le bilan et le résultat suivent (livre d'inventaire)."""
    book.heading("Résumé de l'inventaire")
    book.table(
        ("Travail", 62, False), ("Réponse", 22, False), ("Écriture", 30, False),
        ("Motif ou libellé", 60, False), ("Montant", 27, True),
    )  # fmt: skip
    for work in works:
        book.row([work["label"], work["state"], "", work["reason"], ""], bold=True)
        for entry in work["entries"]:
            amount = figure(entry["total"].quantize(unit))
            book.row(["", "", entry["reference"], entry["label"], amount])
    book.turn()


def openings(book: Book, rows) -> bytes:
    """À-nouveaux : un solde par compte, une ligne par pièce ouverte d'un tiers."""
    book.table(
        ("Compte", 16, False), ("Intitulé ou tiers", 52, False), ("Établissement", 30, False),
        ("Pièce", 30, False), ("Échéance", 17, False), ("Débit", 27, True), ("Crédit", 27, True),
    )  # fmt: skip
    totals = [Decimal(0)] * 2
    for cells in rows:
        totals = [a + b for a, b in zip(totals, cells[8:10], strict=True)]
        book.row(
            [
                cells[0],
                cells[3] or cells[1],
                cells[4],
                cells[6],
                cells[7],
                *map(figure, cells[8:10]),
            ]
        )
    book.row(["", "Total", "", "", "", *map(figure, totals)], bold=True, shade=True)
    return book.done()


def _wrapped(text, size=105) -> list[str]:
    lines = []
    for part in text.splitlines():
        lines += textwrap.wrap(part, size) or [""]
    return lines


def annexes(book: Book, flows, notes) -> bytes:
    """Tableau des flux de trésorerie, puis notes annexes."""
    book.heading("Tableau des flux de trésorerie")
    book.table(
        ("Code", 12, False), ("Poste", 124, False), ("Montant", 32, True),
        ("Exercice précédent", 32, True),
    )  # fmt: skip
    for row in flows["rows"]:
        total = row["kind"] == "total"
        amounts = (figure(row[key], zero=total) for key in ("amount", "previous"))
        book.row([row["code"], row["label"], *amounts], bold=total, indent=0 if total else 8)
    book.turn()
    for note in notes:
        book.columns = ()
        book.heading(f"Note {note['number']} – {note['label']}")
        if note["rows"]:
            book.table(
                ("Compte", 18, False), ("Intitulé", 70, False),
                *((name, 28, True) for name in note["head"]),
            )  # fmt: skip
            for row in note["rows"]:
                book.row([row["number"], row["label"], *map(figure, row["amounts"])])
            book.row(["", "Total", *map(figure, note["total"])], bold=True, shade=True)
        if note["text"] or not note["rows"]:
            book.columns = ()
            empty = "Non renseigné." if note["kind"] == "texte" else "Néant."
            book.text(*(_wrapped(note["text"]) or [empty]))
        book.y -= 8
    return book.done()

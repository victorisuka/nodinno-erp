"""Classeur .xlsx à partir de listes, pour les exports des modules (décision 0040).

Le format est un ZIP de fichiers XML : l'écrire ici évite une dépendance. Les montants et les
dates sont de vrais nombres et de vraies dates ; un texte n'est jamais lu comme une formule.
"""

import datetime
import io
import re
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from xml.sax.saxutils import escape, quoteattr

from apps.core.errors_identity import Refused

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LIMIT = 20_000  # Lignes par feuille : au-delà, la requête web serait trop longue.
# Genre d'une colonne : rang de son format dans STYLES (0 : texte, 1 : en-tête).
TEXT, MONEY, NUMBER, DATE, MOMENT, PERCENT = 0, 2, 3, 4, 5, 6
EPOCH = datetime.datetime(1899, 12, 30)
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
RELATIONS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
FORBIDDEN = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
STYLES = f"""{HEAD}<styleSheet xmlns="{MAIN}">
<numFmts count="3"><numFmt numFmtId="164" formatCode="dd/mm/yyyy"/>
<numFmt numFmtId="165" formatCode="dd/mm/yyyy\\ hh:mm"/>
<numFmt numFmtId="166" formatCode="0.0%"/></numFmts>
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>
<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="2"><fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="7"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="166" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


@dataclass(frozen=True)
class Sheet:
    """Une feuille : `columns` [(titre, genre)], `rows` listes de valeurs dans le même ordre."""

    name: str
    columns: list
    rows: list


def limited(queryset) -> list:
    """Les lignes d'une requête, refusées au-delà du plafond plutôt que tronquées en silence."""
    rows = list(queryset[: LIMIT + 1])
    if len(rows) > LIMIT:
        raise Refused(
            f"Plus de {LIMIT} lignes : choisissez une période plus courte.",
            code="EXPORT_TROP_GRAND",
        )
    return rows


def _letter(index) -> str:
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _serial(value) -> str:
    """Jours depuis 1900, comme les tableurs les comptent."""
    if isinstance(value, datetime.datetime):
        gap = value.replace(tzinfo=None, microsecond=0) - EPOCH
        return f"{gap.days + gap.seconds / 86400:.8f}"
    return str((value - EPOCH.date()).days)


def _cell(reference, value, style) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, datetime.date):
        content = _serial(value)
    elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        content = f"{value:f}" if isinstance(value, Decimal) else str(value)
    else:
        text = escape(FORBIDDEN.sub("", str(value))[:32_000])
        return (
            f'<c r="{reference}" s="{style if style == 1 else 0}" t="inlineStr">'
            f'<is><t xml:space="preserve">{text}</t></is></c>'
        )
    return f'<c r="{reference}" s="{style}"><v>{content}</v></c>'


def _width(title, kind, rows, index) -> int:
    if kind == MOMENT:
        return 17
    longest = max((len(str(row[index] or "")) for row in rows[:200]), default=0)
    return min(max(len(title), longest, 11) + 2, 50)


def _sheet(sheet) -> str:
    last = f"{_letter(len(sheet.columns) - 1)}{len(sheet.rows) + 1}"
    widths = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{_width(title, kind, sheet.rows, i)}"'
        ' customWidth="1"/>'
        for i, (title, kind) in enumerate(sheet.columns)
    )
    header = "".join(_cell(f"{_letter(i)}1", t, 1) for i, (t, _) in enumerate(sheet.columns))
    parts = [f'<row r="1">{header}</row>']
    kinds = [(_letter(i), kind) for i, (_, kind) in enumerate(sheet.columns)]
    for number, row in enumerate(sheet.rows, 2):
        cells = (
            _cell(f"{letter}{number}", value, kind)
            for (letter, kind), value in zip(kinds, row, strict=True)
        )
        parts.append(f'<row r="{number}">{"".join(cells)}</row>')
    return (
        f'{HEAD}<worksheet xmlns="{MAIN}"><dimension ref="A1:{last}"/>'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2"'
        ' activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        f"<cols>{widths}</cols><sheetData>{''.join(parts)}</sheetData>"
        f'<autoFilter ref="A1:{last}"/></worksheet>'
    )


def build(sheets) -> bytes:
    """Le fichier .xlsx : en-têtes en gras et figés, filtres, largeurs ajustées."""
    ids = range(1, len(sheets) + 1)
    kind = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    files = {
        "[Content_Types].xml": f'{HEAD}<Types xmlns="{PACKAGE}/content-types">'
        '<Default Extension="rels"'
        ' ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{kind}.sheet.main+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{kind}.styles+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{kind}.worksheet+xml"/>'
            for i in ids
        )
        + "</Types>",
        "_rels/.rels": f'{HEAD}<Relationships xmlns="{PACKAGE}/relationships">'
        f'<Relationship Id="rId1" Type="{RELATIONS}/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>",
        "xl/workbook.xml": f'{HEAD}<workbook xmlns="{MAIN}" xmlns:r="{RELATIONS}"><sheets>'
        + "".join(
            f'<sheet name={quoteattr(sheet.name[:31])} sheetId="{i}" r:id="rId{i}"/>'
            for i, sheet in zip(ids, sheets, strict=True)
        )
        + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'{HEAD}<Relationships xmlns="{PACKAGE}/relationships">'
        + "".join(
            f'<Relationship Id="rId{i}" Type="{RELATIONS}/worksheet"'
            f' Target="worksheets/sheet{i}.xml"/>'
            for i in ids
        )
        + f'<Relationship Id="rId{len(sheets) + 1}" Type="{RELATIONS}/styles"'
        ' Target="styles.xml"/></Relationships>',
        "xl/styles.xml": STYLES,
        **{f"xl/worksheets/sheet{i}.xml": _sheet(s) for i, s in zip(ids, sheets, strict=True)},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return buffer.getvalue()

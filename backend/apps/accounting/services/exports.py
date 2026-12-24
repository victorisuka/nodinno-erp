"""Exports : livres en CSV et Excel, écritures pour un autre logiciel, dossier de révision (13.5).

Chaque fichier remis laisse une trace : période, empreinte et dernier numéro de chaque journal. Une
écriture validée ne change plus : ce qui a changé depuis, ce sont les numéros suivants.
"""

import csv
import hashlib
import io
import re
import zipfile
from decimal import Decimal

from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, csv_files, files, spreadsheet

from ..models import (
    AccountingExport,
    Entry,
    EntryFile,
    ExportTemplate,
    StatementTable,
    TaxReturn,
    TreasuryStatement,
)
from . import chain, common, editions, hotel_results, matchings, reports

CSV, XLSX, ZIP, PDF = "csv", "xlsx", "zip", "pdf"
MIMES = {CSV: "text/csv; charset=utf-8", XLSX: spreadsheet.MIME, ZIP: "application/zip"}
RESULT, REVIEW, ENTRIES = "resultat-hotel", "dossier-revision", "ecritures"
KINDS = (*reports.KINDS, ENTRIES, RESULT, REVIEW)
MAX_FILES = 150 * 1024 * 1024  # Justificatifs d'un dossier de révision, en clair.
TAKEN = "Un autre modèle porte déjà ce nom."
SECTIONS = {
    "exploite": "Services exploités",
    "non_reparti": "Charges non réparties",
    "apres_rbe": "Après le résultat brut d'exploitation",
    "": "Service à classer",
}
NATURES = {
    "produits": "Produits",
    "achats": "Achats consommés",
    "personnel": "Personnel",
    "autres": "Autres charges",
}
BELOW = {
    "dotations": "Amortissements et provisions",
    "financier": "Résultat financier",
    "hors_activites": "Hors activités ordinaires",
    "impots": "Participation et impôt sur le résultat",
}
TOTALS = {
    "income": "Produits des services exploités",
    "operated": "Résultat des services exploités",
    "shared": "Charges non réparties",
    "gross": "Résultat brut d'exploitation",
    "after": "Après le résultat brut d'exploitation",
    "below": "Comptes hors exploitation",
    "unsorted": "Services à classer",
    "net": "Résultat net de gestion",
}


# Trace d'un export.


def _range(start, end) -> Q:
    return Q(entry_date__range=(start, end), status__in=Entry.BOOKED)


def _marks(ledger, start, end) -> dict:
    """Dernier numéro validé de chaque journal et exercice, dans la période."""
    rows = Entry.objects.filter(_range(start, end), ledger=ledger).values("journal_id", "year_id")
    return {
        f"{row['journal_id']}|{row['year_id']}": row["last"]
        for row in rows.annotate(last=Max("number"))
    }


def keep(
    ledger, kind, form, content, *, start, end, site=None, template="", note=""
) -> AccountingExport:
    fingerprint = hashlib.sha256(content).hexdigest()
    with transaction.atomic():
        row = AccountingExport.objects.create(
            ledger=ledger,
            kind=kind,
            format=form,
            template=template,
            starts_on=start,
            ends_on=end,
            establishment_id=site,
            sha256=fingerprint,
            size=len(content),
            marks=_marks(ledger, start, end),
            note=note.strip()[:1000],
        )
        audit.record(
            "accounting_report.export",
            ledger,
            after={
                "kind": kind if form == CSV else f"{kind}-{form}",
                "template": template,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "establishment": str(site or ""),
                "sha256": fingerprint,
            },
        )
    return row


def later(row) -> int:
    """Écritures validées depuis cet export, dans sa période."""
    known = Q()
    for key, last in row.marks.items():
        journal, year = key.split("|")
        known |= Q(journal_id=journal, year_id=year, number__lte=last)
    rows = Entry.objects.filter(_range(row.starts_on, row.ends_on), ledger_id=row.ledger_id)
    if row.establishment_id:
        rows = rows.filter(lines__establishment_id=row.establishment_id).distinct()
    return (rows.exclude(known) if row.marks else rows).count()


# Modèles de colonnes.


def _amount(line):
    return line.debit - line.credit


def _letters(line) -> str:
    return " ".join(
        matchings.letters(part.matching.number)
        for part in line.parts.all()
        if part.matching.undone_at is None
    )


def _lettered(line):
    days = [part.matching.settled_on for part in line.parts.all() if not part.matching.undone_at]
    return max(days) if days else None


FIELDS = {
    "journal_code": lambda line: line.entry.journal.code,
    "journal_label": lambda line: line.entry.journal.label,
    "reference": lambda line: chain.name(line.entry),
    "number": lambda line: line.entry.number,
    "position": lambda line: line.position,
    "entry_date": lambda line: line.entry.entry_date,
    "document_date": lambda line: line.entry.document_date,
    "document_number": lambda line: line.entry.document_number,
    "validated_on": lambda line: line.entry.validated_at and line.entry.validated_at.date(),
    "account": lambda line: line.account.number,
    "account_label": lambda line: line.account.label,
    "party_code": lambda line: line.third_party.code if line.third_party else "",
    "party_name": lambda line: line.third_party.name if line.third_party else "",
    "party_or_account": lambda line: (
        line.third_party.code if line.third_party else line.account.number
    ),
    "label": lambda line: line.label or line.entry.label,
    "debit": lambda line: line.debit,
    "credit": lambda line: line.credit,
    "amount": _amount,
    "absolute": lambda line: abs(_amount(line)),
    "side": lambda line: "D" if line.debit else "C",
    "currency": lambda line: line.currency,
    "original_amount": lambda line: line.original_amount,
    "due_on": lambda line: line.due_on,
    "letters": _letters,
    "lettered_on": _lettered,
    "establishment": lambda line: line.establishment.name,
    "establishment_code": lambda line: line.establishment.code,
    "department_code": lambda line: line.department.code if line.department else "",
    "department": lambda line: line.department.label if line.department else "",
}
DELIMITERS = {
    ExportTemplate.Delimiter.SEMICOLON: ";",
    ExportTemplate.Delimiter.COMMA: ",",
    ExportTemplate.Delimiter.TAB: "\t",
    ExportTemplate.Delimiter.PIPE: "|",
}
DATES = {
    "JJ/MM/AAAA": "%d/%m/%Y",
    "AAAAMMJJ": "%Y%m%d",
    "JJMMAA": "%d%m%y",
    "AAAA-MM-JJ": "%Y-%m-%d",
}
# Point de départ : les dix-huit colonnes du fichier des écritures français, que beaucoup de
# logiciels savent lire. Le comptable l'adapte à celui qu'il utilise.
STARTER = (
    ("JournalCode", "journal_code"),
    ("JournalLib", "journal_label"),
    ("EcritureNum", "reference"),
    ("EcritureDate", "entry_date"),
    ("CompteNum", "account"),
    ("CompteLib", "account_label"),
    ("CompAuxNum", "party_code"),
    ("CompAuxLib", "party_name"),
    ("PieceRef", "document_number"),
    ("PieceDate", "document_date"),
    ("EcritureLib", "label"),
    ("Debit", "debit"),
    ("Credit", "credit"),
    ("EcritureLet", "letters"),
    ("DateLet", "lettered_on"),
    ("ValidDate", "validated_on"),
    ("Montantdevise", "original_amount"),
    ("Idevise", "currency"),
)


def starter() -> dict:
    return {
        "name": "18 colonnes",
        "columns": [{"title": title, "field": field} for title, field in STARTER],
        "delimiter": ExportTemplate.Delimiter.TAB,
        "decimal_comma": True,
        "date_format": ExportTemplate.DateFormat.COMPACT,
        "with_titles": True,
    }


def _template_fields(data) -> dict:
    found = {**data}
    if "name" in found:
        found["name"] = found["name"].strip()
    if "columns" in found:
        if not found["columns"]:
            raise Refused("Un modèle a au moins une colonne.", code="MODELE_INCOMPLET")
        found["columns"] = [
            {"title": column["title"].strip(), "field": column["field"]}
            for column in found["columns"]
        ]
    return found


def create_template(ledger_id, **data) -> ExportTemplate:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = ExportTemplate(ledger=ledger, **_template_fields(data))
        common.save(row, TAKEN)
        audit.record("export_template.create", row, after={"name": row.name})
    return row


def update_template(ledger_id, template_id, *, expected_version, **changes) -> ExportTemplate:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = ExportTemplate.objects.select_for_update().get(pk=template_id, ledger=ledger)
        common.check_version(row, expected_version)
        fields = _template_fields(changes)
        common.apply(row, fields, action="export_template.edit", duplicate=TAKEN)
    return row


def remove_template(ledger_id, template_id) -> None:
    """Les exports passés gardent son nom."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = ExportTemplate.objects.select_for_update().get(pk=template_id, ledger=ledger)
        audit.record("export_template.delete", row, before={"name": row.name})
        row.delete()


def _entries(ledger, template, *, start, end, sites, unit) -> bytes:
    """Les écritures, une ligne par ligne, dans les colonnes du modèle."""
    reports.year_of(ledger, start, end)
    rows = reports.checked(
        reports.lines(ledger, sites)
        .filter(reports.BOOKED, entry__entry_date__range=(start, end))
        .select_related(
            "entry__journal", "entry__year", "account", "third_party", "department", "establishment"
        )
        .prefetch_related("parts__matching")
        .order_by("entry__journal__code", "entry__year__starts_on", "entry__number", "position")
    )
    delimiter = DELIMITERS[template.delimiter]
    pattern = DATES[template.date_format]

    def text(value):
        if value is None:
            return ""
        if isinstance(value, Decimal):
            shown = f"{value.quantize(unit):f}"
            return shown.replace(".", ",") if template.decimal_comma else shown
        if hasattr(value, "strftime"):
            return value.strftime(pattern)
        # Un retour à la ligne ou un séparateur casserait la lecture par l'autre logiciel.
        return re.sub(r"\s+", " ", str(value)).replace(delimiter, " ")

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter, lineterminator="\r\n")
    if template.with_titles:
        writer.writerow([column["title"] for column in template.columns])
    fields = [FIELDS[column["field"]] for column in template.columns]
    for line in rows.iterator(chunk_size=2000):
        writer.writerow([text(field(line)) for field in fields])
    return buffer.getvalue().encode("utf-8")


# Livres.


def _day(raw):
    """Les livres écrivent leurs dates en texte ; un tableur veut de vraies dates."""
    try:
        return csv_files.date(raw)
    except ValueError:
        return raw


def _sheet(kind, head, rows) -> spreadsheet.Sheet:
    dated = [i for i, title in enumerate(head) if title.startswith(("Date", "Validée"))]
    found = []
    for row in rows:
        cells = list(row)
        for i in dated:
            cells[i] = _day(cells[i]) if cells[i] else None
        found.append(cells)
        if len(found) > spreadsheet.LIMIT:
            raise Refused(
                f"Plus de {spreadsheet.LIMIT} lignes : prenez le CSV ou une période plus courte.",
                code="EXPORT_TROP_GRAND",
            )
    money = {i for i in range(len(head)) if any(isinstance(row[i], Decimal) for row in found[:200])}
    kinds = [
        spreadsheet.DATE if i in dated else spreadsheet.MONEY if i in money else spreadsheet.TEXT
        for i in range(len(head))
    ]
    return spreadsheet.Sheet(kind, list(zip(head, kinds, strict=True)), found)


def _result(ledger, *, start, end, sites, unit) -> tuple[tuple, list]:
    """Le résultat de l'hôtel, à plat : une ligne par compte, puis les totaux."""
    found = hotel_results.show(ledger, start=start, end=end, sites=sites)
    rows = []
    for service in found["services"]:
        for line in service["lines"]:
            for account in line["accounts"]:
                rows.append(
                    (
                        SECTIONS[service["section"]],
                        service["label"],
                        NATURES[line["code"]],
                        account["number"],
                        account["label"],
                        account["amount"].quantize(unit),
                    )
                )
    for line in found["below"]:
        for account in line["accounts"]:
            rows.append(
                (
                    "Comptes hors exploitation",
                    "",
                    BELOW[line["code"]],
                    account["number"],
                    account["label"],
                    account["amount"].quantize(unit),
                )
            )
    rows += [
        ("Total", "", label, "", "", found["totals"][code]["amount"].quantize(unit))
        for code, label in TOTALS.items()
    ]
    return ("Partie", "Service", "Nature", "Compte", "Intitulé", "Montant"), rows


def _book(ledger, kind, form, **options) -> bytes:
    if kind == RESULT:
        head, rows = _result(ledger, **options)
    else:
        head, rows = reports.HEAD[kind], reports.rows_of(ledger, kind, **options)
    if form == XLSX:
        return spreadsheet.build([_sheet(kind, head, rows)])
    return csv_files.build(head, rows)


# Dossier de révision.

EXTENSIONS = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
BLOCKS = {"facturee": "Taxe facturée", "recuperable": "Taxe récupérable", "autre": "Autres taxes"}


def _reconciliations(ledger, start, end, unit):
    """Les états de rapprochement arrêtés, tels qu'ils ont été gardés."""
    rows = TreasuryStatement.objects.filter(
        ledger=ledger, status=TreasuryStatement.Status.CLOSED, ends_on__range=(start, end)
    )
    for row in rows.select_related("journal").order_by("journal__code", "ends_on"):
        kept = row.state
        lines = [
            ("Solde du relevé", "", "", "", Decimal(kept["bank"]).quantize(unit), ""),
            ("Solde comptable", "", "", "", Decimal(kept["book"]).quantize(unit), ""),
        ]
        for side, title in (
            ("bank_lines", "Au relevé, pas dans les livres"),
            ("book_lines", "Dans les livres, pas au relevé"),
        ):
            lines += [
                (
                    title,
                    line["date"],
                    line["reference"],
                    line["label"],
                    Decimal(line["amount"]).quantize(unit),
                    line.get("note", ""),
                )
                for line in kept[side]
            ]
        head = ("Partie", "Date", "Référence", "Libellé", "Montant", "Explication")
        yield (
            f"rapprochements/{_safe(row.journal.code)}-{row.ends_on}",
            csv_files.build(head, lines),
        )


def _taxes(ledger, start, end, unit):
    rows = TaxReturn.objects.filter(
        ledger=ledger, status=TaxReturn.Status.CLOSED, ends_on__range=(start, end)
    )
    for row in rows.order_by("ends_on"):
        lines = [
            (
                BLOCKS[block],
                line["account_number"],
                line["code"],
                None if line["rate"] is None else f"{Decimal(line['rate']).normalize():f}",
                None if line["base"] is None else Decimal(line["base"]).quantize(unit),
                Decimal(line["amount"]).quantize(unit),
            )
            for block, found in row.figures["blocks"].items()
            for line in found
        ]
        lines.append(("Solde", "", "", None, None, row.due.quantize(unit)))
        head = ("Partie", "Compte", "Taxe", "Taux", "Base", "Montant")
        yield f"declarations/{row.starts_on}-{row.ends_on}", csv_files.build(head, lines)


def _safe(name) -> str:
    """Un nom de fichier sans chemin ni caractère refusé par Windows."""
    return re.sub(r"[^\w.\- ]+", "_", name).strip(". ")[:80] or "fichier"


def _review(ledger, *, start, end, sites, unit, note) -> bytes:
    """Tout ce qu'un réviseur demande, en un fichier (13.5)."""
    options = {"start": start, "end": end, "sites": sites, "unit": unit}
    proofs = list(
        EntryFile.objects.filter(entry__in=Entry.objects.filter(_range(start, end), ledger=ledger))
        .select_related("file", "entry__journal", "entry__year")
        .order_by("entry__journal__code", "entry__number", "name")
    )
    if sum(proof.file.size for proof in proofs) > MAX_FILES:
        raise Refused(
            "Plus de 150 Mo de justificatifs : choisissez une période plus courte.",
            code="EXPORT_TROP_GRAND",
        )
    buffer, listed = io.BytesIO(), []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:

        def add(path, content):
            archive.writestr(path, content)
            listed.append((path, len(content), hashlib.sha256(content).hexdigest()))

        for kind in reports.KINDS:
            add(f"livres/{kind}.csv", _book(ledger, kind, CSV, **options))
        add(f"livres/{RESULT}.csv", _book(ledger, RESULT, CSV, **options))
        if StatementTable.objects.filter(ledger=ledger, status="publiee").exists():
            add(
                "livres/bilan-et-resultat.pdf",
                editions.export(ledger, "etats", whole=True, **options),
            )
        for path, content in (
            *_reconciliations(ledger, start, end, unit),
            *_taxes(ledger, start, end, unit),
        ):
            add(f"{path}.csv", content)
        for rank, proof in enumerate(proofs, 1):
            name = f"{_safe(chain.name(proof.entry))}-{rank}-{_safe(proof.name)}"
            extension = EXTENSIONS.get(proof.file.content_type, "")
            if not name.lower().endswith(extension):
                name += extension
            add(f"justificatifs/{name}", files.read(proof.file))
        if note.strip():
            add("notes.txt", note.strip().encode("utf-8-sig"))
        summary = [
            f"Dossier de révision · {editions.company(ledger)}",
            f"Du {start:%d/%m/%Y} au {end:%d/%m/%Y} · en {ledger.currency}",
            f"Édité le {editions.stamp(timezone.now())}. Écritures validées seulement.",
            "",
            "Fichier ; taille en octets ; empreinte SHA-256",
            *(" ; ".join(map(str, row)) for row in listed),
        ]
        archive.writestr("SOMMAIRE.txt", "\r\n".join(summary).encode("utf-8-sig"))
    return buffer.getvalue()


def run(
    ledger, kind, form, *, start, end, sites, unit, site=None, template_id=None, note=""
) -> tuple[bytes, str, str]:
    """(contenu, nom, type) ; l'export est tracé."""
    options = {"start": start, "end": end, "sites": sites, "unit": unit}
    reports.year_of(ledger, start, end)
    template = ""
    if kind == ENTRIES:
        if form != CSV or template_id is None:
            raise Refused("Choisissez un modèle de colonnes.", code="MODELE_ABSENT")
        row = ExportTemplate.objects.get(pk=template_id, ledger=ledger)
        template, content = row.name, _entries(ledger, row, **options)
    elif kind == REVIEW:
        if site:
            raise Refused(
                "Le dossier de révision porte sur toute la société.", code="PERIMETRE_INVALIDE"
            )
        form, content = ZIP, _review(ledger, note=note, **options)
    else:
        content = _book(ledger, kind, form, **options)
    keep(ledger, kind, form, content, start=start, end=end, site=site, template=template, note=note)
    return content, f"{kind}-{start}-{end}.{form}", MIMES[form]

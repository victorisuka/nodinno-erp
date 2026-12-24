"""Livres et états édités en PDF, à tout moment ou pour une clôture (13.1 et 13.3)."""

from decimal import Decimal
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.core.context import current
from apps.core.models import Organisation
from apps.core.services import audit

from .. import pdf
from ..models import SealedBook
from . import reports, statements

Kind = SealedBook.Kind
TITLES = {
    Kind.JOURNAL: "Livre-journal",
    Kind.LEDGER: "Grand livre",
    Kind.BALANCE: "Balance générale",
    Kind.STATEMENTS: "Bilan et compte de résultat",
}
KINDS = tuple(kind.value for kind in TITLES)


def stamp(moment) -> str:
    zone = Organisation.objects.values_list("timezone", flat=True).get(pk=current().organisation_id)
    return f"{moment.astimezone(ZoneInfo(zone)):%d/%m/%Y à %H:%M}"


def company(ledger) -> str:
    """Raison sociale et identifiants légaux : un livre désigne sa société (article 67)."""
    entity = ledger.legal_entity
    marks = [f"{i.get('type')} {i.get('value')}" for i in entity.legal_identifiers or []]
    name, form = entity.legal_name, entity.legal_form
    if form and not name.upper().endswith(form.upper()):  # Souvent déjà dans la raison sociale.
        name = f"{name} {form}"
    return " · ".join([name, *marks])


def book(ledger, title, *, start, end, moment, places="", table=None, wide=False, final=False):
    lines = [
        f"Du {start:%d/%m/%Y} au {end:%d/%m/%Y} · en {ledger.currency}"
        + (f" · {places}" if places else ""),
        "Écritures validées seulement"
        + (f" · table de correspondance n° {table.number}" if table else ""),
    ]
    return pdf.Book(
        title,
        company=company(ledger),
        lines=lines,
        foot=f"{'Arrêté' if final else 'Édité'} le {stamp(moment)}",
        wide=wide,
        word="" if final else "PROVISOIRE",
    )


def render(ledger, kind, *, start, end, sites, unit, moment, final=False, places="", found=None):
    """`final` : pour une clôture, sans filigrane ni travaux d'inventaire de décembre."""
    skip = end if final else None
    options = {"start": start, "end": end, "moment": moment, "final": final, "places": places}
    if kind == Kind.STATEMENTS:
        return pdf.statements(book(ledger, TITLES[kind], table=found["table"], **options), found)
    sheet = book(ledger, TITLES[kind], wide=True, **options)
    draw, rows = {
        Kind.JOURNAL: (pdf.journal, reports.journal_rows),
        Kind.LEDGER: (pdf.ledger, reports.ledger_rows),
        Kind.BALANCE: (pdf.balance, reports.balance_rows),
    }[kind]
    return draw(sheet, rows(ledger, start, end, sites, unit, before_inventory=skip))


def export(ledger, kind, *, start, end, sites, unit, whole, places="") -> bytes:
    """Édition à la demande : provisoire, et tracée comme tout export."""
    reports.year_of(ledger, start, end)
    options = {"start": start, "end": end, "sites": sites}
    found = None
    if kind == Kind.STATEMENTS:
        found = rounded(statements.show(ledger, whole=whole, **options), unit)
    content = render(
        ledger,
        Kind(kind),
        unit=unit,
        moment=timezone.now(),
        places=places,
        found=found,
        **options,
    )
    audit.record(
        "accounting_report.export",
        ledger,
        after={
            "kind": f"{kind}-pdf",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "establishments": sorted(str(site) for site in sites),
        },
    )
    return content


def rounded(found, unit) -> dict:
    """Montants à la précision de la monnaie, comme à l'écran."""

    def row(item):
        amounts = {
            key: None if item[key] is None else Decimal(item[key]).quantize(unit)
            for key in ("gross", "depreciation", "amount", "previous")
        }
        return {**item, **amounts}

    return {
        **found,
        **{
            name: found[name] and [row(item) for item in found[name]]
            for name in ("assets", "liabilities", "income")
        },
    }

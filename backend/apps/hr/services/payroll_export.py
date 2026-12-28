"""Fichier remis au logiciel de paie : CSV ou Excel, et table de correspondance (7.3, R10).

L'export part toujours des lignes figées : refait, il donne le même contenu sous un autre numéro.
Le fichier expire ; son empreinte et sa trace restent.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, csv_files, files, parameters, spreadsheet

from ..models import (
    AbsenceType,
    Contract,
    EmployeeBank,
    ListStatus,
    PayrollCode,
    PayrollEntry,
    PayrollExport,
    PayrollItem,
    PayrollPeriod,
    PayrollRubric,
)
from . import absences, bank, common, contracts, payroll

Layout, Unit, Source = PayrollExport.Layout, PayrollItem.Unit, PayrollItem.Source
CSV, XLSX = FORMATS = ["csv", "xlsx"]
MIMES = {CSV: "text/csv", XLSX: spreadsheet.MIME}
KEPT = "hr.payroll_file_days"
CENT = Decimal("0.01")
GROUPS = ["heures", "absences", "montants", "contrats"]
UNITS = {Unit.MINUTES: "heures", Unit.DAYS: "jours", Unit.AMOUNT: "montant", Unit.FACT: "date"}
ORIGINS = {
    Source.SHEET: ("journée", "journées"),
    Source.LEAVE: ("absence", "absences"),
    Source.ENTRY: ("montant saisi", "montants saisis"),
    Source.CONTRACT: ("contrat", "contrats"),
    Source.TIPS: ("répartition de pourboires", "répartitions de pourboires"),
}


# Table de correspondance.


def elements(entity_id) -> list[dict]:
    """Tout ce qui peut partir à la paie, avec son code pour cette société."""
    codes = dict(PayrollCode.objects.filter(legal_entity=entity_id).values_list("element", "code"))
    rows = [("heures", *pair) for pair in payroll.HOURS.values()]
    # Une rubrique archivée reste tant qu'elle peut encore être transmise.
    types = absences.types().order_by("name")
    rows += [("absences", payroll.element_of(t), t.name) for t in types if _kept(t, codes)]
    used = set(PayrollEntry.objects.filter(legal_entity=entity_id).values_list("rubric", flat=True))
    rubrics = PayrollRubric.objects.order_by("name")
    rows += [
        ("montants", f"rubrique_{r.pk}", r.name)
        for r in rubrics
        if r.status == ListStatus.ACTIVE or r.pk in used
    ]
    rows.append(("montants", *payroll.TIPS))
    rows += [("contrats", *pair) for pair in payroll.EVENTS.items()]
    rows += [("contrats", *pair) for pair in payroll.BALANCES.values()]
    return [
        {"group": group, "element": element, "label": label, "code": codes.get(element, "")}
        for group, element, label in rows
    ]


def _kept(type_, codes) -> bool:
    return type_.status == ListStatus.ACTIVE or payroll.element_of(type_) in codes


def set_codes(entity_id, rows) -> None:
    """Remplace les codes envoyés ; vide, un code est retiré."""
    with transaction.atomic():
        known = {row["element"] for row in elements(entity_id)}
        before = {
            row.element: row
            for row in PayrollCode.objects.select_for_update().filter(legal_entity=entity_id)
        }
        old, new = {}, {}
        for item in rows:
            element, code = item["element"], common.text(item["code"])
            if element not in known:
                raise Refused("Élément de paie inconnu.", code="ELEMENT_INCONNU")
            row = before.get(element)
            if (row.code if row else "") == code:
                continue
            old[element], new[element] = row.code if row else "", code
            if not code:
                row.delete()
            elif row:
                row.code = code
                row.save()
            else:
                made = PayrollCode(legal_entity_id=entity_id, element=element, code=code)
                common.save(made, "Ces codes viennent d'être modifiés : rechargez la page.")
                before[element] = made
        if new:
            row = contracts.LegalEntity.objects.get(pk=entity_id)
            audit.record("payroll_code.update", row, before=old, after=new)
            common.changed()


# Contenu.


def _span(period) -> str:
    return f"du {period.starts_on:%d/%m/%Y} au {period.ends_on:%d/%m/%Y}"


def _hours(minutes) -> Decimal:
    return (Decimal(minutes) / 60).quantize(CENT, ROUND_HALF_UP)


def _grouped(period) -> dict:
    """{salarié : {(élément, devise, période du fait) : lignes}}."""
    rows = period.items.select_related("employee", "fact_period").order_by(
        "employee__last_name", "employee__first_name", "employee__number", "element", "day"
    )
    found = {}
    for row in rows:
        # Deux faits d'un contrat ont chacun leur date : ils ne s'additionnent pas.
        apart = row.pk if row.unit == Unit.FACT else None
        key = (row.element, row.currency, row.fact_period_id, apart)
        found.setdefault(row.employee, {}).setdefault(key, []).append(row)
    return found


def _origin(rows) -> str:
    """RG-EVP-02 : d'où vient cette ligne."""
    parts = []
    for source, (one, many) in ORIGINS.items():
        mine = [r for r in rows if r.source == source]
        if not mine:
            continue
        count, days = len({r.source_ref for r in mine}), sorted({r.day for r in mine})
        dates = f"{days[0]:%d/%m/%Y}"
        if len(days) > 1:
            dates += f" au {days[-1]:%d/%m/%Y}"
        parts.append(f"{count} {many if count > 1 else one}, {dates}")
    return " ; ".join(parts)


def _value(rows):
    total = sum(r.value for r in rows)
    if rows[0].unit == Unit.MINUTES:
        return _hours(total)
    return total


def _extras(period, employees, with_salary, with_bank) -> tuple[list, dict]:
    """Salaire de base et compte de paiement : colonnes de plus, consultation journalisée."""
    columns, found = [], {e.pk: [] for e in employees}
    if with_salary:
        columns += [
            ("Salaire de base", spreadsheet.MONEY),
            ("Devise du salaire", spreadsheet.TEXT),
            ("Rythme", spreadsheet.TEXT),
        ]
        signed = (
            Contract.objects.filter(
                legal_entity=period.legal_entity_id,
                employee__in=found,
                signed_on__isnull=False,
                starts_on__lte=period.ends_on,
            )
            .exclude(status=Contract.Status.ABANDONED)
            .prefetch_related("versions")
        )
        latest = {}
        for row in signed.order_by("starts_on"):
            latest[row.employee_id] = row
        for pk, cells in found.items():
            row = latest.get(pk)
            pay = contracts.salary(contracts.terms(row, period.ends_on)) if row else None
            cells += (
                [Decimal(pay["amount"]), pay["currency"], pay["frequency"]] if pay else [None] * 3
            )
    if with_bank:
        columns += [(t, spreadsheet.TEXT) for t in ("Titulaire", "Banque ou opérateur", "Compte")]
        accounts = {
            row.employee_id: row
            for row in EmployeeBank.objects.filter(
                employee__in=found, status=EmployeeBank.Status.ACTIVE
            ).select_related("employee")
        }
        for pk, cells in found.items():
            details = bank.reveal(accounts[pk]) if pk in accounts else {}
            cells += [details.get(k, "") for k in ("holder", "institution", "account")]
    return columns, found


def _lines(period, codes, people, extras) -> tuple[list, list]:
    """Une ligne par salarié et par élément."""
    money, text, number = spreadsheet.MONEY, spreadsheet.TEXT, spreadsheet.NUMBER
    columns = [
        ("Matricule", text),
        ("Nom", text),
        ("Prénom", text),
        ("Code", text),
        ("Élément", text),
        ("Quantité", number),
        ("Unité", text),
        ("Montant", money),
        ("Devise", text),
        ("Prise en charge", text),
        ("Régularisation", text),
        ("Origine", text),
        *extras[0],
    ]
    pays, rows = dict(AbsenceType.Pay.choices), []
    for employee, groups in people.items():
        for (element, currency, _, _), items in groups.items():
            first = items[0]
            value, amount = _value(items), first.unit == Unit.AMOUNT
            late = first.fact_period_id != period.pk
            rows.append(
                [
                    employee.number,
                    employee.last_name,
                    employee.first_name,
                    codes.get(element, ""),
                    first.label,
                    None if amount else value,
                    "" if amount else UNITS[first.unit],
                    value if amount else None,
                    currency,
                    pays.get(first.pay, ""),
                    f"Période {_span(first.fact_period)}" if late else "",
                    _origin(items),
                    *extras[1][employee.pk],
                ]
            )
    return columns, rows


def _columns(period, codes, people, extras) -> tuple[list, list]:
    """Une ligne par salarié, une colonne par élément ; les régularisations ont les leurs."""
    heads, cells = {}, {}
    for employee, groups in people.items():
        for (element, currency, _, _), items in groups.items():
            first = items[0]
            late = first.fact_period_id != period.pk
            key = element, currency, late
            fact = first.unit == Unit.FACT
            title = codes.get(element) or payroll.EVENTS.get(element, first.label)
            title += f" ({currency})" if currency else ""
            title += " – régularisation" if late else ""
            kind = spreadsheet.MONEY if currency else spreadsheet.NUMBER
            heads.setdefault(key, (title, spreadsheet.TEXT if fact else kind))
            cells.setdefault((employee.pk, key), []).extend(items)
    order = sorted(heads, key=lambda k: (k[2], heads[k][0]))
    text = spreadsheet.TEXT
    columns = [("Matricule", text), ("Nom", text), ("Prénom", text)]
    columns += [heads[key] for key in order] + [("Origine", text), *extras[0]]
    rows = []
    for employee, groups in people.items():
        line = [employee.number, employee.last_name, employee.first_name]
        for key in order:
            items = cells.get((employee.pk, key))
            if not items:
                line.append(None)
            elif items[0].unit == Unit.FACT:
                line.append(
                    ", ".join(
                        f"{i.day:%d/%m/%Y}{' (annulé)' if i.value < 0 else ''}" for i in items
                    )
                )
            else:
                line.append(_value(items))
        every = [i for items in groups.values() for i in items]
        rows.append([*line, _origin(every), *extras[1][employee.pk]])
    return columns, rows


def build(period, *, format, layout, with_salary=False, with_bank=False) -> bytes:
    codes = dict(
        PayrollCode.objects.filter(legal_entity=period.legal_entity_id).values_list(
            "element", "code"
        )
    )
    people = _grouped(period)
    extras = _extras(period, people, with_salary, with_bank)
    make = _lines if layout == Layout.LINES else _columns
    columns, rows = make(period, codes, people, extras)
    if format == CSV:
        return csv_files.build([title for title, _ in columns], rows)
    return spreadsheet.build([spreadsheet.Sheet("Paie", columns, rows)])


# Exporter.


def export(entity_id, pk, *, reason, format, layout, with_salary=False, with_bank=False):
    reason = common.needed(reason, "Dites à quoi sert ce fichier.", "MOTIF_REQUIS")
    with transaction.atomic():
        payroll.periods(entity_id).get(pk=pk)
        period = common.locked(PayrollPeriod, pk)
        if period.status in payroll.LIVE:
            raise Refused("Clôturez d'abord cette période.", code="PERIODE_EN_COURS")
        last = period.exports.order_by("-number").values_list("number", flat=True).first() or 0
        number = last + 1
        name = f"paie-{period.starts_on:%Y%m%d}-{period.ends_on:%Y%m%d}-{number}.{format}"
        options = {"with_salary": with_salary, "with_bank": with_bank}
        content = build(period, format=format, layout=layout, **options)
        stored = files.store(content, name=name, content_type=MIMES[format])
        row = PayrollExport.objects.create(
            period=period,
            number=number,
            format=format,
            layout=layout,
            reason=reason,
            file=stored,
            name=name,
            sha256=stored.sha256,
            created_by_id=current().user_id,
            **options,
        )
        after = {"number": number, "reason": reason, "sha256": stored.sha256, **options}
        audit.record("payroll_period.export", row, after=after)
        if period.status != PayrollPeriod.Status.EXPORTED:
            period.status = PayrollPeriod.Status.EXPORTED
            period.version += 1
            period.save()
        common.changed()
    return row


def expires_on(row) -> datetime.date:
    days = parameters.get(KEPT)
    return (row.created_at + datetime.timedelta(days=days)).date()


def opened(row) -> bytes:
    if row.file is None:
        raise Refused("Ce fichier a expiré : refaites l'export.", code="FICHIER_EXPIRE")
    audit.record("payroll_period.download", row, after={"number": row.number})
    return files.read(row.file)


def expire() -> int:
    """Chaque heure : le contenu des vieux fichiers est effacé, leur trace reste."""
    limit = timezone.now() - datetime.timedelta(days=parameters.get(KEPT))
    count = 0
    for row in PayrollExport.objects.filter(file__isnull=False, created_at__lt=limit):
        with transaction.atomic():
            stored, row.file = row.file, None
            row.save()
            files.remove(stored)
            count += 1
    return count

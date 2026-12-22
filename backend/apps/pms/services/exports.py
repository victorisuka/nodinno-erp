"""Rapport d'exploitation de l'hôtel vers un tableur (spécifications du PMS, 11.3 ; 0040).

Mêmes chiffres que l'écran Rapports : ils viennent des mêmes calculs, jamais refaits ici.
"""

import datetime
from decimal import Decimal

from apps.core.models import Establishment
from apps.core.services import audit, spreadsheet
from apps.core.services.spreadsheet import DATE, MONEY, NUMBER, PERCENT, TEXT, Sheet
from apps.socle.models import SalesFamily

from . import agencies, closing


def _day(value):
    return datetime.date.fromisoformat(value)


def operations(establishment_id, start, end) -> dict:
    report = closing.period(establishment_id, start, end)
    families = dict(SalesFamily.objects.values_list("code", "name"))
    days = [
        [
            _day(day["day"]),
            day["available"],
            day["occupied"],
            Decimal(day["occupancy"]),
            day["currency"],
            *(Decimal(day[key]) for key in ("room_revenue", "adr", "revpar")),
            day["arrivals"],
            day["departures"],
            day["in_house"],
            day["out_of_service"],
            day["no_shows"],
            Decimal(day["no_show_penalties"]),
        ]
        for day in report["days"]
    ]
    types = [
        [_day(day["day"]), code, row["rooms"], day["currency"], Decimal(row["revenue"])]
        for day in report["days"]
        for code, row in day["by_type"].items()
    ]
    charges = [
        [
            _day(day["day"]),
            families.get(code, code),
            day["currency"],
            Decimal(row["total_ht"]),
            Decimal(row["total"]),
        ]
        for day in report["days"]
        for code, row in day["charges"].items()
    ]
    sources = [
        [
            *(row[key] for key in ("source", "agent", "nights", "currency", "revenue")),
            *(row[key] for key in ("reservations", "cancelled", "no_shows")),
            *(row[key] for key in ("commission_due", "commission_paid")),
        ]
        for row in agencies.by_source(establishment_id, start, end)
    ]
    absent = [
        [
            r.number,
            r.customer.display_name,
            r.arrival,
            r.currency,
            r.penalty,
            r.penalty_invoice.number if r.penalty_invoice_id else "",
        ]
        for r in closing.no_shows(establishment_id, start, end)
    ]
    balances = [
        [
            *(row[key] for key in ("number", "room", "payer", "invoice", "currency")),
            Decimal(row["balance"]),
        ]
        for row in closing.balances(establishment_id)
    ]
    sheets = [
        Sheet(
            "Journées",
            [
                ("Journée", DATE),
                ("Chambres disponibles", NUMBER),
                ("Chambres occupées", NUMBER),
                ("Occupation", PERCENT),
                ("Devise", TEXT),
                ("Chiffre hébergement HT", MONEY),
                ("ADR", MONEY),
                ("RevPAR", MONEY),
                ("Arrivées", NUMBER),
                ("Départs", NUMBER),
                ("Présents", NUMBER),
                ("Hors service", NUMBER),
                ("Non présentés", NUMBER),
                ("Pénalités", MONEY),
            ],
            days,
        ),
        Sheet(
            "Par type",
            [
                ("Journée", DATE),
                ("Type", TEXT),
                ("Nuitées", NUMBER),
                ("Devise", TEXT),
                ("Chiffre HT", MONEY),
            ],
            types,
        ),
        Sheet(
            "Par famille",
            [
                ("Journée", DATE),
                ("Famille", TEXT),
                ("Devise", TEXT),
                ("Hors taxe", MONEY),
                ("Total", MONEY),
            ],
            charges,
        ),
        Sheet(
            "Par source",
            [
                ("Source", TEXT),
                ("Agence", TEXT),
                ("Nuitées", NUMBER),
                ("Devise", TEXT),
                ("Chiffre HT", MONEY),
                ("Réservations", NUMBER),
                ("Annulées", NUMBER),
                ("Non présentées", NUMBER),
                ("Commissions à payer", MONEY),
                ("Commissions payées", MONEY),
            ],
            sources,
        ),
        Sheet(
            "Non présentés",
            [
                ("Réservation", TEXT),
                ("Client", TEXT),
                ("Arrivée", DATE),
                ("Devise", TEXT),
                ("Pénalité", MONEY),
                ("Facture", TEXT),
            ],
            absent,
        ),
        Sheet(
            "Soldes à ce jour",  # Pas ceux de la période : un solde passé ne se connaît plus.
            [
                ("Réservation", TEXT),
                ("Chambre", TEXT),
                ("Payeur", TEXT),
                ("Facture", TEXT),
                ("Devise", TEXT),
                ("Solde", MONEY),
            ],
            balances,
        ),
    ]
    audit.record(
        "report.export",
        Establishment.objects.get(pk=establishment_id),
        after={"from": str(start), "to": str(end), "rows": sum(len(s.rows) for s in sheets)},
    )
    return {
        "name": f"exploitation-{start.isoformat()}-{end.isoformat()}.xlsx",
        "sheets": sheets,
        "content": spreadsheet.build(sheets),
    }

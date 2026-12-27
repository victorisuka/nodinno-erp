"""Rapports d'une période (E211) : occupation, conversion, chiffre d'affaires et marge.

L'occupation et le chiffre suivent la date de l'événement ; la conversion, celle de la demande.
"""

import datetime
from collections import Counter, defaultdict
from decimal import Decimal

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, sequences, spreadsheet
from apps.core.services.spreadsheet import MONEY, NUMBER, TEXT, Sheet

from ..models import Booking, Quote, Slot, Space
from . import quotes, review

Status = Booking.Status
DAY, ZERO = datetime.timedelta(days=1), Decimal(0)
DEFAULT_DAYS, MAX_DAYS, LISTED = 90, 366, 10
SOLD = (Status.CONFIRMED, Status.RUNNING, Status.FINISHED, Status.CLOSED)


def of_period(establishment_id, *, start=None, end=None, with_margin=False) -> dict:
    """Sans dates : les quatre-vingt-dix derniers jours."""
    end = end or quotes.today(establishment_id)
    start = start or end - (DEFAULT_DAYS - 1) * DAY
    if end < start or (end - start).days >= MAX_DAYS:
        raise Refused("La période couvre un an au plus.", code="DATES_INVALIDES")
    place = Establishment.objects.get(pk=establishment_id)
    return {
        "start": start,
        "end": end,
        "days": (end - start).days + 1,
        "spaces": _occupation(place, start, end),
        "conversion": _conversion(place, start, end),
        **_revenue(place, start, end, with_margin),
    }


# Occupation des espaces.


def _occupation(place, start, end) -> list[dict]:
    """Jours où un événement vendu a tenu l'espace, seul ou dans une salle composée, et ses
    heures. Montage et travaux n'y comptent pas."""
    days, hours, events = defaultdict(set), defaultdict(float), defaultdict(set)
    rows = Slot.objects.filter(
        establishment=place,
        kind=Slot.Kind.EVENT,
        booking__status__in=SOLD,
        starts_at__date__lte=end + DAY,
        ends_at__date__gte=start - DAY,
    )
    for slot in rows.prefetch_related("occupations"):
        # Un créneau qui passe minuit reste à sa journée (RG-ESP-05).
        last = sequences.operating_date(place, slot.ends_at - datetime.timedelta(minutes=1))
        held = {
            slot.business_date + n * DAY
            for n in range(max((last - slot.business_date).days, 0) + 1)
        }
        inside = {day for day in held if start <= day <= end}
        if not inside:
            continue
        length = (slot.ends_at - slot.starts_at).total_seconds() / 3600
        for space_id in {slot.space_id, *(row.space_id for row in slot.occupations.all())}:
            days[space_id] |= inside
            hours[space_id] += length * len(inside) / len(held)
            events[space_id].add(slot.booking_id)
    period = (end - start).days + 1
    spaces = Space.objects.filter(establishment=place).order_by("name")
    return [
        {
            "name": space.name,
            "events": len(events[space.pk]),
            "days": len(days[space.pk]),
            "hours": round(hours[space.pk]),
            "percent": round(len(days[space.pk]) * 100 / period),
        }
        for space in spaces
        if space.status == Space.Status.ACTIVE or days[space.pk]
    ]


# Conversion des demandes.


def _counted(rows) -> dict:
    """Taux : vendus parmi les dossiers dont l'issue est connue. Annulé n'est pas vendu."""
    states = Counter(row.status for row in rows)
    sold = sum(states[s] for s in SOLD)
    lost, cancelled = states[Status.LOST], states[Status.CANCELLED]
    decided = sold + lost + cancelled
    return {
        "asked": len(rows),
        "sold": sold,
        "lost": lost,
        "cancelled": cancelled,
        "open": len(rows) - decided,
        "percent": round(sold * 100 / decided) if decided else None,
    }


def _conversion(place, start, end) -> dict:
    near = Booking.objects.filter(
        establishment=place,
        created_at__date__gte=start - DAY,
        created_at__date__lte=end + DAY,
    )
    rows = [r for r in near if start <= sequences.operating_date(place, r.created_at) <= end]
    types, sources = defaultdict(list), defaultdict(list)
    for row in rows:
        types[row.type].append(row)
        sources[row.source.strip()].append(row)
    reasons = Counter(row.lost_reason.strip() for row in rows if row.status == Status.LOST)
    ranked = sorted(sources.items(), key=lambda pair: (-len(pair[1]), pair[0]))
    return {
        "total": _counted(rows),
        "types": [
            {"type": name, **_counted(types[name])} for name in Booking.Type.values if types[name]
        ],
        "sources": [{"source": name, **_counted(found)} for name, found in ranked[:LISTED]],
        "reasons": [
            {"reason": reason, "count": count} for reason, count in reasons.most_common(LISTED)
        ],
    }


# Chiffre d'affaires et marge, hors taxe.


def _revenue(place, start, end, with_margin) -> dict:
    """Facturé : montant réel. Vendu, pas encore facturé : montant du contrat."""
    found = Booking.objects.filter(
        establishment=place,
        starts_on__range=(start, end),
        status__in=(*SOLD, Status.CANCELLED),
    ).order_by("starts_on", "number")
    bookings = list(found.select_related("invoice"))
    contracts = {
        row.booking_id: row
        for row in Quote.objects.filter(booking__in=bookings, status=Quote.Status.ACCEPTED)
    }
    events, totals, penalties = [], {}, defaultdict(Decimal)
    for booking in bookings:
        quote = contracts.get(booking.pk)
        if quote is None:
            continue
        if booking.status == Status.CANCELLED:
            penalties[quote.currency] += booking.penalty or ZERO
            continue
        row = _event(booking, quote, with_margin)
        events.append(row)
        for name in ("", booking.type):
            total = totals.setdefault((quote.currency, name), _Total())
            total.add(row)
    return {
        "events": events,
        "revenue": [
            {
                "currency": code,
                **(totals[code, ""].shown() if (code, "") in totals else _Total().shown()),
                "penalties": penalties[code],
                "types": [
                    {"type": name, **totals[code, name].shown()}
                    for name in Booking.Type.values
                    if (code, name) in totals
                ],
            }
            for code in sorted({code for code, _ in totals} | set(penalties))
        ],
    }


def _event(booking, quote, with_margin) -> dict:
    closed = booking.status == Status.CLOSED
    real = None
    if closed:
        real = booking.invoice.total_ht if booking.invoice_id else ZERO
    row = {
        "id": booking.pk,
        "number": booking.number,
        "title": booking.title,
        "type": booking.type,
        "status": booking.status,
        "starts_on": booking.starts_on,
        "guests": max(booking.guaranteed or 0, booking.present or 0),
        "currency": quote.currency,
        "planned": quote.total_ht,
        "real": real,
        "margin": None,
        "percent": None,
        "unknown": 0,
    }
    if closed and with_margin:
        margin = review.of(booking)["real_margin"]
        row["unknown"] = margin["unknown"]
        # Aucune ligne au coût connu : une marge inconnue, et non une marge nulle.
        if margin["percent"] is not None or margin["cost"]:
            row |= {key: margin[key] for key in ("margin", "percent")}
    return row


class _Total:
    def __init__(self):
        self.count = self.billed = self.unknown = 0
        self.planned = self.invoiced = self.coming = ZERO
        self.margin = None

    def add(self, row) -> None:
        self.count += 1
        self.planned += row["planned"]
        if row["real"] is None:
            self.coming += row["planned"]
            return
        self.billed += 1
        self.invoiced += row["real"]
        if row["margin"] is not None:
            self.margin = (self.margin or ZERO) + row["margin"]
        self.unknown += row["unknown"]

    def shown(self) -> dict:
        return {
            "events": self.count,
            "billed": self.billed,
            "planned": self.planned,
            "invoiced": self.invoiced,
            "coming": self.coming,
            "margin": self.margin,
            "unknown": self.unknown,
        }


def workbook(establishment_id, found, *, with_margin) -> dict:
    """Les mêmes chiffres, une feuille par bloc ; l'export laisse une trace."""
    counts = ("asked", "sold", "lost", "cancelled", "open", "percent")
    heads = [
        (name, NUMBER)
        for name in ("Demandes", "Vendues", "Perdues", "Annulées", "En cours", "Taux (%)")
    ]
    conversion = found["conversion"]
    types, states = dict(Booking.Type.choices), dict(Status.choices)
    margin = [("Marge HT", MONEY), ("Lignes sans coût", NUMBER)] if with_margin else []
    sheets = [
        Sheet(
            "Événements",
            [
                ("Date", TEXT),
                ("Numéro", TEXT),
                ("Nom", TEXT),
                ("Type", TEXT),
                ("Statut", TEXT),
                ("Personnes", NUMBER),
                ("Devise", TEXT),
                ("Contrat HT", MONEY),
                ("Facturé HT", MONEY),
                *margin,
            ],
            [
                [
                    f"{row['starts_on']:%d/%m/%Y}",
                    row["number"],
                    row["title"],
                    types[row["type"]],
                    states[row["status"]],
                    row["guests"],
                    row["currency"],
                    row["planned"],
                    row["real"],
                    *([row["margin"], row["unknown"]] if with_margin else []),
                ]
                for row in found["events"]
            ],
        ),
        Sheet(
            "Espaces",
            [
                ("Espace", TEXT),
                ("Événements", NUMBER),
                ("Jours occupés", NUMBER),
                ("Heures", NUMBER),
                ("Occupation (%)", NUMBER),
            ],
            [
                [row[key] for key in ("name", "events", "days", "hours", "percent")]
                for row in found["spaces"]
            ],
        ),
        Sheet(
            "Demandes",
            [("Groupe", TEXT), *heads],
            [
                ["Toutes", *(conversion["total"][key] for key in counts)],
                *(
                    [types[row["type"]], *(row[key] for key in counts)]
                    for row in conversion["types"]
                ),
                *(
                    [f"Source : {row['source'] or 'non renseignée'}", *(row[key] for key in counts)]
                    for row in conversion["sources"]
                ),
            ],
        ),
        Sheet(
            "Raisons des pertes",
            [("Raison", TEXT), ("Demandes", NUMBER)],
            [[row["reason"], row["count"]] for row in conversion["reasons"]],
        ),
    ]
    span = {"from": found["start"].isoformat(), "to": found["end"].isoformat()}
    audit.record("event_report.export", Establishment.objects.get(pk=establishment_id), after=span)
    name = f"Evenements-{span['from']}-{span['to']}.xlsx"
    return {"name": name, "content": spreadsheet.build(sheets)}

"""Contrôles des pièces, de la caisse et de l'hôtel avant de fermer un mois (section 5.3)."""

from decimal import Decimal

from apps.core.services import modules, sequences
from apps.inventory.services import reports as stock_reports
from apps.pms.services import folios, rooms
from apps.socle.services import cash, money

from ..models import EntryLine, RuleLine, RuleVersion, SourceDocument
from . import analytics, common, documents, ledgers, treasury

ZERO = Decimal(0)


def found(ledger, until) -> list[dict]:
    """Points relevés jusqu'à ce jour ; tous bloquent, sauf l'écart de stock, un compte
    de banque non rapproché et une charge non répartie, à justifier."""
    places = ledgers.covered(ledger.legal_entity_id)
    situation = modules.situation()
    hotels = [p for p in places if situation.state(p.pk, "pms") == modules.State.ACTIVE]
    rows = []

    def add(code, detail):
        if detail:
            rows.append({"code": code, "blocking": True, "detail": str(detail)})

    waiting = SourceDocument.objects.filter(ledger=ledger, day__lte=until)
    add("PIECES_EN_ANOMALIE", waiting.filter(status=SourceDocument.Status.ANOMALY).count())
    add("PIECES_EN_ATTENTE", waiting.filter(status=SourceDocument.Status.WAITING).count())
    add(
        "JOURNEE_NON_CLOTUREE",
        ", ".join(p.name for p in hotels if rooms.today(p.pk) <= until),
    )
    start = documents.kept_from(ledger)
    open_sessions = [
        session
        for session in cash.unvalidated([p.pk for p in places])
        if start <= sequences.operating_date(session.establishment, session.opened_at) <= until
    ]
    add(
        "CAISSE_NON_VALIDEE",
        ", ".join(sorted({f"{s.register.name} ({s.establishment.name})" for s in open_sessions})),
    )
    add("ECART_FOLIOS", _folio_gap(ledger, hotels, until))
    stores = [p for p in places if situation.state(p.pk, "inventory") == modules.State.ACTIVE]
    if gap := _stock_gap(ledger, stores, until):
        rows.append({"code": "ECART_STOCK", "blocking": False, "detail": gap})
    if apart := treasury.unreconciled(ledger, until):
        rows.append(
            {"code": "BANQUE_NON_RAPPROCHEE", "blocking": False, "detail": ", ".join(apart)}
        )
    if late := analytics.pending(ledger, until):
        rows.append({"code": "REPARTITION_A_FAIRE", "blocking": False, "detail": ", ".join(late)})
    return rows


def _stock_gap(ledger, stores, until) -> str:
    """Valeur du stock contre la classe 3, par établissement (5.3). Le stock est valorisé dans la
    devise de l'établissement : il ne se compare qu'en monnaie légale."""
    found = []
    for place in stores:
        if place.main_currency != ledger.currency:
            continue
        booked = common.balance(
            EntryLine.objects.filter(
                entry__ledger=ledger,
                entry__entry_date__lte=until,
                establishment_id=place.pk,
                account__number__startswith="3",
            )
        )
        worth, moves = stock_reports.worth(place.pk, until)
        gap = booked - worth
        if abs(gap) > moves * Decimal(1).scaleb(-money.currency(ledger.currency).decimals):
            found.append(f"{place.name} : {money.quantize(gap, ledger.currency)}")
    return ", ".join(found) + f" {ledger.currency}" if found else ""


def _folio_gap(ledger, hotels, until) -> str:
    """Charges non facturées contre leur compte (4181), devise par devise."""
    accounts = set(
        RuleLine.objects.filter(
            rule_version__rule__ledger=ledger,
            rule_version__rule__kind="folio_sale",
            rule_version__status__in=RuleVersion.LIVE,
            side=RuleLine.Side.DEBIT,
        ).values_list("account_id", flat=True)
    )
    if not hotels or not accounts:
        return ""
    # Une pièce tardive est comptée dans un mois suivant : elle n'est pas encore attendue ici.
    late = SourceDocument.objects.filter(
        ledger=ledger, entry__is_late=True, entry__entry_date__gt=until, day__lte=until
    ).values_list("kind", "object_id")
    expected = folios.unbilled(
        [p.pk for p in hotels],
        until,
        without_charges=[pk for kind, pk in late if kind == "charge.posted"],
        without_invoices=[pk for kind, pk in late if kind == "invoice.issued"],
    )
    booked = {}
    for line in EntryLine.objects.filter(
        entry__ledger=ledger, account_id__in=accounts, entry__entry_date__lte=until
    ).values("debit", "credit", "currency", "original_amount"):
        currency = line["currency"] or ledger.currency
        amount = line["original_amount"] if line["currency"] else line["debit"] or line["credit"]
        booked[currency] = booked.get(currency, ZERO) + (amount if line["debit"] else -amount)
    gaps = {
        currency: booked.get(currency, ZERO) - expected.get(currency, ZERO)
        for currency in sorted(set(booked) | set(expected))
    }
    return ", ".join(
        f"{money.quantize(gap, currency)} {currency}" for currency, gap in gaps.items() if gap
    )

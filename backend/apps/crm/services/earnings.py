"""Points d'une facture : ce qu'elle devrait donner aujourd'hui, moins ce qu'elle a déjà donné.

Un paiement, un avoir, un chèque impayé ou un message rejoué suivent le même chemin : on redemande
la facture au Socle, on calcule ses points, et on écrit seulement l'écart (RG-FID-03, RG-FID-05).
"""

from decimal import ROUND_FLOOR, Decimal

from django.db import connection, transaction
from django.db.models import Sum

from apps.core.services import modules, notifications
from apps.pms.services import history as hotel
from apps.pms.services.folios import FOLIO_ORIGIN
from apps.pms.services.pricing import ROOM_FAMILY
from apps.socle.services import customers
from apps.socle.services import history as pieces

from ..models import CustomerFact, LoyaltyMovement
from . import history, loyalty, tastes
from . import loyalty_program as programs

Kind = LoyaltyMovement.Kind


def _lock(piece_id) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"crm-points:{piece_id}"]
        )


def eligible(rules, sale, stay) -> Decimal:
    """Montant retenu, dans la devise du programme (8.1)."""
    if sale["families"] is None or sale["origin_type"] in programs.NEVER:
        return Decimal(0)
    if rules.exclude_events and sale["origin_type"] in programs.EVENT_SALES:
        return Decimal(0)
    kept = set(rules.families)
    if stay and stay["source"] in rules.excluded_sources:
        # Les nuits sont vendues par une centrale ; le dîner sur la même note, par l'hôtel.
        kept.discard(ROOM_FAMILY)
    return sum((v for family, v in sale["families"].items() if family in kept), Decimal(0))


def points(amount, rules, multiplier) -> int:
    """Au point inférieur, par facture."""
    found = max(amount, Decimal(0)) * rules.base_rate * multiplier
    return int(found.to_integral_value(rounding=ROUND_FLOOR))


def _stay(sale):
    return hotel.folio_stay(sale["origin_id"]) if sale["origin_type"] == FOLIO_ORIGIN else None


def _first(sale, stay):
    """(compte, règles, multiplicateur) d'une facture qui n'a encore rien donné, ou rien."""
    if stay and not stay["done"]:
        return None
    day = stay["departure"] if stay else sale["day"]
    place = sale["establishment_id"]
    if modules.situation().state(place, history.CRM) != modules.State.ACTIVE:
        return None
    rules = programs.running(day)
    if rules is None or not programs.takes_part(place, day):
        return None
    account = loyalty.of(customers.resolve(sale["customer_id"]))
    if account is None or account.status != "actif" or day < account.joined_on:
        return None
    level = programs.level(rules, loyalty.level_on(account, day))
    return account, rules, Decimal(level["multiplier"])


def sync(piece_id, *, cause="") -> int:
    """Écrit l'écart. `cause` : l'avoir qui l'explique. Renvoie les points ajoutés ou repris."""
    with transaction.atomic():
        sale = pieces.sale(piece_id)
        if sale is None:
            return 0
        _lock(sale["id"])
        sale, ref = pieces.sale(piece_id), str(sale["id"])  # Relue après l'attente.
        written = LoyaltyMovement.objects.filter(
            piece_ref=ref, kind__in=[Kind.EARNED, Kind.TAKEN_BACK, Kind.REFUSED]
        )
        given = written.filter(kind=Kind.EARNED).order_by("created_at").first()
        stay = _stay(sale)
        if given is None:
            if not sale["settled"] or written.exists():
                return 0
            found = _first(sale, stay)
            if found is None:
                return 0
            account, rules, multiplier = found
        else:
            # Aux conditions du jour de la vente, même si les règles ont changé depuis.
            account = loyalty.holder(given.account)
            rules, multiplier = given.rule, given.multiplier
        account = loyalty.locked(account.pk)
        if account.status == "clos":
            return 0
        amount = eligible(rules, sale, stay)
        owed = points(amount, rules, multiplier) if sale["settled"] else 0
        known = written.aggregate(points=Sum("points"), amount=Sum("base_amount"))
        gap = owed - (known["points"] or 0)
        if not gap or (gap > 0 and account.status != "actif"):
            return 0
        said = {
            "establishment_id": sale["establishment_id"],
            "rule": rules,
            "multiplier": multiplier,
            "piece_ref": ref,
            "reference": sale["number"],
        }
        if given is None and loyalty.own(account, sale["made_by"]):
            loyalty.write(account, Kind.REFUSED, 0, source_ref=ref, **said)
            notifications.notify_holders(
                loyalty.ADJUST, sale["establishment_id"], "loyalty.own_sale", number=account.number
            )
            return 0
        settled = amount if sale["settled"] else Decimal(0)
        loyalty.write(
            account,
            Kind.EARNED if gap > 0 else Kind.TAKEN_BACK,
            gap,
            base_amount=settled - (known["amount"] or 0),
            source_ref=ref if given is None else cause or f"{ref}:{written.count()}",
            **said,
        )
        loyalty.climb(account, tastes.today(sale["establishment_id"]))
    return gap


def recent(customer, since) -> None:
    """À l'adhésion : une vente du jour déjà réglée n'enverra plus de message."""
    rows = CustomerFact.objects.filter(
        profile__customer=customer, kind=CustomerFact.Kind.INVOICE, occurred_on__gte=since
    )
    for ref in rows.values_list("source_ref", flat=True):
        sync(ref)


# Messages du Socle et du PMS.


def on_piece(event) -> None:
    data = event.payload
    sync(data["invoice_id"], cause=data["invoice_id"] if "original_invoice_id" in data else "")


def on_payment(event) -> None:
    for ref in dict.fromkeys(row["invoice_id"] for row in event.payload["allocations"]):
        sync(ref)


def on_stay(event) -> None:
    """Le séjour finit : ses factures réglées comptent, et ses nuits aussi."""
    reservation_id = event.payload["reservation_id"]
    history.sync("pms", reservation_id)  # Sans attendre l'autre lecteur du même message.
    for folio_id in hotel.folio_ids(reservation_id):
        for ref in pieces.of_origin(FOLIO_ORIGIN, folio_id):
            sync(ref)
    facts = CustomerFact.objects.filter(
        source_module="pms", source_ref=str(reservation_id), kind=CustomerFact.Kind.STAY
    ).exclude(profile=None)
    for fact in facts.select_related("profile__customer"):
        with transaction.atomic():
            account = loyalty.of(fact.profile.customer)
            if account is not None:
                loyalty.climb(loyalty.locked(account.pk), tastes.today(fact.establishment_id))

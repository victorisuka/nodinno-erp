"""Traduction des événements des modules en faits comptables (couche anticorruption, 15.3).

Un seul module raconte chaque fait (7.5) : le produit d'un séjour vient de la charge du folio, et
la facture du folio ne fait que la solder ; un ticket de restaurant est une facture du Socle ; un
encaissement est un paiement du Socle, et la session de caisse n'apporte que son écart.
"""

import datetime
from dataclasses import dataclass, field, replace
from decimal import Decimal
from uuid import UUID, uuid5

from apps.core.errors_identity import Refused
from apps.socle.services import money

ZERO = Decimal(0)
# Avant cette version, l'événement ne portait ni taxes par famille ni client (15.8).
COMPLETE = 2
PENALTY_ORIGIN, GIFT_SALE = "reservation_penalty", "bon_cadeau"
SALES, PURCHASES, TREASURY, GENERAL = "ventes", "achats", "tresorerie", "operations_diverses"
GROUP_SALES, GROUP_PAYMENTS = "ventes", "encaissements"


@dataclass(frozen=True)
class Value:
    """Un montant et de quoi le convertir en monnaie légale."""

    amount: Decimal
    currency: str
    # Taux copié sur la pièce, vers la devise principale de l'établissement.
    main: str = ""
    piece_rate: Decimal | None = None
    at: datetime.datetime | None = None
    # Sans taux propre : la contre-valeur est celle de l'autre montant du fait.
    follows: bool = False

    def rate(self, target) -> Decimal | None:
        if self.follows:
            return None
        if self.currency == target:
            return Decimal(1)
        if self.main == target and self.piece_rate:
            return self.piece_rate
        return money.rate(self.currency, target, self.at)


@dataclass(frozen=True)
class Party:
    """Fiche du module d'origine : elle donne le code et le nom de l'auxiliaire."""

    module: str
    id: str
    code: str
    name: str


@dataclass(frozen=True)
class Element:
    kind: str
    value: Value
    family: str = ""
    tax: str = ""
    method: str = ""
    account: str = ""  # Compte réglé sur le moyen de paiement.
    party: Party | None = None
    counter: Value | None = None
    counter_party: Party | None = None
    counter_account: str = ""
    # Pièces suivies par le lettrage : celle du montant, et celle de sa contrepartie.
    piece: UUID | None = None
    counter_piece: UUID | None = None


@dataclass(frozen=True)
class Fact:
    object_id: str
    number: str
    label: str
    establishment_id: str
    day: datetime.date
    amount: Decimal
    currency: str
    journal: str
    elements: list[Element] = field(default_factory=list)
    due_on: datetime.date | None = None
    group: str = ""  # Regroupée avec les autres ventes ou encaissements de passage du jour.
    outlet: str = ""
    # Facture d'origine d'un avoir : elle doit être arrivée avant lui (18.3).
    original_id: str = ""
    original_day: datetime.date | None = None


def _day(text) -> datetime.date:
    return datetime.date.fromisoformat(text)


def _moment(text) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text)


def _party(data) -> Party:
    return Party("socle", data["customer_id"], data["customer_number"], data["customer_name"])


def _invoice_piece(data, invoice_id, day) -> UUID:
    """La facture suivie. Les ventes de passage se regroupent par jour : leur journée en tient
    lieu, et tous ses tickets se lettrent ensemble."""
    if data["walk_in"]:
        return uuid5(UUID(data["customer_id"]), day)
    return UUID(invoice_id)


def _payment_piece(customer, payment_id) -> UUID | None:
    return None if customer["walk_in"] else UUID(payment_id)


def _end_of(day) -> datetime.datetime:
    """Taux d'une pièce datée, quand le sien ne va pas vers la monnaie légale."""
    return datetime.datetime.combine(day, datetime.time(23, 59, 59), tzinfo=datetime.UTC)


# Ventes.


def _sales(data, sign, at) -> list[Element]:
    """Vente et taxes par famille ; la facture d'un folio solde ses charges déjà comptées."""
    party = _party(data)
    posted = data["charges_posted"]
    penalty = data["origin_type"] == PENALTY_ORIGIN
    names = ("penalty", "penalty_tax") if penalty else ("sale", "sale_tax")
    # Un avoir suit sa facture d'origine.
    piece = _invoice_piece(
        data,
        data.get("original_invoice_id") or data["invoice_id"],
        data.get("original_date") or data["issue_date"],
    )

    def value(amount):
        return Value(
            sign * Decimal(amount),
            data["currency"],
            data["main_currency"],
            Decimal(data["exchange_rate"]),
            at,
        )

    found = []
    for sale in data["sales"]:
        family = sale["family"]
        taxes = [(tax["code"], Decimal(tax["amount"])) for tax in sale["taxes"]]
        if posted:
            total = Decimal(sale["total_ht"]) + sum((amount for _, amount in taxes), ZERO)
            found.append(Element("folio_invoice", value(total), family, party=party, piece=piece))
        else:
            net = value(sale["total_ht"])
            found.append(Element(names[0], net, family, party=party, piece=piece))
        found += [
            Element(
                "folio_invoice_tax" if posted else names[1],
                value(amount),
                family,
                code,
                party=party,
                piece=piece,
            )
            for code, amount in taxes
        ]
    booked = sum((e.value.amount for e in found if e.kind != "folio_invoice_tax"), ZERO)
    if booked != sign * Decimal(data["total"]):
        raise Refused(
            "Le détail par famille et par taxe ne fait pas le total de la pièce.",
            code="CONTENU_INCOHERENT",
        )
    return found


def invoice_issued(event) -> Fact:
    data = event.payload
    day = _day(data["issue_date"])
    return Fact(
        object_id=data["invoice_id"],
        number=data["number"],
        label=f"Facture {data['number']}",
        establishment_id=UUID(data["establishment_id"]),
        day=day,
        amount=Decimal(data["total"]),
        currency=data["currency"],
        journal=SALES,
        elements=_sales(data, 1, _end_of(day)),
        due_on=_day(data["due_date"]) if data["due_date"] else None,
        # RG-IMA-07 : jamais une vente à un client identifié.
        group=GROUP_SALES if data["walk_in"] and not data["charges_posted"] else "",
        outlet=data["sales_point"],
    )


def credit_note_issued(event) -> Fact:
    """La facture en négatif, au taux d'origine ; ce qui était payé redevient une avance."""
    data = event.payload
    original = _day(data["original_date"])
    return Fact(
        object_id=data["invoice_id"],
        number=data["number"],
        label=f"Avoir {data['number']} sur {data['original_number']}",
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["issue_date"]),
        amount=-Decimal(data["total"]),
        currency=data["currency"],
        journal=SALES,
        elements=[*_sales(data, -1, _end_of(original)), *_allocations(data)],
        original_id=data["original_invoice_id"],
        original_day=original,
    )


# Encaissements.


def _allocation(data, main, kind="allocation", **more) -> Element:
    """Une part d'encaissement sur une facture ; négative, elle est rendue au client."""
    return Element(
        kind,
        Value(
            Decimal(data["amount"]),
            data["payment_currency"],
            main,
            Decimal(data["payment_rate"]),
            _moment(data["payment_at"]),
        ),
        party=_party(data["payer"]),
        counter=Value(Decimal(data["invoice_amount"]), data["invoice_currency"], follows=True),
        counter_party=_party(data),
        piece=_payment_piece(data["payer"], data["payment_id"]),
        counter_piece=_invoice_piece(data, data["invoice_id"], data["invoice_date"]),
        **more,
    )


def _allocations(data) -> list[Element]:
    return [_allocation(row, data["main_currency"]) for row in data["allocations"]]


def _payment(data, amount=None) -> Value:
    return Value(
        Decimal(data["amount"] if amount is None else amount),
        data["currency"],
        data["main_currency"],
        Decimal(data["exchange_rate"]),
        _moment(data["received_at"]),
    )


def _method(data) -> dict:
    return {"method": data["method_kind"], "account": data["accounting_account"]}


def _paid(data, *, label, elements, amount, object_id=None, group="") -> Fact:
    return Fact(
        object_id=object_id or data["payment_id"],
        number=data["number"],
        label=f"{label} {data['number']}",
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["business_date"]),
        amount=amount,
        currency=data["currency"],
        journal=TREASURY,
        elements=elements,
        group=group,
        outlet=data["method"] if group else "",
    )


def _received(data, sign=1) -> list[Element]:
    """Ce qui entre avec un encaissement, hors factures réglées : avance, pourboire, monnaie."""
    allocated = sum((Decimal(row["amount"]) for row in data.get("allocations", ())), ZERO)
    left = Decimal(data["amount"]) - (allocated if sign > 0 else ZERO)
    kind = "gift_sale" if data["origin_type"] == GIFT_SALE else "deposit"
    found = [
        Element(name, _payment(data, sign * amount), party=party, piece=piece, **_method(data))
        for name, amount, party, piece in (
            (kind, left, _party(data), _payment_piece(data, data["payment_id"])),
            # Le pourboire est au personnel : le client n'en est pas le tiers.
            ("tip", Decimal(data["tip"]), None, None),
        )
        if amount
    ]
    if change := data["change"]:
        over = Decimal(change["tendered"]) - Decimal(data["amount"]) - Decimal(data["tip"])
        found.append(
            Element(
                "cash_change",
                _payment(data, sign * over),
                counter=Value(
                    sign * Decimal(change["amount"]),
                    change["currency"],
                    at=_moment(data["received_at"]),
                ),
                counter_account=change["accounting_account"],
                **_method(data),
            )
        )
    return found


def payment_validated(event) -> Fact:
    data = event.payload
    settled = [
        _allocation(row, data["main_currency"], "payment", **_method(data))
        for row in data["allocations"]
    ]
    return _paid(
        data,
        label="Encaissement",
        elements=[*settled, *_received(data)],
        amount=Decimal(data["amount"]) + Decimal(data["tip"]),
        group=GROUP_PAYMENTS if data["walk_in"] else "",
    )


def payment_allocated(event) -> Fact | None:
    data = event.payload
    if data["direct"]:
        return None  # Déjà racontée par l'encaissement lui-même.
    fact = _paid(
        data,
        label="Affectation",
        elements=_allocations(data),
        amount=sum((Decimal(row["amount"]) for row in data["allocations"]), ZERO),
    )
    return replace(fact, journal=GENERAL)


def payment_reversed(event) -> Fact:
    """Tout l'encaissement repart ; les factures qu'il réglait redeviennent dues."""
    data = event.payload
    return _paid(
        data,
        label="Contrepassation",
        elements=[*_received(data, -1), *_allocations(data)],
        amount=-Decimal(data["amount"]) - Decimal(data["tip"]),
        object_id=data["operation_id"],
    )


def payment_refunded(event) -> Fact:
    data = event.payload
    amount = -Decimal(data["refunded"])
    return _paid(
        data,
        label="Remboursement",
        elements=[
            Element(
                "deposit",
                _payment(data, amount),
                party=_party(data),
                piece=_payment_piece(data, data["payment_id"]),
                **_method(data),
            ),
        ],
        amount=amount,
        object_id=data["operation_id"],
    )


# Caisse.

MOVES = {
    "depot": ("cash_in", "Espèces ajoutées", 1),
    "retrait": ("cash_out", "Retrait de caisse", -1),
    "depense": ("cash_expense", "Dépense de caisse", -1),
    # Dépense rendue à la caisse : son écriture, en négatif.
    "contrepassation": ("cash_expense", "Dépense rendue", -1),
}


def _cash(kind, amount, row, event) -> Element:
    return Element(
        kind,
        Value(amount, row["currency"], at=event.occurred_at),
        method="especes",
        account=row["accounting_account"],
    )


def cash_moved(event) -> Fact:
    data = event.payload
    kind, label, sign = MOVES[data["kind"]]
    amount = sign * Decimal(data["amount"])
    return Fact(
        object_id=data["movement_id"],
        number=data["reference"][:60],
        label=f"{label} {data['register']} : {data['reason']}"[:200],
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["business_date"]),
        amount=amount,
        currency=data["currency"],
        journal=TREASURY,
        elements=[_cash(kind, amount, data, event)],
    )


def cash_session_validated(event) -> Fact | None:
    data = event.payload
    gaps = [row for row in data["counts"] if Decimal(row["difference"])]
    if not gaps:
        return None
    elements = []
    for row in gaps:
        gap = Decimal(row["difference"])
        kind = "cash_surplus" if gap > 0 else "cash_shortage"
        elements.append(_cash(kind, abs(gap), row, event))
    several = len(gaps) > 1
    return Fact(
        object_id=data["session_id"],
        number=data["register"],
        label=f"Écart de caisse {data['register']} : {data['discrepancy_reason']}"[:200],
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["business_date"]),
        amount=ZERO if several else Decimal(gaps[0]["difference"]),
        currency="" if several else gaps[0]["currency"],
        journal=TREASURY,
        elements=elements,
    )


# Hôtel.


def charge_posted(event) -> Fact:
    """Le produit naît avec la charge, chaque nuit (décision C7)."""
    data = event.payload
    party = _party(data)

    def element(kind, amount, tax=""):
        value = Value(Decimal(amount), data["currency"], at=_moment(data["rate_at"]))
        return Element(kind, value, data["family"], tax, party=party)

    elements = [element("folio_sale", data["total_ht"])]
    elements += [element("folio_tax", tax["amount"], tax["code"]) for tax in data["taxes"]]
    total = Decimal(data["total"])
    if sum((e.value.amount for e in elements), ZERO) != total:
        raise Refused("Les taxes de cette charge ne font pas son total.", code="CONTENU_INCOHERENT")
    return Fact(
        object_id=data["charge_id"],
        number=data["reservation_number"],
        label=f"{data['label']} · {data['reservation_number']}"[:200],
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["operating_date"]),
        amount=total,
        currency=data["currency"],
        journal=SALES,
        elements=elements,
    )


def commission_calculated(event) -> Fact | None:
    data = event.payload
    amount = Decimal(data["change"])
    if not amount:
        return None
    return Fact(
        object_id=data["commission_id"],
        number=data["reservation_number"],
        label=f"Commission {data['customer_name']} · {data['reservation_number']}"[:200],
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["business_date"]),
        amount=amount,
        currency=data["currency"],
        journal=PURCHASES,
        elements=[
            Element(
                "commission",
                Value(amount, data["currency"], at=event.occurred_at),
                party=Party(
                    "socle",
                    data["agency_customer_id"],
                    data["customer_number"],
                    data["customer_name"],
                ),
            )
        ],
    )


TRANSLATORS = {
    "invoice.issued": invoice_issued,
    "credit_note.issued": credit_note_issued,
    "payment.validated": payment_validated,
    "payment.allocated": payment_allocated,
    "payment.reversed": payment_reversed,
    "payment.refunded": payment_refunded,
    "cash_movement.recorded": cash_moved,
    "cash_session.validated": cash_session_validated,
    "charge.posted": charge_posted,
    "commission.calculated": commission_calculated,
}


def translate(event) -> Fact | None:
    """Le fait raconté, ou rien s'il n'a pas d'effet ou l'est déjà par un autre événement."""
    if event.schema_version < COMPLETE:
        raise Refused(
            "Cette pièce date d'avant la comptabilité automatique : son contenu ne suffit pas à "
            "la compter.",
            code="CONTENU_INCOMPLET",
        )
    return TRANSLATORS[event.kind](event)


def outline(event) -> dict:
    """Ce qu'on sait d'une pièce impossible à traduire, pour la montrer et la retrouver."""
    data = event.payload
    day = data.get("issue_date") or data.get("operating_date") or data.get("business_date")
    keys = ("operation_id", "movement_id", "charge_id", "commission_id", "invoice_id")
    number = data.get("number") or data.get("reservation_number") or ""
    found = next((data[key] for key in (*keys, "payment_id", "session_id") if data.get(key)), None)
    return {
        "object_id": found,
        "number": number[:60],
        "label": "",
        "establishment_id": UUID(data["establishment_id"]),
        "day": _day(day) if day else event.occurred_at.date(),
        "amount": Decimal(data.get("total") or data.get("amount") or 0),
        "currency": data.get("currency") or "",
    }

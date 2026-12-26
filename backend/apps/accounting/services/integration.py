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
PENALTY_ORIGINS, GIFT_SALE = ("reservation_penalty", "event_penalty"), "bon_cadeau"
SALES, PURCHASES, TREASURY, GENERAL = "ventes", "achats", "tresorerie", "operations_diverses"
STOCK = "stocks"
GROUP_SALES, GROUP_PAYMENTS, GROUP_STOCK = "ventes", "encaissements", "stocks"
# Dépense de caisse qui règle un achat au marché (Achats, 5.6).
DIRECT_PURCHASE = "purchasing.direct"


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
    stocked: bool = True  # `family` nomme une famille d'articles ; faux : une prestation.
    account: str = ""  # Compte réglé sur le moyen de paiement.
    party: Party | None = None
    counter: Value | None = None
    counter_party: Party | None = None
    counter_account: str = ""
    # Pièces suivies par le lettrage : celle du montant, et celle de sa contrepartie.
    piece: UUID | None = None
    counter_piece: UUID | None = None
    # Taux et base de la taxe, copiés de la pièce ; vides pour un montant fixe.
    tax_rate: Decimal | None = None
    tax_base: Decimal | None = None


@dataclass(frozen=True)
class TaxPart:
    """Part d'une taxe récupérable, dans la devise de la pièce."""

    code: str
    rate: Decimal | None
    base: Decimal | None
    amount: Decimal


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
    # Taxe récupérable d'un achat, par taux.
    taxes: tuple = ()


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


def _rated(tax, net, sign=1) -> tuple:
    """(taux, base) d'une taxe. Une pièce d'avant le lot C-L7 ne donne pas de base : c'est le hors
    taxe de la famille."""
    base = tax.get("base", net)
    if base is None:  # Montant fixe.
        return None, None
    return Decimal(tax["rate"]) if "rate" in tax else None, sign * Decimal(base)


def _parts(data, sign=1) -> tuple:
    return tuple(
        TaxPart(
            row["code"],
            Decimal(row["rate"]),
            sign * Decimal(row["base"]),
            sign * Decimal(row["amount"]),
        )
        for row in data.get("taxes", ())
    )


def _sales(data, sign, at) -> list[Element]:
    """Vente et taxes par famille ; la facture d'un folio solde ses charges déjà comptées."""
    party = _party(data)
    posted = data["charges_posted"]
    penalty = data["origin_type"] in PENALTY_ORIGINS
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
        taxes = [
            (tax["code"], Decimal(tax["amount"]), *_rated(tax, sale["total_ht"], sign))
            for tax in sale["taxes"]
        ]
        if posted:
            total = Decimal(sale["total_ht"]) + sum((row[1] for row in taxes), ZERO)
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
                tax_rate=rate,
                tax_base=base,
            )
            for code, amount, rate, base in taxes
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
    element = _cash(kind, amount, data, event)
    origin = data.get("origin") or {}
    if origin.get("type") == DIRECT_PURCHASE:
        # L'achat a déjà compté la charge : la caisse solde le fournisseur.
        element = replace(
            element,
            kind="supplier_payment",
            party=_supplier(origin),
            piece=UUID(origin["id"]),
        )
    return Fact(
        object_id=data["movement_id"],
        number=data["reference"][:60],
        label=f"{label} {data['register']} : {data['reason']}"[:200],
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["business_date"]),
        amount=amount,
        currency=data["currency"],
        journal=TREASURY,
        elements=[element],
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

    def element(kind, amount, tax="", rate=None, base=None):
        value = Value(Decimal(amount), data["currency"], at=_moment(data["rate_at"]))
        return Element(kind, value, data["family"], tax, party=party, tax_rate=rate, tax_base=base)

    elements = [element("folio_sale", data["total_ht"])]
    elements += [
        element("folio_tax", tax["amount"], tax["code"], *_rated(tax, data["total_ht"]))
        for tax in data["taxes"]
    ]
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


# Achats (7.4). Un montant suivi au 408 porte la commande, ou la facture qu'un avoir soldera ; au
# 401, la facture.


def _supplier(data) -> Party:
    return Party("purchasing", data["supplier_id"], data["supplier_code"], data["supplier_name"])


def _priced(amount, currency, row, day) -> Value:
    """Montant au taux copié sur la pièce."""
    return Value(amount, currency, row["base_currency"], Decimal(row["rate"]), _end_of(day))


def _goods(rows, currency, sign, default) -> list[Element]:
    """Marchandises reçues, ou rendues, à la valeur de la commande : une facture à recevoir."""
    found = []
    for row in rows:
        row = {**default, **row}
        piece, day = UUID(row["piece_id"]), _day(row["day"])
        net = _priced(sign * Decimal(row["net"]), currency, row, day)
        tax = _priced(sign * Decimal(row["tax"]), currency, row, day)
        family = {"family": row["family"], "stocked": row["stocked"]}
        found.append(Element("goods_received", net, **family, piece=piece, counter_piece=piece))
        found.append(Element("goods_received_tax", tax, piece=piece, counter_piece=piece))
    return found


def _bought(
    data, *, number, label, day, amount, elements, object_id, due_on=None, taxes=()
) -> Fact:
    return Fact(
        object_id=object_id,
        number=number[:60],
        label=label[:200],
        establishment_id=UUID(data["establishment_id"]),
        day=day,
        amount=amount,
        currency=data["currency"],
        journal=PURCHASES,
        elements=elements,
        due_on=due_on,
        taxes=taxes,
    )


def _receipt(event, sign, label) -> Fact:
    data, currency = event.payload, event.payload["currency"]
    received = _day(data["received_on"])
    own = {
        "piece_id": data["order_id"],
        "rate": data["exchange_rate"],
        "base_currency": data["base_currency"],
        "day": data["received_on"],
    }
    elements = _goods(data["lines"], currency, sign, own)
    if data["direct_purchase"]:
        elements += _direct(data, own, sign)
    return _bought(
        data,
        number=data["number"],
        label=f"{label} {data['number']} · {data['supplier_name']}",
        day=_day(data["business_date"]),
        amount=sign * Decimal(data["total"]),
        elements=elements,
        object_id=data["receipt_id"],
        due_on=received if data["direct_purchase"] else None,
        taxes=_parts(data, sign),
    )


def _direct(data, own, sign) -> list[Element]:
    """Achat au marché : le reçu vaut facture, au même taux et le même jour."""
    order, day = UUID(own["piece_id"]), _day(own["day"])

    def bill(kind, amount, **more):
        value = _priced(sign * amount, data["currency"], own, day)
        return Element(kind, value, party=_supplier(data), piece=order, **more)

    net = sum((Decimal(row["net"]) for row in data["lines"]), ZERO)
    tax = sum((Decimal(row["tax"]) for row in data["lines"]), ZERO)
    extra = Decimal(data["direct_tax"])
    found = [
        bill("supplier_invoice", net + tax, counter_piece=order),
        bill("supplier_invoice_tax", tax),
        bill("purchase_tax", extra),
        bill("purchase_rounding", Decimal(data["total"]) - net - tax - extra),
    ]
    return [
        replace(element, counter=element.value) if element.kind in CLEARING else element
        for element in found
    ]


# Ces faits soldent une réception au taux de son jour : l'écart est un écart de change.
CLEARING = ("supplier_invoice", "supplier_invoice_tax")


# Et ceux-ci portent la taxe à récupérer.
DEDUCTED = ("supplier_invoice_tax", "purchase_tax")


def goods_received(event) -> Fact:
    return _receipt(event, 1, "Réception")


def receipt_reversed(event) -> Fact:
    return _receipt(event, -1, "Réception annulée")


def _given_back(event, sign, label) -> Fact:
    """Le schéma de la réception, en négatif."""
    data = event.payload
    return _bought(
        data,
        number=data["number"],
        label=f"{label} {data['number']} · {data['supplier_name']}",
        day=_day(data["business_date"]),
        amount=sign * Decimal(data["total"]),
        elements=_goods([*data["lines"], *data["fees"]], data["currency"], sign, {}),
        object_id=data["return_id"],
    )


def goods_returned(event) -> Fact:
    return _given_back(event, -1, "Retour")


def return_reversed(event) -> Fact:
    return _given_back(event, 1, "Retour annulé")


def supplier_invoice_approved(event) -> Fact:
    data = event.payload
    currency, day, invoice = data["currency"], _day(data["invoiced_on"]), UUID(data["invoice_id"])
    own = {"rate": data["exchange_rate"], "base_currency": data["base_currency"]}
    party = _supplier(data)

    def bill(kind, amount, counter=None, counter_piece=None, **more):
        value = _priced(Decimal(amount), currency, own, day)
        return Element(
            kind,
            value,
            party=party,
            piece=invoice,
            counter=(counter or value) if kind in CLEARING else None,
            counter_piece=counter_piece,
            **more,
        )

    elements = []
    for row in data["cleared"]:
        net, tax = Decimal(row["net"]), Decimal(row["tax"])
        for kind, amount in (("supplier_invoice", net + tax), ("supplier_invoice_tax", tax)):
            counter = _priced(amount, currency, row, _day(row["day"]))
            elements.append(bill(kind, amount, counter, UUID(row["piece_id"])))
    for row in data["direct"]:
        # Facturé sans livraison : l'achat et sa facture à recevoir naissent et se soldent ici.
        elements += _goods(
            [row], currency, 1, {**own, "piece_id": data["invoice_id"], "day": data["invoiced_on"]}
        )
        elements.append(bill("supplier_invoice", row["net"], counter_piece=invoice))
    elements += [
        bill("purchase_variance", row["net"], family=row["family"], stocked=row["stocked"])
        for row in data["variances"]
    ]
    elements += [
        # Avoir attendu : dû par le fournisseur, au 408, jusqu'à ce qu'il arrive.
        bill("supplier_invoice", data["awaited"], counter_piece=invoice),
        bill("supplier_invoice_tax", data["awaited_tax"]),
        bill("purchase_tax", data["direct_tax"]),
        bill("purchase_rounding", data["rounding"]),
    ]
    return _bought(
        data,
        number=data["number"],
        label=f"Facture {data['number']} · {data['supplier_name']}",
        day=day,
        amount=Decimal(data["total"]),
        elements=elements,
        object_id=data["invoice_id"],
        due_on=_day(data["due_on"]),
        taxes=_parts(data),
    )


def supplier_credit_note_approved(event) -> Fact:
    """Au taux de la facture corrigée : l'avoir n'a pas d'écart de change propre."""
    data = event.payload
    own = {"rate": data["invoice_rate"], "base_currency": data["base_currency"]}
    invoice, day = UUID(data["invoice_id"]), _day(data["invoiced_on"])
    # Ce qui dépasse l'attente, sans famille d'articles.
    apart = {"family": "", "stocked": False}
    elements = []
    for kind, amount, more in (
        ("supplier_invoice", -Decimal(data["cleared"]), {}),
        ("supplier_invoice_tax", -Decimal(data["cleared_tax"]), {}),
        ("supplier_discount", Decimal(data["discount"]), {}),
        ("purchase_tax", -Decimal(data["direct_tax"]), {}),
        ("purchase_variance", Decimal(data["variance"]), apart),
        ("purchase_rounding", Decimal(data["rounding"]), {}),
    ):
        value = _priced(amount, data["currency"], own, day)
        elements.append(
            Element(
                kind,
                value,
                party=_supplier(data),
                piece=invoice,
                counter=value if kind in CLEARING else None,
                counter_piece=invoice,
                **more,
            )
        )
    return _bought(
        data,
        number=data["number"],
        label=f"Avoir {data['number']} sur {data['invoice_number']} · {data['supplier_name']}",
        day=_day(data["credited_on"]),
        amount=-Decimal(data["total"]),
        elements=elements,
        object_id=data["credit_note_id"],
        taxes=_parts(data, -1),
    )


# Stock.

CAUSES = {
    "entree": ("stock_entry", "Entrée en stock"),
    "sortie": ("stock_exit", "Sortie de stock"),
    "perte": ("stock_loss", "Perte de stock"),
    "manquant": ("stock_shortage", "Manquant à l'inventaire"),
    "excedent": ("stock_surplus", "Excédent à l'inventaire"),
}


def stock_moved(event) -> Fact:
    data = event.payload
    lines = data["lines"]
    label = " · ".join(
        filter(None, (CAUSES[lines[0]["cause"]][1], data["reference"], data["reason"]))
    )
    return Fact(
        object_id=data["movement_id"],
        number=data["reference"][:60],
        label=label[:200],
        establishment_id=UUID(data["establishment_id"]),
        day=_day(data["business_date"]),
        amount=sum((Decimal(row["value"]) for row in lines), ZERO),
        currency=data["currency"],
        journal=STOCK,
        elements=[
            Element(
                CAUSES[row["cause"]][0],
                Value(Decimal(row["value"]), data["currency"], at=event.occurred_at),
                row["family"],
            )
            for row in lines
        ],
        group=GROUP_STOCK if data["automatic"] else "",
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
    "purchasing.goods_received": goods_received,
    "purchasing.receipt_reversed": receipt_reversed,
    "purchasing.goods_returned": goods_returned,
    "purchasing.return_reversed": return_reversed,
    "purchasing.supplier_invoice_approved": supplier_invoice_approved,
    "purchasing.supplier_credit_note_approved": supplier_credit_note_approved,
    "inventory.stock_moved": stock_moved,
}
# Jour et identifiant d'une pièce illisible, du plus précis au plus général.
DAYS = ("issue_date", "operating_date", "business_date", "credited_on", "invoiced_on")
MORE_DAYS = ("received_on", "returned_on")
KEYS = ("operation_id", "movement_id", "charge_id", "commission_id", "credit_note_id")
MORE_KEYS = ("return_id", "receipt_id", "invoice_id", "payment_id", "session_id")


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
    day = next((data[key] for key in (*DAYS, *MORE_DAYS) if data.get(key)), None)
    number = data.get("number") or data.get("reservation_number") or ""
    found = next((data[key] for key in (*KEYS, *MORE_KEYS) if data.get(key)), None)
    return {
        "object_id": found,
        "number": number[:60],
        "label": "",
        "establishment_id": UUID(data["establishment_id"]),
        "day": _day(day) if day else event.occurred_at.date(),
        "amount": Decimal(data.get("total") or data.get("amount") or 0),
        "currency": data.get("currency") or "",
    }

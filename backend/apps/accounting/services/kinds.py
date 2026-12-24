"""Natures de fait qu'une règle sait compter, et règles proposées au départ (sections 7.2 et 7.3).

Une pièce se découpe en faits : une facture donne une vente et ses taxes par famille. Chaque fait
cherche sa règle. Les comptes proposés sont ceux des schémas validés par le comptable ; là où ils
ne tranchent pas, la ligne reste sans compte et la règle ne peut pas se publier.
"""

from dataclasses import dataclass

DEBIT, CREDIT = "debit", "credit"
MAIN, COUNTER = "montant", "contrepartie"
FAMILY, TAX, METHOD = "family", "tax", "method"
SALE_DEFAULTS = {  # Famille du profil pays : compte de produit, service.
    "hebergement": ("706", "HEB"),
    "restauration": ("702", "RES"),
    "boissons": ("701", "RES"),
    "services": ("706", "AUT"),
    "divers": ("707", "AUT"),
}
# 4432 pour une prestation de services, 4431 pour une vente (exemple 7.3).
SERVICE_FAMILIES = ("hebergement", "services")
TREASURY = {  # Moyen de paiement : compte proposé.
    "especes": "571",
    "carte": "515",
    "mobile_money": "552",
    "cheque": "513",
    "virement": "521",
    "bon_cadeau": "",
}


@dataclass(frozen=True)
class Kind:
    code: str
    label: str
    conditions: tuple[str, ...] = ()
    uses_method: bool = False  # Une ligne peut prendre le compte du moyen de paiement.
    uses_counter: bool = False  # L'autre pièce peut être dans une autre devise.
    single: bool = False  # La règle ne donne qu'un compte, pas une écriture.


KINDS = {
    kind.code: kind
    for kind in (
        Kind("folio_sale", "Charge de folio, hors taxe", (FAMILY,)),
        Kind("folio_tax", "Taxe d'une charge de folio", (FAMILY, TAX)),
        Kind("folio_invoice", "Facture d'un folio", (FAMILY,)),
        Kind("folio_invoice_tax", "Taxe devenue due à la facture du folio", (FAMILY, TAX)),
        Kind("sale", "Vente facturée, hors taxe", (FAMILY,)),
        Kind("sale_tax", "Taxe d'une vente facturée", (FAMILY, TAX)),
        Kind("penalty", "Pénalité d'annulation, hors taxe"),
        Kind("penalty_tax", "Taxe d'une pénalité d'annulation", (TAX,)),
        Kind("treasury", "Compte d'un moyen de paiement", (METHOD,), single=True),
        Kind("payment", "Paiement d'une facture", (METHOD,), True, True),
        Kind("deposit", "Acompte ou avance reçue", (METHOD,), True),
        Kind("allocation", "Avance affectée à une facture", (), False, True),
        Kind("tip", "Pourboire pour le personnel", (METHOD,), True),
        Kind("gift_sale", "Bon cadeau vendu", (METHOD,), True),
        Kind("cash_change", "Monnaie rendue dans une autre devise", (), True, True),
        Kind("cash_shortage", "Écart de caisse, manquant", (), True),
        Kind("cash_surplus", "Écart de caisse, excédent", (), True),
        Kind("cash_out", "Retrait de caisse, vers la banque", (), True),
        Kind("cash_in", "Espèces ajoutées à la caisse", (), True),
        Kind("cash_expense", "Dépense de petite caisse", (), True),
        Kind("commission", "Commission d'agence due"),
        Kind("rounding_loss", "Écart d'arrondi ou de monnaie rendue, perte", single=True),
        Kind("rounding_gain", "Écart d'arrondi ou de monnaie rendue, gain", single=True),
        # Calculés au lettrage (10.3 et 8.2).
        Kind("exchange_loss", "Écart de change au règlement, perte", single=True),
        Kind("exchange_gain", "Écart de change au règlement, gain", single=True),
        Kind("settlement_loss", "Petit écart de règlement, perte", single=True),
        Kind("settlement_gain", "Petit écart de règlement, gain", single=True),
    )
}


@dataclass(frozen=True)
class Line:
    side: str
    account: str = ""  # Vide : au comptable de choisir.
    department: str = ""
    method: bool = False
    amount: str = MAIN


@dataclass(frozen=True)
class Proposal:
    kind: str
    lines: tuple[Line, ...]
    family: str = ""
    tax: str = ""
    method: str = ""


CASH = Line(DEBIT, method=True), Line(CREDIT, method=True)


def _pair(kind, debit, credit, department="", **conditions) -> Proposal:
    def line(side, number):
        return Line(side, number, department if not number or number[0] in "67" else "")

    return Proposal(kind, (line(DEBIT, debit), line(CREDIT, credit)), **conditions)


def proposals(families, vat, others) -> list[Proposal]:
    """`vat` : codes de TVA du profil pays ; `others` : les autres taxes de l'organisation."""
    found = []
    for family in families:
        if family in SALE_DEFAULTS:
            income, department = SALE_DEFAULTS[family]
            found.append(_pair("folio_sale", "4181", income, department, family=family))
            found.append(_pair("sale", "411", income, department, family=family))
    found.append(_pair("folio_invoice", "411", "4181"))
    for tax in vat:
        found.append(_pair("folio_tax", "4181", "4435", tax=tax))
        for family in ("", *(f for f in SERVICE_FAMILIES if f in families)):
            due = "4432" if family else "4431"
            found.append(_pair("folio_invoice_tax", "4435", due, tax=tax, family=family))
            found.append(_pair("sale_tax", "411", due, tax=tax, family=family))
        found.append(_pair("penalty_tax", "411", "", tax=tax))
    for tax in others:
        # Taxe de séjour : due dès la charge, au compte fixé avec le comptable (7.2).
        found.append(_pair("folio_tax", "4181", "", tax=tax))
        found.append(Proposal("folio_invoice_tax", (), tax=tax))
        found.append(_pair("sale_tax", "411", "", tax=tax))
        found.append(_pair("penalty_tax", "411", "", tax=tax))
    found.append(_pair("penalty", "411", "", "HEB"))
    found += [
        Proposal("treasury", (Line(DEBIT, number),), method=method)
        for method, number in TREASURY.items()
    ]
    into, out = CASH
    found += [
        Proposal("payment", (into, Line(CREDIT, "411", amount=COUNTER))),
        Proposal("deposit", (into, Line(CREDIT, "4191"))),
        Proposal("allocation", (Line(DEBIT, "4191"), Line(CREDIT, "411", amount=COUNTER))),
        Proposal("tip", (into, Line(CREDIT, "42"))),
        Proposal("gift_sale", (into, Line(CREDIT))),
        Proposal("cash_change", (into, Line(CREDIT, method=True, amount=COUNTER))),
        Proposal("cash_shortage", (Line(DEBIT, "658", "ADM"), out)),
        Proposal("cash_surplus", (into, Line(CREDIT, "758", "ADM"))),
        Proposal("cash_out", (Line(DEBIT, "585"), out)),
        Proposal("cash_in", (into, Line(CREDIT, "585"))),
        Proposal("cash_expense", (Line(DEBIT), out)),
        _pair("commission", "6322", "408", "VEN"),
        Proposal("rounding_loss", (Line(DEBIT, "658", "ADM"),)),
        Proposal("rounding_gain", (Line(CREDIT, "758", "ADM"),)),
        Proposal("exchange_loss", (Line(DEBIT, "656", "ADM"),)),
        Proposal("exchange_gain", (Line(CREDIT, "756", "ADM"),)),
        Proposal("settlement_loss", (Line(DEBIT, "658", "ADM"),)),
        Proposal("settlement_gain", (Line(CREDIT, "758", "ADM"),)),
    ]
    return found

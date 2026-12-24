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
UNSTOCKED = "non_stocke"  # Prestation, ou article jamais entré en stock.
# Nature d'une famille d'articles (7.4) : achat, stock, variation, service. « / » : le premier de
# ces comptes que le plan contient.
NATURES = {
    "marchandises": ("601", "31", "6031/603", "RES"),
    "matieres": ("602", "32", "6032/603", "RES"),
    "fournitures": ("604", "33", "6033/603", "HEB"),
    UNSTOCKED: ("605", "", "", "ADM"),
}


@dataclass(frozen=True)
class Kind:
    code: str
    label: str
    conditions: tuple[str, ...] = ()
    uses_method: bool = False  # Une ligne peut prendre le compte du moyen de paiement.
    uses_counter: bool = False  # L'autre pièce peut être dans une autre devise.
    single: bool = False  # La règle ne donne qu'un compte, pas une écriture.
    # Sa condition « famille » est la nature d'une famille d'articles, pas une famille de vente.
    natures: bool = False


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
        # Achats et stock (7.4).
        Kind("goods_received", "Achat reçu, valeur de commande", (FAMILY,), natures=True),
        Kind("goods_received_tax", "Taxe d'un achat reçu, à récupérer"),
        Kind("supplier_invoice", "Facture fournisseur, part déjà reçue", (), False, True),
        Kind("supplier_invoice_tax", "Taxe d'une facture fournisseur, part reçue", (), False, True),
        Kind("purchase_tax", "Taxe facturée hors réception"),
        Kind("purchase_variance", "Écart de prix d'achat accepté", (FAMILY,), natures=True),
        Kind("supplier_discount", "Remise d'un fournisseur hors facture"),
        Kind("purchase_rounding", "Arrondi d'une facture fournisseur"),
        Kind("supplier_payment", "Achat direct payé en caisse", (METHOD,), True),
        Kind("stock_entry", "Entrée en stock", (FAMILY,), natures=True),
        Kind("stock_exit", "Sortie de stock", (FAMILY,), natures=True),
        Kind("stock_loss", "Perte de stock", (FAMILY,), natures=True),
        Kind("stock_shortage", "Manquant à l'inventaire", (FAMILY,), natures=True),
        Kind("stock_surplus", "Excédent à l'inventaire", (FAMILY,), natures=True),
        # Frais et règlements (8.3 et 8.4).
        Kind("expense_tax", "Taxe récupérable d'une facture de frais", (TAX,), single=True),
        Kind("supplier_advance", "Avance versée à un fournisseur", single=True),
        Kind("withholding", "Retenue à la source sur un règlement", single=True),
        Kind("rounding_loss", "Écart d'arrondi ou de monnaie rendue, perte", single=True),
        Kind("rounding_gain", "Écart d'arrondi ou de monnaie rendue, gain", single=True),
        # Calculés au lettrage (10.3 et 8.2).
        Kind("exchange_loss", "Écart de change au règlement, perte", single=True),
        Kind("exchange_gain", "Écart de change au règlement, gain", single=True),
        Kind("settlement_loss", "Petit écart de règlement, perte", single=True),
        Kind("settlement_gain", "Petit écart de règlement, gain", single=True),
        # Banque et taxes (9.2 et 10.4).
        Kind("bank_fee", "Commission de banque ou d'opérateur", single=True),
        Kind("tax_due", "Taxe due, d'une déclaration arrêtée", single=True),
        Kind("tax_credit", "Crédit de taxe à reporter", single=True),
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


def _purchases() -> list[Proposal]:
    """Achats en inventaire permanent (7.4). L'écart de prix et la remise attendent le compte que
    le comptable choisira."""
    found = []
    for nature, (bought, stock, change, department) in NATURES.items():
        found.append(_pair("goods_received", bought, "408", department, family=nature))
        found.append(_pair("purchase_variance", "", "401", department, family=nature))
        if stock:
            for kind, into in (
                ("stock_entry", True),
                ("stock_surplus", True),
                ("stock_exit", False),
                ("stock_loss", False),
                ("stock_shortage", False),
            ):
                pair = (stock, change) if into else (change, stock)
                found.append(_pair(kind, *pair, department, family=nature))
    return [
        *found,
        _pair("goods_received_tax", "4455", "408"),
        Proposal("supplier_invoice", (Line(DEBIT, "408", amount=COUNTER), Line(CREDIT, "401"))),
        Proposal(
            "supplier_invoice_tax", (Line(DEBIT, "4452"), Line(CREDIT, "4455", amount=COUNTER))
        ),
        _pair("purchase_tax", "4452", "401"),
        _pair("supplier_discount", "401", "", "ADM"),
        _pair("purchase_rounding", "658", "401", "ADM"),
        Proposal("supplier_payment", (Line(DEBIT, "401"), Line(CREDIT, method=True))),
        Proposal("expense_tax", (Line(DEBIT, "4454"),)),
        Proposal("supplier_advance", (Line(DEBIT, "4091"),)),
        Proposal("withholding", (Line(CREDIT, "447"),)),
    ]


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
        *_purchases(),
        Proposal("rounding_loss", (Line(DEBIT, "658", "ADM"),)),
        Proposal("rounding_gain", (Line(CREDIT, "758", "ADM"),)),
        Proposal("exchange_loss", (Line(DEBIT, "656", "ADM"),)),
        Proposal("exchange_gain", (Line(CREDIT, "756", "ADM"),)),
        Proposal("settlement_loss", (Line(DEBIT, "658", "ADM"),)),
        Proposal("settlement_gain", (Line(CREDIT, "758", "ADM"),)),
        Proposal("bank_fee", (Line(DEBIT, "631", "ADM"),)),
        Proposal("tax_due", (Line(CREDIT, "4441"),)),
        Proposal("tax_credit", (Line(DEBIT, "4449"),)),
    ]
    return found

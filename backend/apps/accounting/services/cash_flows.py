"""Tableau des flux de trésorerie, calculé depuis les écritures validées (section 13.1).

Chaque écriture est équilibrée : ce qui entre en classe 5 égale ce que les autres comptes ont
bougé. Chaque compte hors trésorerie rejoint donc une ligne du tableau, et la somme retombe
toujours sur la variation de trésorerie, sans ajustement. Le classement est une proposition de
Nodinno d'après le modèle SYSCOHADA révisé, à valider par le comptable (décision 0078).
"""

from django.db.models import F, Sum

from ..models import Entry, FiscalYear
from . import reports
from .reports import BOOKED, SETTLING, ZERO

ITEM, TOTAL = "poste", "total"
# (code, intitulé, codes additionnés).
LINES = (
    ("ZA", "Trésorerie nette à l'ouverture", None),
    ("FA", "Capacité d'autofinancement", ()),
    ("FB", "Variation de l'actif et du passif hors activités ordinaires", ()),
    ("FC", "Variation des stocks", ()),
    ("FD", "Variation des créances", ()),
    ("FE", "Variation du passif circulant", ()),
    ("ZB", "Flux des activités opérationnelles", ("FA", "FB", "FC", "FD", "FE")),
    ("FF", "Acquisitions d'immobilisations incorporelles", ()),
    ("FG", "Acquisitions d'immobilisations corporelles", ()),
    ("FH", "Acquisitions d'immobilisations financières", ()),
    ("FI", "Cessions d'immobilisations", ()),
    ("ZC", "Flux des activités d'investissement", ("FF", "FG", "FH", "FI")),
    ("FK", "Augmentations de capital par apports nouveaux", ()),
    ("FL", "Subventions d'investissement reçues", ()),
    ("FM", "Prélèvements sur le capital", ()),
    ("FN", "Dividendes versés et mouvements des réserves", ()),
    ("ZD", "Flux provenant des capitaux propres", ("FK", "FL", "FM", "FN")),
    ("FO", "Emprunts et autres dettes financières", ()),
    ("FQ", "Remboursements des emprunts et autres dettes financières", ()),
    ("ZE", "Flux provenant des capitaux étrangers", ("FO", "FQ")),
    ("ZF", "Flux des activités de financement", ("ZD", "ZE")),
    ("ZG", "Variation de la trésorerie nette", ("ZB", "ZC", "ZF")),
    ("ZH", "Trésorerie nette à la clôture", ("ZA", "ZG")),
)
# Début du numéro : ligne, ou (ligne des débits, ligne des crédits). Le plus long l'emporte.
RULES = {
    "6": "FA", "7": "FA", "8": "FA", "82": "FI",
    # Sans mouvement d'argent : l'écriture en face est une charge ou un produit.
    "28": "FA", "29": "FA", "39": "FA", "49": "FA", "15": "FA", "19": "FA",
    # Le coût d'un bien sorti s'annule avec ses amortissements et sa valeur comptable.
    "2": ("FG", "FA"), "20": ("FF", "FA"), "21": ("FF", "FA"), "26": ("FH", "FA"),
    "27": ("FH", "FH"), "25": "FG", "404": "FG", "481": "FG", "482": "FG",
    "485": "FI", "414": "FI", "48": "FB",
    "3": "FC",
    "41": "FD", "419": "FE", "409": "FD", "40": "FE", "42": "FE", "43": "FE", "44": "FE",
    "445": "FD", "45": "FE", "46": "FE", "47": "FE", "476": "FD", "478": "FD", "18": "FE",
    "10": ("FM", "FK"), "109": "FK", "461": "FK", "467": "FK",
    "14": ("FA", "FL"),
    "11": "FN", "12": "FN", "13": "FN", "465": "FN",
    "16": ("FQ", "FO"), "17": ("FQ", "FO"), "181": ("FQ", "FO"), "182": ("FQ", "FO"),
    "183": ("FQ", "FO"), "184": ("FQ", "FO"),
}  # fmt: skip


def _line(number, credit) -> str:
    for size in range(len(number), 0, -1):
        if rule := RULES.get(number[:size]):
            return rule if isinstance(rule, str) else rule[credit]
    return ""


def _treasury(rows):
    return rows.filter(account__number__startswith="5")


def _net(rows):
    return rows.aggregate(net=Sum(F("debit") - F("credit")))["net"] or ZERO


def _compute(ledger, start, end, sites) -> dict:
    """{ligne: {montant, comptes}} de la période."""
    rows = reports.lines(ledger, sites).filter(BOOKED).exclude(SETTLING)
    # La balance reprise de l'ancien système est une ouverture, pas un flux.
    carried = rows.filter(entry__origin=Entry.Origin.OPENING, entry__entry_date__lte=end)
    before = rows.exclude(entry__origin=Entry.Origin.OPENING).filter(entry__entry_date__lt=start)
    moves = (
        rows.exclude(entry__origin=Entry.Origin.OPENING)
        .filter(entry__entry_date__range=(start, end))
        .exclude(account__number__startswith="5")
    )
    found = {"ZA": {"amount": _net(_treasury(before)) + _net(_treasury(carried)), "accounts": {}}}
    unknown = set()
    keys = {"pk": F("account_id"), "number": F("account__number"), "name": F("account__label")}
    sums = moves.order_by().values(**keys).annotate(debits=Sum("debit"), credits=Sum("credit"))
    for row in sums.order_by("number"):
        for credit, amount in ((False, -row["debits"]), (True, row["credits"])):
            code = _line(row["number"], credit)
            if not code:
                unknown.add(row["number"])
                continue
            cell = found.setdefault(code, {"amount": ZERO, "accounts": {}})
            cell["amount"] += amount
            key = (row["pk"], row["number"], row["name"])
            cell["accounts"][key] = cell["accounts"].get(key, ZERO) + amount
    closing = _net(_treasury(rows.filter(entry__entry_date__lte=end)))
    return {"cells": found, "closing": closing, "unknown": sorted(unknown)}


def _filled(cells) -> dict:
    parts = {code: sums for code, _, sums in LINES}

    def value(code):
        if parts[code]:
            return sum((value(part) for part in parts[code]), ZERO)
        return cells.get(code, {}).get("amount", ZERO)

    return {code: value(code) for code in parts}


def compute(ledger, *, start, end, sites) -> dict:
    """Le tableau, avec l'exercice précédent s'il est tenu ici."""
    from .statements import year_before

    reports.year_of(ledger, start, end)
    now = _compute(ledger, start, end, sites)
    amounts, old = _filled(now["cells"]), None
    before = (year_before(start), year_before(end))
    if FiscalYear.objects.filter(
        ledger=ledger, kept_from__lte=before[0], ends_on__gte=before[1]
    ).exists():
        old = _filled(_compute(ledger, *before, sites)["cells"])
    problems = []
    if now["unknown"]:
        problems.append({"code": "COMPTE_SANS_LIGNE", "detail": ", ".join(now["unknown"])})
    if gap := amounts["ZH"] - now["closing"]:
        problems.append({"code": "FLUX_INCOHERENT", "detail": str(gap)})
    return {
        "rows": [
            {
                "code": code,
                "label": label,
                "kind": TOTAL if sums or sums is None else ITEM,
                "amount": amounts[code],
                "previous": old and old[code],
                "accounts": [
                    {"account_id": pk, "number": number, "label": name, "amount": amount}
                    for (pk, number, name), amount in now["cells"]
                    .get(code, {"accounts": {}})["accounts"]
                    .items()
                    if amount
                ],
            }
            for code, label, sums in LINES
        ],
        "problems": problems,
    }

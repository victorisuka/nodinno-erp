"""Import du plan de comptes depuis un CSV : simulé d'abord, écrit ensuite (4.1, étape 3).

Nodinno ne livre pas de liste « officielle » (décision 0070, K1) : le comptable fournit le plan
de l'édition officielle. Un second import propose ses différences, sans toucher à un dossier
actif (RG-PLC-07).
"""

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, csv_files
from apps.socle.models import Currency

from ..models import Account, Ledger
from . import accounts, common

MAX_BYTES, MAX_LINES = 2 * 1024 * 1024, 5000
CODE = "IMPORT_INVALIDE"
HEADERS = {
    "number": ("numéro", "numero", "n°", "compte", "code"),
    "label": ("intitulé", "intitule", "libellé", "libelle", "nom"),
    "nature": ("nature",),
    "is_control": ("collectif",),
    "is_matchable": ("lettrable",),
    "is_reconcilable": ("à rapprocher", "a rapprocher", "rapprochement"),
    "is_reserved": ("réservé", "reserve"),
    "currency": ("devise",),
}
CREATED, SAME, CHANGED, DIFFERENT, IGNORED, ERROR = (
    "a_creer",
    "inchange",
    "a_modifier",
    "different",
    "ignore",
    "erreur",
)
YES, NO = {"oui", "o", "1", "x", "vrai"}, {"non", "n", "0", "faux"}
FIELDS = ("label", "nature", *accounts.FLAGS, "currency")


def _lines(content) -> list[dict]:
    if len(content) > MAX_BYTES:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code=CODE)
    if content.startswith(b"PK"):
        raise Refused("Enregistrez le classeur au format CSV, puis importez-le.", code=CODE)
    rows = csv_files.rows(content)
    columns = csv_files.columns(rows[0], HEADERS) if rows else {}
    if not {"number", "label"} <= set(columns):
        raise Refused(
            "La première ligne doit nommer les colonnes, dont « numéro » et « intitulé ».",
            code=CODE,
        )
    lines = []
    for rank, row in enumerate(rows[1:], start=2):
        if any(cell.strip() for cell in row):
            cells = {
                name: row[columns[name]].strip()
                if name in columns and columns[name] < len(row)
                else ""
                for name in HEADERS
            }
            lines.append({"line": rank, **cells})
    if not lines:
        raise Refused("Le fichier ne contient aucun compte.", code=CODE)
    if len(lines) > MAX_LINES:
        raise Refused(f"{MAX_LINES} comptes au plus par fichier.", code=CODE)
    return lines


def _values(row, currencies) -> dict:
    """Valeurs d'une ligne ; seules les colonnes remplies l'emportent sur les propositions."""
    number = row["number"]
    if not accounts.NUMBER.fullmatch(number):
        raise Refused("Numéro invalide : de 2 à 12 chiffres, commençant par 1 à 8.")
    if not row["label"] or len(row["label"]) > 200:
        raise Refused("Intitulé absent, ou de plus de 200 caractères.")
    values = {
        "label": row["label"],
        "nature": accounts.natural(number),
        "currency": "",
        **accounts.suggested(number),
    }
    if row["nature"]:
        values["nature"] = row["nature"].casefold()
        if values["nature"] not in Account.Nature.values:
            raise Refused(f"Nature inconnue : {row['nature']} (bilan, charge ou produit).")
    for flag in accounts.FLAGS:
        answer = row[flag].casefold()
        if answer:
            if answer not in YES | NO:
                raise Refused(f"Répondez par oui ou non, pas « {row[flag]} ».")
            values[flag] = answer in YES
    if row["currency"]:
        values["currency"] = row["currency"].upper()
        if values["currency"] not in currencies:
            raise Refused(f"Devise inconnue : {row['currency']}.")
    return values


def _given(row) -> set:
    return {name for name in FIELDS if row[name]}


def run(ledger_id, content, *, confirm=False) -> list[dict]:
    """[{"line", "number", "label", "status", "message"}]. Sans `confirm`, rien n'est gardé."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        active = ledger.status == Ledger.Status.ACTIVE
        known = {row.number: row for row in Account.objects.filter(ledger=ledger)}
        currencies = set(Currency.objects.values_list("code", flat=True))
        report, fresh, edited, seen = [], [], [], set()
        owner = {"organisation_id": current().organisation_id, "created_by_id": current().user_id}
        for row in _lines(content):
            number, message = row["number"], ""
            try:
                if len(number) == 1 and number.isdigit():
                    status = IGNORED  # Titre d'une classe : elles sont fixes.
                elif number.startswith("9"):
                    status, message = IGNORED, "La classe 9 n'est pas tenue : voir les axes."
                else:
                    values = _values(row, currencies)
                    if number in seen:
                        raise Refused("Ce numéro figure déjà plus haut dans le fichier.")
                    seen.add(number)
                    status, message = _plan(known.get(number), row, values, active)
                    if status == CREATED:
                        fresh.append(
                            Account(
                                ledger=ledger, number=number, is_standard=True, **values, **owner
                            )
                        )
                    elif status == CHANGED:
                        edited.append((known[number], {f: values[f] for f in _given(row)}))
            except Refused as error:
                status, message = ERROR, str(error.detail)
            report.append(
                {
                    "line": row["line"],
                    "number": number[:20],
                    "label": row["label"][:200],
                    "status": status,
                    "message": message,
                }
            )
        if confirm:
            Account.objects.bulk_create(fresh, batch_size=500)
            for account, values in edited:
                for field, value in values.items():
                    setattr(account, field, value)
                account.version += 1
                account.save()
            accounts.attach(ledger)
            _check_journals(ledger)
            accounts.check_splits(ledger)
            counts = {"created": len(fresh), "changed": len(edited)}
            audit.record("account.import", ledger, after=counts)
            common.changed()
    return report


def _plan(account, row, values, active) -> tuple[str, str]:
    if account is None:
        return CREATED, ""
    if not account.is_standard:
        raise Refused("Vous avez déjà ajouté un compte à ce numéro.")
    gaps = [f for f in sorted(_given(row)) if getattr(account, f) != values[f]]
    if not gaps:
        return SAME, ""
    if active:
        return DIFFERENT, f"Reste « {account.label} » : le dossier est actif."
    return CHANGED, f"Remplace « {account.label} »."


def _check_journals(ledger) -> None:
    """Un import ne subdivise pas le compte d'un journal de trésorerie."""
    for journal in ledger.journals.filter(status="actif", account__isnull=False):
        accounts.check_postable(journal.account)

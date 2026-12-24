"""Plan de comptes (EF-ACC-01, sections 4.2 et 4.4).

Un compte normalisé vient du plan officiel importé : son numéro et son intitulé sont verrouillés.
Un compte ajouté prolonge un compte normalisé et en reprend la nature.
"""

import re

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.models import Currency

from ..models import Account, Entry, EntryLine, Journal
from . import common

Status, Nature = Account.Status, Account.Nature
NUMBER = re.compile(r"[1-8][0-9]{1,11}")
# Comptes que les spécifications tiennent par tiers (8.1) ou rapprochent d'un relevé (9.1).
CONTROL = ("401", "411", "4162", "421", "422", "481")
# Suivis par pièce sans être tenus par tiers : une avance se solde à son affectation, une facture
# à recevoir quand elle arrive.
# Comptes de passage : chèques et cartes à encaisser, virements internes ; ils reviennent à
# zéro (9.1).
CLEARING = ("513", "515", "585")
MATCHABLE = (*CONTROL, "4191", "4091", "408", *CLEARING)
RECONCILABLE = ("521", "552")
FLAGS = ("is_control", "is_matchable", "is_reconcilable", "is_reserved")


def natural(number) -> str:
    """Nature d'après la classe ; en classe 8, impair : charges, pair : produits."""
    if number[0] == "6":
        return Nature.EXPENSE
    if number[0] == "7":
        return Nature.INCOME
    if number[0] == "8":
        return Nature.EXPENSE if int(number[1]) % 2 else Nature.INCOME
    return Nature.BALANCE


def suggested(number) -> dict:
    """Réglages proposés ; chacun se corrige sur la fiche du compte."""
    control = number.startswith(CONTROL)
    return {
        "is_control": control,
        "is_matchable": number.startswith(MATCHABLE),
        "is_reconcilable": number.startswith(RECONCILABLE),
    }


def _prefixes(number):
    return [number[:size] for size in range(len(number) - 1, 1, -1)]


def attach(ledger) -> None:
    """Rattache chaque compte au plus long compte dont il prolonge le numéro."""
    rows = {row.number: row for row in Account.objects.filter(ledger=ledger)}
    moved = []
    for number, row in rows.items():
        parent = next((rows[p] for p in _prefixes(number) if p in rows), None)
        if row.parent_id != (parent.pk if parent else None):
            row.parent = parent
            moved.append(row)
    Account.objects.bulk_update(moved, ["parent"], batch_size=500)


def with_children(rows):
    """Annote `subdivided` : un compte subdivisé ne reçoit plus d'écriture (RG-PLC-03)."""
    from django.db.models import Exists, OuterRef

    children = Account.objects.filter(parent=OuterRef("pk")).exclude(status=Status.ARCHIVED)
    return rows.annotate(subdivided=Exists(children))


def check_postable(account) -> None:
    if account.status != Status.ACTIVE:
        raise Refused(f"Le compte {account.number} n'est pas actif.", code="COMPTE_FERME")
    if account.children.exclude(status=Status.ARCHIVED).exists():
        raise Refused(
            f"Le compte {account.number} est subdivisé : choisissez un de ses sous-comptes.",
            code="COMPTE_SUBDIVISE",
        )


def _held(account) -> None:
    """Un journal actif tient ce compte : il ne peut ni se fermer, ni se subdiviser."""
    journal = Journal.objects.filter(account=account, status=Journal.Status.ACTIVE).first()
    if journal:
        raise Refused(
            f"Le compte {account.number} est celui du journal {journal.code}.",
            code="COMPTE_UTILISE",
        )


def check_idle(account) -> None:
    """Un compte se subdivise, se ferme ou s'archive sans solde ni brouillard (RG-PLC-03, 04)."""
    if EntryLine.objects.filter(account=account, entry__status__in=Entry.DRAFTS).exists():
        raise Refused(
            f"Le compte {account.number} figure dans une écriture en brouillard.",
            code="COMPTE_UTILISE",
        )
    lines = EntryLine.objects.filter(account=account, entry__status__in=Entry.BOOKED)
    if common.balance(lines):
        raise Refused(
            f"Le compte {account.number} n'est pas soldé : passez d'abord une écriture de "
            "reclassement.",
            code="COMPTE_NON_SOLDE",
        )
    if account.third_parties.filter(status="actif").exists():
        raise Refused(
            f"Le compte {account.number} a encore des tiers actifs.", code="COMPTE_UTILISE"
        )


def check_splits(ledger) -> None:
    """Un import ne subdivise pas un compte qui porte un solde ou un brouillard."""
    parents = Account.objects.filter(ledger=ledger, lines__isnull=False).distinct()
    for row in with_children(parents).filter(subdivided=True):
        check_idle(row)


def _currency(code) -> str:
    if code and not Currency.objects.filter(code=code).exists():
        raise Refused(f"Devise inconnue : {code}.", code="DEVISE_INCONNUE")
    return code


def create(ledger_id, *, number, label, **options) -> Account:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        if not NUMBER.fullmatch(number):
            raise Refused(
                "Un numéro de compte a de 2 à 12 chiffres et commence par 1 à 8.",
                code="NUMERO_INVALIDE",
            )
        above = {
            row.number: row
            for row in Account.objects.filter(ledger=ledger, number__in=_prefixes(number))
        }
        if not any(row.is_standard for row in above.values()):  # RG-PLC-02
            raise Refused(
                "Un compte ajouté prolonge un compte du plan officiel.", code="COMPTE_HORS_PLAN"
            )
        parent = above[max(above, key=len)]
        if parent.status != Status.ACTIVE:
            raise Refused(f"Le compte {parent.number} n'est pas actif.", code="COMPTE_FERME")
        _held(parent)
        if not parent.children.exclude(status=Status.ARCHIVED).exists():
            check_idle(parent)
        inherited = {name: getattr(parent, name) for name in (*FLAGS, "currency", "required_axes")}
        row = Account(
            ledger=ledger,
            number=number,
            label=label.strip(),
            parent=parent,
            nature=parent.nature,
            **{**inherited, **options},
        )
        _currency(row.currency)
        common.save(row, f"Le compte {number} existe déjà.")
        attach(ledger)  # Des comptes plus longs peuvent maintenant dépendre de lui.
        audit.record("account.create", row, after={"number": number, "label": row.label})
        common.changed()
    return row


def update(ledger_id, account_id, *, expected_version, **changes) -> Account:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = Account.objects.select_for_update().get(pk=account_id, ledger=ledger)
        common.check_version(row, expected_version)
        if "label" in changes:
            changes["label"] = changes["label"].strip()
            if row.is_standard and changes["label"] != row.label:  # RG-PLC-01
                raise Refused(
                    "L'intitulé d'un compte du plan officiel ne change pas.",
                    code="COMPTE_NORMALISE",
                )
        _currency(changes.get("currency", ""))
        fixed = [
            f
            for f in ("is_control", "currency")
            if changes.get(f, getattr(row, f)) != getattr(row, f)
        ]
        if fixed and (row.lines.exists() or row.third_parties.exists()):
            raise Refused(
                "Ce compte a déjà des écritures ou des tiers : « collectif » et la devise imposée "
                "ne changent plus.",
                code="COMPTE_UTILISE",
            )
        common.apply(row, changes, action="account.edit")
    return row


def set_status(ledger_id, account_id, *, expected_version, status) -> Account:
    """Fermer, archiver ou rouvrir. Un compte ne se supprime jamais (RG-PLC-04)."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = Account.objects.select_for_update().get(pk=account_id, ledger=ledger)
        common.check_version(row, expected_version)
        if status != Status.ACTIVE:
            _held(row)
            check_idle(row)
            if row.children.filter(status=Status.ACTIVE).exists():
                raise Refused(
                    f"Le compte {row.number} a des sous-comptes actifs.", code="COMPTE_UTILISE"
                )
        elif row.parent and row.parent.status != Status.ACTIVE:
            raise Refused(f"Réactivez d'abord le compte {row.parent.number}.", code="COMPTE_FERME")
        elif row.parent:
            _held(row.parent)
        common.apply(row, {"status": status}, action="account.status")
    return row

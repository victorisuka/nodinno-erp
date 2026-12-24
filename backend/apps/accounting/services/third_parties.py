"""Tiers de la comptabilité : le détail d'un compte collectif (EF-ACC-08, section 8.1).

Saisis à la main, ou créés avec la première pièce d'un client, d'une agence ou d'un fournisseur.
"""

from uuid import UUID

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Account, Entry, EntryLine, Ledger, ThirdParty
from . import accounts, common

TAKEN = "Ce code est déjà celui d'un autre tiers de ce compte."


def create(ledger_id, *, kind, account_id, code, name) -> ThirdParty:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        account = Account.objects.get(pk=account_id, ledger=ledger)
        if not account.is_control:
            raise Refused(
                f"Le compte {account.number} n'est pas collectif : il n'a pas de tiers.",
                code="COMPTE_NON_COLLECTIF",
            )
        accounts.check_postable(account)
        row = ThirdParty(
            ledger=ledger, kind=kind, account=account, code=code.strip().upper(), name=name.strip()
        )
        common.save(row, TAKEN)
        audit.record("third_party.create", row, after={"code": row.code, "account": account.number})
        common.changed()
    return row


def update(ledger_id, party_id, *, expected_version, **changes) -> ThirdParty:
    """Le compte collectif ne change pas ; un tiers s'archive, il ne se supprime pas."""
    with transaction.atomic():
        common.lock(ledger_id)
        row = ThirdParty.objects.select_for_update().get(pk=party_id, ledger_id=ledger_id)
        common.check_version(row, expected_version)
        if changes.get("status") == ThirdParty.Status.ARCHIVED:
            _check_idle(row)
        common.apply(row, changes, action="third_party.edit", duplicate=TAKEN)
    return row


def _check_idle(row) -> None:
    lines = EntryLine.objects.filter(third_party=row)
    if lines.filter(entry__status__in=Entry.DRAFTS).exists() or common.balance(
        lines.filter(entry__status__in=Entry.BOOKED)
    ):
        raise Refused(
            f"{row.name} a encore un solde ou une écriture en brouillard.", code="TIERS_UTILISE"
        )


def kind_of(account) -> str:
    kinds = {"41": "client", "40": "fournisseur", "42": "salarie", "43": "etat", "44": "etat"}
    return kinds.get(account.number[:2], ThirdParty.Kind.OTHER)


def _free_code(ledger, account, wanted) -> str:
    code, rank = wanted, 1
    while ThirdParty.objects.filter(ledger=ledger, account=account, code=code).exists():
        rank += 1  # Code déjà pris par un tiers saisi à la main.
        code = f"{wanted[:16]}-{rank}"
    return code


def ensure(ledger, account, party) -> ThirdParty:
    """L'auxiliaire d'une fiche d'un module, créé à sa première pièce (8.1). Dossier verrouillé."""
    row = ThirdParty.objects.filter(
        account=account, source_module=party.module, source_id=party.id
    ).first()
    if row:
        row = row.merged_into or row  # Fiche fusionnée depuis (RG-TIE-06).
        if row.name != party.name and row.source_id == UUID(str(party.id)):
            row.name = party.name  # Le nom suit la fiche ; les écritures ne le portent pas.
            row.version += 1
            row.save()
        return row
    row = ThirdParty(
        ledger=ledger,
        kind=kind_of(account),
        account=account,
        code=_free_code(ledger, account, party.code),
        name=party.name,
        source_module=party.module,
        source_id=party.id,
    )
    row.save()
    audit.record("third_party.create", row, after={"code": row.code, "account": account.number})
    return row


# Fiches du Socle et des Achats.

SOCLE, PURCHASING = "socle", "purchasing"


def _of(module, card) -> list[ThirdParty]:
    """Ses auxiliaires, dossiers verrouillés : aucune pièce n'arrive pendant le changement."""
    rows = ThirdParty.objects.filter(source_module=module, source_id=card.pk)
    list(Ledger.objects.select_for_update().filter(pk__in=rows.values("ledger_id")).order_by("pk"))
    return list(rows.select_related("ledger", "account"))


def merged(keep, drop) -> None:
    """RG-TIE-06 : une fusion réunit les auxiliaires de deux clients, sans toucher aux écritures."""
    _merge(SOCLE, keep, drop, keep.number, keep.display_name)


def supplier_merged(keep, drop) -> None:
    """De même pour deux fournisseurs. Une même facture de frais des deux côtés s'annule d'abord."""
    _merge(PURCHASING, keep, drop, keep.code, keep.name)


def _merge(module, keep, drop, code, name) -> None:
    for row in _of(module, drop):
        target = ThirdParty.objects.filter(
            account=row.account, source_module=module, source_id=keep.pk
        ).first()
        before = {"code": row.code}
        if target is None:
            row.source_id, row.name = keep.pk, name
            row.code = _free_code(row.ledger, row.account, code)
        else:
            row.absorbed.update(merged_into=target)
            row.merged_into, row.status = target, ThirdParty.Status.ARCHIVED
        row.version += 1
        row.save()
        after = {"code": (target or row).code}
        audit.record("third_party.merge", row, before=before, after=after)
        common.changed()


def anonymised(customer) -> None:
    """RG-TIE-07 : le compte et ses montants restent, sans le nom."""
    for row in _of(SOCLE, customer):
        row.name = customer.display_name
        row.version += 1
        row.save()
        common.changed()

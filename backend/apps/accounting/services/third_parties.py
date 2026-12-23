"""Tiers de la comptabilité : le détail d'un compte collectif (EF-ACC-08, section 8.1).

Saisis à la main pour l'instant ; ceux du Socle et des Achats arrivent avec les pièces.
"""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Account, Entry, EntryLine, ThirdParty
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

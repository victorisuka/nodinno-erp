"""Journaux du dossier (EF-ACC-02, section 4.3)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Account, Entry, Journal
from . import accounts, common

Type = Journal.Type
# Un seul de chaque. Banque, caisse et monnaie électronique : un par compte, à créer.
DEFAULTS = (
    ("VE", "Ventes", Type.SALES),
    ("AC", "Achats", Type.PURCHASES),
    ("ST", "Stocks", Type.STOCK),
    ("PA", "Paie", Type.PAYROLL),
    ("IM", "Immobilisations", Type.ASSETS),
    ("OD", "Opérations diverses", Type.GENERAL),
    ("AN", "À-nouveaux", Type.OPENING),
)
TAKEN = "Ce code, ou ce compte de trésorerie, est déjà celui d'un autre journal."


def defaults(ledger) -> None:
    for code, label, kind in DEFAULTS:
        Journal(ledger=ledger, code=code, label=label, type=kind).save()


def _account(ledger, account_id) -> Account:
    account = Account.objects.get(pk=account_id, ledger=ledger)
    if not account.number.startswith("5"):
        raise Refused(
            "Un journal de trésorerie suit un compte de la classe 5.", code="COMPTE_INVALIDE"
        )
    accounts.check_postable(account)
    return account


def create(ledger_id, *, code, label, type, account_id=None, auto_validate=False) -> Journal:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        treasury = type in Journal.TREASURY
        if treasury and account_id is None:
            raise Refused(
                "Choisissez le compte de trésorerie de ce journal.", code="COMPTE_OBLIGATOIRE"
            )
        if type == Type.OPENING:
            raise Refused("Un dossier n'a qu'un journal des à-nouveaux.", code="CODE_EXISTANT")
        row = Journal(
            ledger=ledger,
            code=code.strip().upper(),
            label=label.strip(),
            type=type,
            account=_account(ledger, account_id) if treasury else None,
            auto_validate=auto_validate,
        )
        common.save(row, TAKEN)
        audit.record("journal.create", row, after={"code": row.code, "type": row.type})
        common.changed()
    return row


def update(ledger_id, journal_id, *, expected_version, **changes) -> Journal:
    """Le code et le type ne changent pas : ils identifient la série (RG-PLC-06)."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = Journal.objects.select_for_update().get(pk=journal_id, ledger=ledger)
        common.check_version(row, expected_version)
        if changes.get("status") == Journal.Status.ARCHIVED and row.type == Type.OPENING:
            raise Refused("Le journal des à-nouveaux sert à chaque clôture : il ne s'archive pas.")
        if (
            changes.get("status") == Journal.Status.ARCHIVED
            and row.entries.filter(status__in=Entry.DRAFTS).exists()
        ):
            raise Refused(
                f"Le journal {row.code} a encore des écritures en brouillard.",
                code="JOURNAL_UTILISE",
            )
        if changes.get("status") == Journal.Status.ACTIVE and row.account_id:
            accounts.check_postable(row.account)
        common.apply(row, changes, action="journal.edit", duplicate=TAKEN)
    return row

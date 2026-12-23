"""Coordonnées bancaires : proposées par l'un, validées par un autre (RG-FOU-03, 16.5)."""

import json

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, mfa, notifications

from ..models import Supplier, SupplierBankAccount
from . import common

Status = SupplierBankAccount.Status
FIELDS = ("holder", "bank", "account", "swift")


def rows(supplier):
    """Sans les numéros : seuls les derniers caractères s'affichent."""
    return supplier.bank_accounts.select_related("proposed_by", "decided_by").order_by(
        "-created_at"
    )


def propose(supplier_id, **details) -> SupplierBankAccount:
    details = {field: details.get(field, "").strip() for field in FIELDS}
    account = "".join(details["account"].split())
    if len(account) < 5 or not details["holder"] or not details["bank"]:
        raise Refused("Indiquez le titulaire, la banque et le compte.", code="COMPTE_INVALIDE")
    details["account"] = account
    with transaction.atomic():
        supplier = common.locked(Supplier, supplier_id)
        if supplier.status in (Supplier.Status.MERGED, Supplier.Status.ARCHIVED):
            raise Refused("Ce fournisseur n'est plus utilisé.", code="FOURNISSEUR_INDISPONIBLE")
        if supplier.bank_accounts.filter(status=Status.PENDING).exists():
            raise Refused("Un changement attend déjà un accord.", code="PROPOSITION_EN_ATTENTE")
        row = SupplierBankAccount.objects.create(
            supplier=supplier,
            details_encrypted=mfa._fernet().encrypt(json.dumps(details).encode()).decode(),
            hint=account[-4:],
            proposed_by_id=current().user_id,
        )
        # Ni le compte ni la banque dans le journal, plus largement lu.
        audit.record("supplier.edit_bank", supplier, after={"account": f"…{row.hint}"})
        told = set()
        for establishment_id in supplier.places.values_list("establishment_id", flat=True):
            for member in notifications.holders("supplier.approve_bank", establishment_id):
                if member.user_id != row.proposed_by_id and member.pk not in told:
                    told.add(member.pk)
                    notifications.notify(member.pk, "supplier.bank_pending", name=supplier.name)
        common.changed()
    return row


def reveal(account_id) -> dict:
    """En clair ; la consultation est journalisée, sans la valeur."""
    row = SupplierBankAccount.objects.select_related("supplier").get(pk=account_id)
    audit.record("supplier.view_bank", row.supplier, after={"account": f"…{row.hint}"})
    return json.loads(mfa._fernet().decrypt(row.details_encrypted.encode()))


def decide(account_id, *, accepted: bool) -> SupplierBankAccount:
    """L'accord vient d'une autre personne ; celle qui propose peut seulement retirer."""
    with transaction.atomic():
        supplier_id = SupplierBankAccount.objects.values_list("supplier_id", flat=True).get(
            pk=account_id
        )
        supplier = common.locked(Supplier, supplier_id)
        row = SupplierBankAccount.objects.select_for_update().get(pk=account_id)
        if row.status != Status.PENDING:
            raise Refused("Ce changement a déjà reçu une réponse.", code="PROPOSITION_TRAITEE")
        user_id = current().user_id
        if accepted and str(row.proposed_by_id) == str(user_id):
            raise Refused("Une autre personne doit valider ce changement.", code="AUTO_APPROBATION")
        if accepted:
            supplier.bank_accounts.filter(status=Status.ACTIVE).update(status=Status.REPLACED)
        row.status = Status.ACTIVE if accepted else Status.REJECTED
        row.decided_by_id, row.decided_at = user_id, timezone.now()
        row.save()
        action = "supplier.approve_bank" if accepted else "supplier.reject_bank"
        audit.record(action, supplier, after={"account": f"…{row.hint}"})
        common.changed()
    return row

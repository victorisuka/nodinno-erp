"""Écritures communes à la comptabilité : verrou du dossier, version, journal d'audit."""

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F, Sum

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, events, notifications
from apps.core.services.legal_entities import VersionConflict

from ..models import Ledger


def changed() -> None:
    events.emit("accounting.changed")


def lock(ledger_id, *, active=False) -> Ledger:
    """Verrouille le dossier : deux personnes ne changent pas le même plan en même temps."""
    ledger = Ledger.objects.select_for_update().get(pk=ledger_id)
    if active and ledger.status != Ledger.Status.ACTIVE:
        raise Refused(
            "Le dossier est encore en préparation : passez-le d'abord à « actif ».",
            code="DOSSIER_EN_PREPARATION",
        )
    return ledger


def check_version(row, expected_version) -> None:
    if row.version != expected_version:
        raise VersionConflict


def save(row, duplicate) -> None:
    """Un numéro ou un code déjà pris donne un refus lisible, pas une erreur de base."""
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise Refused(duplicate, code="CODE_EXISTANT") from None


def balance(lines) -> Decimal:
    """Débits moins crédits, en monnaie légale."""
    return lines.aggregate(total=Sum(F("debit") - F("credit")))["total"] or Decimal(0)


def plain(value):
    return value if isinstance(value, (bool, int, list, type(None))) else str(value)


def apply(row, changes, *, action, duplicate="") -> None:
    """Modifie, incrémente la version et trace l'avant et l'après."""
    before = {field: plain(getattr(row, field)) for field in changes}
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    save(row, duplicate)
    after = {field: plain(getattr(row, field)) for field in changes}
    audit.record(action, row, before=before, after=after)
    changed()


def notify_user(user_id, kind, **params) -> None:
    """Prévient une personne encore membre, sauf si c'est elle qui agit."""
    member = Membership.objects.filter(user_id=user_id, status=Membership.Status.ACTIVE).first()
    if member and user_id != current().user_id:
        notifications.notify(member.pk, kind, **params)

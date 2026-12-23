"""Catégories de fournisseurs et conditions de paiement, propres à l'organisation (3.1)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import ListStatus, PaymentTerm, SupplierCategory
from . import common

CATEGORIES = ("Denrées", "Boissons", "Entretien", "Linge", "Technique", "Services")
TERMS = (
    ("Comptant", 0, False),
    ("À réception de la facture", 0, False),
    ("À 30 jours", 30, False),
    ("À 30 jours fin de mois", 30, True),
)
DUPLICATE = "Ce nom existe déjà dans la liste."


def defaults() -> None:
    """Listes de départ, à la première activation du module ; rejouable."""
    if not SupplierCategory.objects.exists():
        for name in CATEGORIES:
            SupplierCategory.objects.create(name=name)
    if not PaymentTerm.objects.exists():
        for name, days, end_of_month in TERMS:
            PaymentTerm.objects.create(name=name, days=days, end_of_month=end_of_month)


def rows(model):
    if not model.objects.exists():
        defaults()  # Module activé avant l'existence des listes.
    return model.objects.order_by("name")


def _clean(values) -> dict:
    if "name" in values:
        values["name"] = values["name"].strip()
        if not values["name"]:
            raise Refused("Indiquez un nom.", code="NOM_OBLIGATOIRE")
    return values


def create(model, **values):
    with transaction.atomic():
        row = model(**_clean(values))
        common.save(row, DUPLICATE)
        audit.record("purchase_config.edit", row, after={"name": row.name})
        common.changed()
    return row


def update(model, pk, *, expected_version, **changes):
    """Archiver retire du choix ; les fiches qui s'en servent la gardent."""
    with transaction.atomic():
        row = common.locked(model, pk, expected_version)
        common.apply(row, _clean(changes), action="purchase_config.edit", duplicate=DUPLICATE)
    return row


def known(model, pk):
    row = model.objects.filter(pk=pk, status=ListStatus.ACTIVE).first()
    if row is None:
        raise Refused("Choix inconnu ou archivé.", code="CHOIX_INCONNU")
    return row

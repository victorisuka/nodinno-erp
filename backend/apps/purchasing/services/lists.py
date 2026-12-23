"""Listes réglées par le client : catégories, conditions de paiement, taxes d'achat (3.1, 5.1)
et services de chaque établissement."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Department, ListStatus, PaymentTerm, SupplierCategory
from . import common

CATEGORIES = ("Denrées", "Boissons", "Entretien", "Linge", "Technique", "Services")
TERMS = (
    ("Comptant", 0, False),
    ("À réception de la facture", 0, False),
    ("À 30 jours", 30, False),
    ("À 30 jours fin de mois", 30, True),
)
DEPARTMENTS = ("Cuisine", "Bar", "Étages", "Entretien", "Administration")
DUPLICATE = "Ce nom existe déjà dans la liste."


def defaults() -> None:
    """Listes de départ, à la première activation du module ; rejouable."""
    if not SupplierCategory.objects.exists():
        for name in CATEGORIES:
            SupplierCategory.objects.create(name=name)
    if not PaymentTerm.objects.exists():
        for name, days, end_of_month in TERMS:
            PaymentTerm.objects.create(name=name, days=days, end_of_month=end_of_month)


def departments(establishment_id):
    """Services de l'établissement, avec une liste de départ à modifier."""
    found = Department.objects.filter(establishment_id=establishment_id)
    if not found.exists():
        for name in DEPARTMENTS:
            Department.objects.create(establishment_id=establishment_id, name=name)
    return found.order_by("name")


def discard(establishment_id) -> None:
    """Un établissement brouillon supprimé emporte ses services."""
    Department.objects.filter(establishment_id=establishment_id).delete()


def rows(model):
    """Les taxes n'ont pas de liste de départ : aucun taux ne s'invente."""
    if model in (SupplierCategory, PaymentTerm) and not model.objects.exists():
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
        audit.record(
            "purchase_config.edit",
            row,
            after={"name": row.name, **{key: common.plain(v) for key, v in values.items()}},
        )
        common.changed()
    return row


def update(model, pk, *, expected_version, **changes):
    """Archiver retire du choix ; les fiches qui s'en servent la gardent."""
    with transaction.atomic():
        row = common.locked(model, pk, expected_version)
        common.apply(row, _clean(changes), action="purchase_config.edit", duplicate=DUPLICATE)
    return row


def known(model, pk, **scope):
    row = model.objects.filter(pk=pk, status=ListStatus.ACTIVE, **scope).first()
    if row is None:
        raise Refused("Choix inconnu ou archivé.", code="CHOIX_INCONNU")
    return row

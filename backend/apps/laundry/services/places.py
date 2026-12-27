"""Lieux du linge (6.2). L'état du linge est celui de son lieu (RG-LIN-06)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Balance, Count, ListStatus, Place, State
from . import cleaning, common

DUPLICATE = "Un lieu actif porte déjà ce nom."
FIRST = (
    ("Lingerie centrale", State.CLEAN),
    ("Chambres", State.IN_SERVICE),
    ("Local de linge sale", State.DIRTY),
    ("Buanderie", State.WASHING),
    ("Couture", State.REPAIR),
)


def defaults(establishment_id) -> None:
    """Un lieu par état, à l'activation du module ; rejouable."""
    if not Place.objects.filter(establishment_id=establishment_id).exists():
        for name, state in FIRST:
            Place.objects.create(establishment_id=establishment_id, name=name, state=state)


def discard(establishment_id) -> None:
    """Un brouillon supprimé n'a que les lieux de `defaults` : aucune route ne l'ouvre."""
    Place.objects.filter(establishment_id=establishment_id).delete()


def _clean(establishment_id, *, name, state, row=None, provider_id=None, **values) -> dict:
    """Seul un lieu de lavage peut être un prestataire, avec le prix convenu."""
    name = common.needed(name, "Donnez un nom au lieu.", "NOM_OBLIGATOIRE")
    clean = {
        "name": name,
        "state": state,
        "provider_ref": None,
        "provider_name": "",
        "provider_contact": "",
        "price_basis": "",
        "unit_price": None,
        **_cleaning(state, values),
    }
    provider = common.text(values.get("provider_name"))
    if provider_id is not None:
        found = next(
            (s for s in common.suppliers(establishment_id) if s["id"] == provider_id), None
        )
        if found:
            provider = found["name"][:150]
        elif row is not None and row.provider_ref == provider_id:
            # Achats désactivés ou fiche archivée depuis : le lieu garde son prestataire.
            provider = row.provider_name
        else:
            raise Refused("Fournisseur inconnu dans cet établissement.", code="FOURNISSEUR_INCONNU")
    if state != State.WASHING or not provider:
        return clean
    basis, price = values.get("price_basis") or "", values.get("unit_price")
    if bool(basis) != (price is not None):
        raise Refused(
            "Indiquez le prix convenu et s'il se compte à la pièce ou au kilo.",
            code="PRIX_INCOMPLET",
        )
    return clean | {
        "provider_ref": provider_id,
        "provider_name": provider,
        "provider_contact": common.text(values.get("provider_contact")),
        "price_basis": basis,
        "unit_price": price,
    }


def _cleaning(state, values) -> dict:
    """Lieu qui sert aux chambres après le ménage ; l'étage ne compte que là."""
    serves = bool(values.get("after_cleaning")) and state in cleaning.STATES
    return {
        "after_cleaning": serves,
        "floor": common.text(values.get("floor")) if serves else "",
    }


def _one_per_floor(establishment_id, clean, row=None) -> None:
    """Un seul lieu par état et par étage ; dit clairement, avant la contrainte de la base."""
    if not clean["after_cleaning"]:
        return
    other = Place.objects.filter(
        establishment_id=establishment_id,
        status=ListStatus.ACTIVE,
        after_cleaning=True,
        state=clean["state"],
        floor=clean["floor"],
    ).exclude(pk=row and row.pk)
    if found := other.first():
        raise Refused(
            f"« {found} » sert déjà après le ménage pour ce linge et cet étage.",
            code="LIEU_EN_DOUBLE",
        )


def create(establishment_id, **values) -> Place:
    with transaction.atomic():
        clean = _clean(establishment_id, **values)
        _one_per_floor(establishment_id, clean)
        row = Place(establishment_id=establishment_id, **clean)
        common.save(row, DUPLICATE)
        audit.record(
            "linen_place.create",
            row,
            after={field: common.plain(value) for field, value in clean.items()},
        )
        common.changed()
    return row


def _empty(row, message) -> None:
    """Rien n'y entre pendant le geste : chaque mouvement verrouille aussi ses lieux."""
    if (
        Balance.objects.filter(place=row, quantity__gt=0).exists()
        or Count.objects.filter(place=row, status__in=Count.ONGOING).exists()
    ):
        raise Refused(message, code="LIEU_OCCUPE")


def update(place_id, *, expected_version, **values) -> Place:
    with transaction.atomic():
        row = common.locked(Place, place_id, expected_version)
        clean = _clean(row.establishment_id, row=row, **values)
        _one_per_floor(row.establishment_id, clean, row)
        if clean["state"] != row.state:
            _empty(
                row,
                f"« {row.name} » contient du linge ou un inventaire en cours : videz-le avant de"
                " changer son état.",
            )
        common.apply(row, clean, action="linen_place.edit", duplicate=DUPLICATE)
    return row


def set_archived(place_id, *, expected_version, archived) -> Place:
    with transaction.atomic():
        row = common.locked(Place, place_id, expected_version)
        if archived:
            _empty(row, f"« {row.name} » contient du linge ou un inventaire en cours : videz-le.")
        else:
            _one_per_floor(
                row.establishment_id,
                {f: getattr(row, f) for f in ("after_cleaning", "state", "floor")},
                row,
            )
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(
            row,
            {"status": status},
            action="linen_place.archive" if archived else "linen_place.reactivate",
            duplicate=DUPLICATE,
        )
    return row

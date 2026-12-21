"""Profils pays : les règles locales de départ, modifiables ensuite (décision S9).

Le profil remplit les devises, familles de vente et taxes d'une organisation qui n'en a pas
encore. Il ne remplace jamais ce que l'organisation a déjà saisi.
"""

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Organisation

from ..models import Currency, SalesFamily, Tax
from . import money, taxes

PROFILES = {
    "CD": {
        "name": "République démocratique du Congo",
        "currencies": [
            {"code": "USD", "name": "Dollar américain", "symbol": "$", "decimals": 2},
            {"code": "CDF", "name": "Franc congolais", "symbol": "FC", "decimals": 2},
        ],
        "families": [
            ("hebergement", "Hébergement"),
            ("restauration", "Restauration"),
            ("boissons", "Boissons"),
            ("services", "Services"),
            ("divers", "Divers"),
        ],
        # TVA de droit commun ; taxe de séjour et service se saisissent selon la province.
        "taxes": [
            {
                "code": "TVA16",
                "name": "TVA 16 %",
                "kind": Tax.Kind.PERCENT,
                "mode": Tax.Mode.ADDED,
                "value": 16,
            }
        ],
    }
}


def apply_profile(country=None) -> dict:
    country = (
        country
        or Organisation.objects.values_list("country", flat=True).get(pk=current().organisation_id)
    ).upper()
    profile = PROFILES.get(country)
    if profile is None:
        raise Refused(f"Aucun profil pour le pays {country} : paramétrez à la main.")
    created = {"currencies": [], "families": [], "taxes": []}
    with transaction.atomic():
        for item in profile["currencies"]:
            if not Currency.objects.filter(code=item["code"]).exists():
                money.add_currency(**item)
                created["currencies"].append(item["code"])
        for code, name in profile["families"]:
            if not SalesFamily.objects.filter(code=code).exists():
                taxes.add_family(code=code, name=name)
                created["families"].append(code)
        for item in profile["taxes"]:
            if not Tax.objects.filter(code=item["code"]).exists():
                taxes.create_tax(**item)
                created["taxes"].append(item["code"])
    return created

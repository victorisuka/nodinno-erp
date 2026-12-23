"""Conversion entre unités de même nature : une recette en grammes, un stock en kilogrammes."""

from decimal import Decimal

from apps.core.errors_identity import Refused

from ..models import Unit

PRECISION = Decimal("0.000001")
# unité : (nature, valeur dans l'unité de base de cette nature).
SCALES = {
    Unit.KILOGRAM: ("masse", Decimal(1000)),
    Unit.GRAM: ("masse", Decimal(1)),
    Unit.LITRE: ("volume", Decimal(1000)),
    Unit.CENTILITRE: ("volume", Decimal(10)),
    Unit.MILLILITRE: ("volume", Decimal(1)),
    Unit.PIECE: ("piece", Decimal(1)),
}


def label(unit) -> str:
    """Unité telle qu'elle s'écrit dans une phrase."""
    return "pièce(s)" if unit == Unit.PIECE else str(unit)


def compatible(unit) -> list[str]:
    """Unités dans lesquelles une quantité de cet article peut s'écrire."""
    return [str(other.value) for other, (kind, _) in SCALES.items() if kind == SCALES[unit][0]]


def convert(quantity, source, target) -> Decimal:
    kind, factor = SCALES[source]
    other, divisor = SCALES[target]
    if kind != other:
        raise Refused(f"« {source} » ne se convertit pas en « {target} ».", code="UNITE_INVALIDE")
    return Decimal(quantity) * factor / divisor


def plain(value) -> str:
    """1.500000 → 1,5 : une quantité dans une phrase."""
    text = f"{Decimal(value):f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text).replace(".", ",")

"""Tarif du linge des clients (7.1) : un article, un prix et un délai par service."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.models import SalesFamily

from ..models import Article, ListStatus, Price
from . import common

DUPLICATE = "Un article actif porte déjà ce nom."


def families() -> list[dict]:
    return list(SalesFamily.objects.order_by("name").values("code", "name"))


def _clean(values) -> dict:
    if not SalesFamily.objects.filter(code=values["sales_family"]).exists():
        raise Refused("Choisissez une famille de vente connue.", code="FAMILLE_INCONNUE")
    return {
        "name": common.needed(values["name"], "Donnez un nom à l'article.", "NOM_OBLIGATOIRE"),
        "sales_family": values["sales_family"],
    }


def _write_prices(article, rows) -> None:
    """`rows` : [{service, price, delay_hours}]. Les tickets gardent le prix copié au dépôt."""
    if not rows:
        raise Refused("Donnez au moins un prix.", code="LIGNES_OBLIGATOIRES")
    if len({row["service"] for row in rows}) != len(rows):
        raise Refused("Un service est présent deux fois.", code="ELEMENT_EN_DOUBLE")
    article.prices.all().delete()
    for row in rows:
        Price.objects.create(article=article, **row)


def _trace(article) -> dict:
    return {
        "name": article.name,
        "sales_family": article.sales_family,
        "prices": [
            f"{row.service} : {row.price.normalize():f}, {row.delay_hours} h"
            for row in article.prices.order_by("service")
        ],
    }


def create(establishment_id, *, prices, **values) -> Article:
    with transaction.atomic():
        row = Article(establishment_id=establishment_id, **_clean(values))
        common.save(row, DUPLICATE)
        _write_prices(row, prices)
        audit.record("laundry_article.create", row, after=_trace(row))
        common.changed()
    return row


def update(article_id, *, expected_version, prices, **values) -> Article:
    with transaction.atomic():
        row = common.locked(Article, article_id, expected_version)
        before = _trace(row)
        for field, value in _clean(values).items():
            setattr(row, field, value)
        row.version += 1
        common.save(row, DUPLICATE)
        _write_prices(row, prices)
        audit.record("laundry_article.edit", row, before=before, after=_trace(row))
        common.changed()
    return row


def set_archived(article_id, *, expected_version, archived) -> Article:
    with transaction.atomic():
        row = common.locked(Article, article_id, expected_version)
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(row, {"status": status}, action="laundry_article.archive", duplicate=DUPLICATE)
    return row

"""Inventaire du linge par lieu (6.4)."""

import pytest
from django.db import IntegrityError, transaction

from apps.core.models import Notification
from apps.laundry.models import Count, CountLine, Movement
from apps.laundry.services import counts, movements

from .conftest import acting
from .test_linen import refused

pytestmark = pytest.mark.django_db


@pytest.fixture
def sheet(site):
    site.linen_ = site.linen(replacement_cost="8")
    site.move(site.linen_, 20, site.clean)
    with acting(site.keeper):
        return counts.open_count(site.pk, place_id=site.clean.pk)


def count(site, sheet, counted, **values):
    with acting(site.keeper):
        return counts.save_lines(
            sheet.pk, [{"linen_type_id": site.linen_.pk, "counted": counted, **values}]
        )


def submit(site, sheet):
    with acting(site.keeper):
        return counts.submit(sheet.pk)


def approve(sheet):
    return counts.approve(sheet.pk, expected_version=Count.objects.get(pk=sheet.pk).version)


def test_gap_becomes_a_movement(site, sheet):
    refused("INVENTAIRE_OUVERT", counts.open_count, site.pk, place_id=site.clean.pk)
    with acting(site.keeper):
        refused("COMPTAGE_VIDE", counts.submit, sheet.pk)
    count(site, sheet, 17)
    submit(site, sheet)
    assert Notification.objects.filter(kind="laundry.count_ready").exists()
    with acting(site.keeper):
        refused("AUTEUR_DE_LA_DEMANDE", approve, sheet)
    with acting(site.head):
        assert "Drap double" in refused("MOTIF_OBLIGATOIRE", approve, sheet)
    with acting(site.keeper):
        counts.save_lines(sheet.pk, [{"linen_type_id": site.linen_.pk, "note": "Volés"}])
        refused(
            "INVENTAIRE_FIGE",
            counts.save_lines,
            sheet.pk,
            [{"linen_type_id": site.linen_.pk, "counted": 20}],
        )
    with acting(site.head):
        assert approve(sheet).status == "valide"
    assert movements.quantity_in(site.linen_, site.clean) == 17
    row = Movement.objects.get(kind="inventaire")
    assert (row.quantity, row.from_place_id, row.note, row.unit_cost) == (
        3,
        site.clean.pk,
        "Volés",
        8,
    )
    refused("MOUVEMENT_FIGE", movements.reverse, row.pk, note="Non", may_discard=True)
    for rows in (Count.objects.filter(pk=sheet.pk), CountLine.objects.filter(count=sheet)):
        with pytest.raises(IntegrityError), transaction.atomic():
            rows.update(updated_at=None)


def test_linen_moves_while_it_is_counted(site, sheet):
    """Le linge parti après le comptage n'est pas un écart."""
    count(site, sheet, 22, note="Retrouvés")
    site.move(site.linen_, 10, site.rooms, site.clean)
    submit(site, sheet)
    with acting(site.head):
        approve(sheet)
    assert movements.quantity_in(site.linen_, site.clean) == 12


def test_gap_larger_than_what_is_left(site, sheet):
    count(site, sheet, 5, note="Perdus")
    site.move(site.linen_, 10, site.rooms, site.clean)
    submit(site, sheet)
    with acting(site.head):
        refused("LINGE_INSUFFISANT", approve, sheet)
        counts.reopen(sheet.pk, expected_version=Count.objects.get(pk=sheet.pk).version)
    count(site, sheet, 9, note="Perdu")
    submit(site, sheet)
    with acting(site.head):
        approve(sheet)
    assert movements.quantity_in(site.linen_, site.clean) == 9


def test_small_gaps_and_uncounted_types(site, sheet):
    site.set("laundry.approval_pieces", 2)
    towel = site.linen("Serviette")
    with acting(site.other):
        counts.save_lines(sheet.pk, [{"linen_type_id": towel.pk, "counted": 2}])
    submit(site, sheet)
    with acting(site.other):
        refused("AUTEUR_DE_LA_DEMANDE", approve, sheet)
    with acting(site.head):
        approve(sheet)
    assert movements.quantity_in(towel, site.clean) == 2
    assert movements.quantity_in(site.linen_, site.clean) == 20


def test_cancelled_count_changes_nothing(site, sheet):
    count(site, sheet, 0)
    with acting(site.head):
        refused("MOTIF_OBLIGATOIRE", counts.cancel, sheet.pk, reason=" ")
        counts.cancel(sheet.pk, reason="Mauvais lieu")
        refused("INVENTAIRE_FIGE", counts.cancel, sheet.pk, reason="Encore")
    assert movements.quantity_in(site.linen_, site.clean) == 20
    counts.open_count(site.pk, place_id=site.clean.pk)

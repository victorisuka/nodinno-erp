"""Types, dotations, lieux, mouvements et sorties du linge (6.1, 6.2, RG-LIN-01 à 06)."""

import random
from collections import Counter
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Notification
from apps.core.services import modules
from apps.core.services.legal_entities import VersionConflict
from apps.laundry.models import Balance, Discard, Movement
from apps.laundry.services import board, counts, discards, movements, places, types

from .conftest import acting

pytestmark = pytest.mark.django_db


def refused(code, act, *args, **kwargs):
    with pytest.raises(Refused) as error:
        act(*args, **kwargs)
    assert error.value.detail.code == code
    return str(error.value.detail)


def row_of(site, linen):
    return next(t for t in board.of(site.pk)["types"] if t["id"] == linen.pk)


def ask(site, linen, quantity=2, place=None, **values):
    values = {"gesture_id": uuid4(), "cause": "rebut", "reason": "Déchiré", **values}
    return discards.request(
        site.pk,
        linen_type_id=linen.pk,
        place_id=(place or site.clean).pk,
        quantity=quantity,
        **values,
    )


def test_need_counts_rooms_and_sets(site):
    """39 chambres × 2 draps × 3 jeux : le nombre de chambres vient de l'hébergement."""
    from apps.pms.services import rooms

    kind = rooms.create_type(
        establishment_id=site.pk, code="DBL9", name="Double", max_adults=2, max_occupancy=2
    )
    for number in range(4):
        rooms.create_room(establishment_id=site.pk, number=f"9{number}", room_type_id=kind.pk)
    double = {"target": "type_chambre", "target_ref": kind.pk, "quantity": 2}
    linen = site.linen(allotments=[double])
    everywhere = site.linen("Serviette", [{"target": "chambre", "quantity": 1, "sets": 1}])
    total = sum(row["rooms"] for row in rooms.counted(site.pk))
    assert row_of(site, linen)["need"] == 4 * 2 * 3
    assert row_of(site, everywhere)["need"] == total
    site.set("laundry.linen_sets", 2)
    site.move(linen, 10, site.clean)
    row = row_of(site, linen)
    assert (row["need"], row["total"], row["missing"]) == (16, 10, 6)
    refused(
        "ELEMENT_INCONNU",
        site.linen,
        "Autre",
        [{"target": "type_chambre", "target_ref": uuid4(), "quantity": 1}],
    )


def test_need_without_lodging(site):
    """Sans l'hébergement, les nombres se saisissent."""
    refused("NOMBRE_OBLIGATOIRE", site.linen, "Nappe", [{"target": "table", "quantity": 1}])
    refused("NOM_OBLIGATOIRE", site.linen, "Drap", [{"target": "autre", "units": 3, "quantity": 1}])
    cloth = site.linen("Nappe", [{"target": "table", "units": 20, "quantity": 1}])
    assert row_of(site, cloth)["need"] == 60
    assert row_of(site, site.linen("Torchon"))["need"] is None


def test_type_values_and_duplicates(site):
    linen = site.linen(size="240", colour="blanc", life_washes=150, replacement_cost="12.5")
    refused("CODE_EXISTANT", site.linen, size="240", colour="blanc")
    assert str(site.linen(size="200")) == "Drap double 200"
    changes = {"name": "Drap", "allotments": []}
    types.update(linen.pk, expected_version=1, **changes)
    with pytest.raises(VersionConflict):
        types.update(linen.pk, expected_version=1, **changes)


def test_archiving_needs_no_linen_left(site):
    linen = site.linen()
    site.move(linen, 3, site.clean)
    refused("LINGE_EN_CIRCULATION", types.set_archived, linen.pk, expected_version=1, archived=True)
    refused("LIEU_OCCUPE", places.set_archived, site.clean.pk, expected_version=1, archived=True)
    refused(
        "LIEU_OCCUPE",
        places.update,
        site.clean.pk,
        expected_version=1,
        name="Lingerie",
        state="sale",
    )
    empty = site.linen("Taie")
    types.set_archived(empty.pk, expected_version=1, archived=True)
    refused("ELEMENT_INCONNU", site.move, empty, 1, site.clean)
    places.set_archived(site.repair.pk, expected_version=1, archived=True)
    refused("ELEMENT_INCONNU", site.move, linen, 1, site.repair, site.clean)


def test_moving_keeps_the_total(site):
    linen = site.linen()
    site.move(linen, 10, site.clean)
    site.move(linen, 4, site.rooms, site.clean)
    row = row_of(site, linen)
    assert row["total"] == 10
    assert {s["state"]: s["quantity"] for s in row["states"]} == {
        "propre": 6,
        "en_service": 4,
        "sale": 0,
        "en_lavage": 0,
        "en_reparation": 0,
    }
    message = refused("LINGE_INSUFFISANT", site.move, linen, 7, site.dirty, site.clean)
    assert "6 pièce(s)" in message
    refused("MEME_LIEU", site.move, linen, 1, site.clean, site.clean)


def test_a_gesture_sent_twice_counts_once(site):
    linen, key = site.linen(), uuid4()
    first = site.move(linen, 5, site.clean, gesture_id=key)
    assert site.move(linen, 5, site.clean, gesture_id=key).pk == first.pk
    assert row_of(site, linen)["total"] == 5


def test_a_gesture_with_a_missing_type_moves_nothing(site):
    sheet, towel = site.linen(), site.linen("Serviette")
    site.move(sheet, 5, site.clean)
    lines = [
        {"linen_type_id": sheet.pk, "quantity": 5},
        {"linen_type_id": towel.pk, "quantity": 1},
    ]
    refused(
        "LINGE_INSUFFISANT",
        movements.move,
        site.pk,
        gesture_id=uuid4(),
        from_place_id=site.clean.pk,
        to_place_id=site.rooms.pk,
        lines=lines,
    )
    assert movements.quantity_in(sheet, site.clean) == 5
    refused(
        "ELEMENT_EN_DOUBLE",
        movements.move,
        site.pk,
        gesture_id=uuid4(),
        to_place_id=site.rooms.pk,
        lines=[lines[0], lines[0]],
    )


def test_reversal(site):
    """RG-LIN-02 : un mouvement s'annule par son inverse, une seule fois."""
    linen = site.linen()
    entry = site.move(linen, 5, site.clean)
    moved = site.move(linen, 5, site.rooms, site.clean)
    refused("MOTIF_OBLIGATOIRE", movements.reverse, moved.pk, note=" ")
    refused("LINGE_INSUFFISANT", movements.reverse, entry.pk, note="Erreur", may_discard=True)
    back = movements.reverse(moved.pk, note="Mauvais lieu")
    assert (back.from_state, back.to_state) == ("en_service", "propre")
    refused("MOUVEMENT_ANNULE", movements.reverse, moved.pk, note="Encore")
    refused("MOUVEMENT_FIGE", movements.reverse, back.pk, note="Encore")
    refused("ACCORD_NECESSAIRE", movements.reverse, entry.pk, note="Erreur")
    movements.reverse(entry.pk, note="Erreur", may_discard=True)
    assert row_of(site, linen)["total"] == 0


def test_movements_are_frozen_in_the_database(site):
    row = site.move(site.linen(), 5, site.clean)
    for act in (
        lambda: Movement.objects.filter(pk=row.pk).update(quantity=1),
        lambda: Movement.objects.filter(pk=row.pk).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            act()


def test_the_author_of_a_discard_does_not_approve_it(site):
    linen = site.linen(replacement_cost="8")
    site.move(linen, 10, site.clean)
    with acting(site.head):
        row = ask(site, linen)
        assert row.status == "a_approuver"
        refused("AUTEUR_DE_LA_DEMANDE", discards.approve, row.pk)
    assert row_of(site, linen)["total"] == 10
    assert row_of(site, linen)["waiting"] == 2
    assert Notification.objects.filter(kind="laundry.discard_waiting").exists()
    with acting(site.boss):
        done = discards.approve(row.pk)
        refused("SORTIE_DECIDEE", discards.approve, row.pk)
    assert row_of(site, linen)["total"] == 8
    assert (done.movement.cause, done.movement.unit_cost) == ("rebut", 8)
    assert AuditLog.objects.filter(action="linen.discard_approve").exists()
    with pytest.raises(IntegrityError), transaction.atomic():
        Discard.objects.filter(pk=row.pk).update(quantity=1)


def test_refused_discard_leaves_the_linen(site):
    linen = site.linen()
    site.move(linen, 10, site.clean)
    row = ask(site, linen)
    with acting(site.boss):
        refused("MOTIF_OBLIGATOIRE", discards.refuse, row.pk, reason="")
        assert discards.refuse(row.pk, reason="À recoudre").status == "refusee"
    assert row_of(site, linen)["total"] == 10


def test_small_discards_leave_at_once(site):
    site.set("laundry.approval_pieces", 3)
    linen, key = site.linen(), uuid4()
    site.move(linen, 10, site.clean)
    first = ask(site, linen, 3, gesture_id=key)
    assert first.status == "sortie"
    assert ask(site, linen, 3, gesture_id=key).pk == first.pk
    assert row_of(site, linen)["total"] == 7
    assert ask(site, linen, 4).status == "a_approuver"
    refused("LINGE_INSUFFISANT", ask, site, linen, 8)
    refused("MOTIF_OBLIGATOIRE", ask, site, linen, 1, reason=" ")


def test_linen_gone_before_the_approval(site):
    linen = site.linen()
    site.move(linen, 5, site.clean)
    row = ask(site, linen, 5)
    site.move(linen, 1, site.rooms, site.clean)
    with acting(site.boss):
        refused("LINGE_INSUFFISANT", discards.approve, row.pk)
    assert Discard.objects.get(pk=row.pk).status == "a_approuver"


def test_a_thousand_random_moves_keep_the_sum(site):
    """17.1 : la somme des états égale toujours le total en circulation."""
    dice = random.Random(6)  # noqa: S311
    linens = [site.linen(name) for name in ("Drap", "Taie")]
    for linen in linens:
        site.move(linen, 100, site.clean)
    entered = Counter({linen.pk: 100 for linen in linens})
    site.set("laundry.approval_pieces", 1000)
    for _ in range(1000):
        linen, act = dice.choice(linens), dice.random()
        quantity, (source, to) = dice.randint(1, 30), dice.sample(site.places, 2)
        try:
            if act < 0.05:
                site.move(linen, quantity, to)
                entered[linen.pk] += quantity
            elif act < 0.1:
                ask(site, linen, quantity, source)
                entered[linen.pk] -= quantity
            else:
                site.move(linen, quantity, to, source)
        except Refused as error:
            assert error.detail.code == "LINGE_INSUFFISANT"
    for linen in linens:
        assert row_of(site, linen)["total"] == entered[linen.pk]
        rows = Movement.objects.filter(linen_type=linen)
        written = Counter()
        for row in rows:
            written[row.from_place_id] -= row.quantity
            written[row.to_place_id] += row.quantity
        for balance in Balance.objects.filter(linen_type=linen):
            assert balance.quantity == written[balance.place_id] >= 0


def test_open_work_keeps_the_module_active(site):
    linen = site.linen()
    site.move(linen, 5, site.clean)
    ask(site, linen)
    counts.open_count(site.pk, place_id=site.dirty.pk)
    assert modules.check(site.tenant.establishment, "laundry")["blockers"] == [
        "Inventaire du linge n° 1 (Local de linge sale)",
        "Sortie à approuver : 2 × Drap double",
    ]

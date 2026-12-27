"""Lots de lavage (EF-LAU-02, 6.3, RG-LIN-03) : départ, retour, manquants, clôture."""

import datetime
import random
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Notification
from apps.core.services import modules
from apps.core.services.legal_entities import VersionConflict
from apps.laundry.models import Batch, BatchLine, Discard, Movement
from apps.laundry.services import (
    batches,
    board,
    counts,
    discards,
    movements,
    places,
    slips,
)

from .conftest import acting
from .test_linen import refused, row_of

pytestmark = pytest.mark.django_db


def tomorrow():
    return timezone.now() + datetime.timedelta(days=1)


def draft(site, *lines, **values):
    values = {
        "from_place_id": site.dirty.pk,
        "to_place_id": site.washing.pk,
        "due_at": tomorrow(),
        **values,
    }
    return batches.create(
        site.pk,
        lines=[{"linen_type_id": linen.pk, "quantity": quantity} for linen, quantity in lines],
        **values,
    )


def sent(site, linen, quantity, **values):
    site.move(linen, quantity, site.dirty)
    batch = draft(site, (linen, quantity), **values)
    return batches.send(batch.pk, expected_version=1)


def back(site, batch, version=2, scrap=True, **row):
    row = {"clean": 0, "rewash": 0, "damaged": 0, "missing": 0, **row}
    return batches.receive(
        batch.pk,
        expected_version=version,
        lines=[{"line_id": line.pk, **row} for line in batch.lines.all()],
        clean_place_id=site.clean.pk,
        rewash_place_id=site.dirty.pk,
        damaged_place_id=site.repair.pk,
        scrap_damaged=scrap,
    )


def answer(batch, outcome, quantity, site, **values):
    values.setdefault("gesture_id", uuid4())
    return batches.settle(
        batch.pk,
        line_id=batch.lines.get().pk,
        outcome=outcome,
        quantity=quantity,
        clean_place_id=site.clean.pk,
        reason="Réponse du prestataire",
        **values,
    )


def where(site, linen) -> dict:
    return {row["state"]: row["quantity"] for row in row_of(site, linen)["states"]}


def version(batch):
    return Batch.objects.get(pk=batch.pk).version


def test_the_example_of_the_specifications(site):
    """120 serviettes envoyées, 117 reçues dont 2 abîmées : 115 rangées, 2 au rebut, 3 réclamées."""
    towel = site.linen("Serviette", replacement_cost=Decimal("8"))
    with acting(site.keeper):
        batch = sent(site, towel, 120)
        assert where(site, towel)["en_lavage"] == 120
        back(site, batch, clean=115, damaged=2, missing=3)
    assert where(site, towel) == {
        "propre": 115,
        "en_service": 0,
        "sale": 0,
        "en_lavage": 3,
        "en_reparation": 2,
    }
    assert board.of(site.pk)["to_claim"] == 3
    worn = Discard.objects.get()
    assert (worn.quantity, worn.cause, worn.status) == (2, "rebut", "a_approuver")
    refused("LOT_INCOHERENT", batches.close, batch.pk, expected_version=3)
    with acting(site.head):
        discards.approve(worn.pk)
    with acting(site.keeper):
        answer(batch, "rendu", 1, site)
        answer(batch, "perdu", 2, site)
    text = refused("LOT_INCOHERENT", batches.close, batch.pk, expected_version=version(batch))
    assert "sortie de 2 pièce(s) à approuver" in text
    with acting(site.head):
        discards.approve(Discard.objects.get(cause="perte").pk)
    closed = batches.close(batch.pk, expected_version=version(batch))
    assert (closed.status, row_of(site, towel)["total"]) == ("clos", 116)
    assert where(site, towel)["en_lavage"] == 0
    assert batches.loss_cost(closed, "USD") == 32
    [rate] = board.of(site.pk)["losses"]
    assert (rate["sent"], rate["missing"], rate["percent"]) == (120, 2, "1.7")


def test_an_unbalanced_batch_is_refused(site):
    linen = site.linen()
    batch = sent(site, linen, 10)
    for row in ({"clean": 9}, {"clean": 11}, {"clean": 9, "missing": 1, "extra": 1}):
        refused("LOT_INCOHERENT", back, site, batch, **row)
    refused(
        "LOT_INCOHERENT",
        batches.receive,
        batch.pk,
        expected_version=2,
        lines=[],
        clean_place_id=None,
    )
    assert where(site, linen)["en_lavage"] == 10
    line = batch.lines.get()
    line.clean, line.rewash, line.damaged, line.missing = 9, 0, 0, 0
    with pytest.raises(IntegrityError), transaction.atomic():
        line.save()


def test_surplus_is_noted_but_not_counted(site):
    """16.3 : l'excédent est signalé et mis de côté, sans entrer au total."""
    linen = site.linen()
    batch = sent(site, linen, 10)
    back(site, batch, clean=10, extra=2)
    assert row_of(site, linen)["total"] == 10
    note = Notification.objects.filter(kind="laundry.batch_extra").first()
    assert note.params["quantity"] == 2
    assert batches.close(batch.pk, expected_version=3).status == "clos"


def test_only_the_batch_moves_its_linen(site):
    linen = site.linen()
    batch = sent(site, linen, 10)
    site.move(linen, 4, site.washing)
    refused("LINGE_EN_LOT", site.move, linen, 5, site.clean, site.washing)
    refused("LINGE_INSUFFISANT", site.move, linen, 15, site.clean, site.washing)
    ask = {
        "gesture_id": uuid4(),
        "linen_type_id": linen.pk,
        "place_id": site.washing.pk,
        "cause": "vol",
        "reason": "Disparu",
    }
    refused("LINGE_EN_LOT", discards.request, site.pk, quantity=5, **ask)
    site.move(linen, 4, site.clean, site.washing)
    moved = Movement.objects.get(source_id=batch.pk)
    refused("MOUVEMENT_FIGE", movements.reverse, moved.pk, note="Erreur")
    # L'inventaire de la buanderie ne prend pas non plus le linge d'un lot.
    count = counts.open_count(site.pk, place_id=site.washing.pk)
    row = {"linen_type_id": linen.pk, "counted": 7, "note": "Introuvables"}
    with acting(site.keeper):
        counts.save_lines(count.pk, [row])
        counts.submit(count.pk)
    refused("LINGE_EN_LOT", counts.approve, count.pk, expected_version=2)
    back(site, batch, clean=7, missing=3)
    refused("LINGE_EN_LOT", site.move, linen, 1, site.clean, site.washing)


def test_a_refused_loss_is_claimed_again(site):
    linen = site.linen()
    batch = sent(site, linen, 10)
    with acting(site.keeper):
        back(site, batch, clean=7, missing=3)
        answer(batch, "perdu", 3, site)
    line = batch.lines.get()
    assert batches.loss(line) == {"found": 0, "lost": 0, "waiting": 3, "to_claim": 0}
    with acting(site.head):
        discards.refuse(Discard.objects.get().pk, reason="Rappelez-les")
    assert batches.loss(batch.lines.get())["to_claim"] == 3
    refused("LOT_INCOHERENT", answer, batch, "rendu", 4, site)
    answer(batch, "rendu", 3, site)
    assert batches.close(batch.pk, expected_version=version(batch)).status == "clos"
    refused("LOT_CLOS", answer, batch, "rendu", 1, site)


def test_an_answer_sent_twice_counts_once(site):
    linen = site.linen()
    batch = sent(site, linen, 10)
    back(site, batch, clean=6, missing=4)
    for outcome in ("rendu", "perdu"):
        gesture = uuid4()
        for _ in range(2):
            answer(batch, outcome, 1, site, gesture_id=gesture)
    assert batches.loss(batch.lines.get()) == {"found": 1, "lost": 0, "waiting": 1, "to_claim": 2}


def test_preparing(site):
    linen, other = site.linen(), site.linen("Taie")
    refused("LIEU_INADAPTE", draft, site, (linen, 5), from_place_id=site.clean.pk)
    refused("LIEU_INADAPTE", draft, site, (linen, 5), to_place_id=site.repair.pk)
    refused("LIGNES_OBLIGATOIRES", draft, site)
    refused("ELEMENT_EN_DOUBLE", draft, site, (linen, 5), (linen, 1))
    batch = draft(site, (linen, 5), due_at=None)
    assert batch.number.startswith("LV-")
    refused("RETOUR_OBLIGATOIRE", batches.send, batch.pk, expected_version=1)
    values = {"from_place_id": site.dirty.pk, "to_place_id": site.washing.pk}
    lines = [{"linen_type_id": linen.pk, "quantity": 5}, {"linen_type_id": other.pk, "quantity": 2}]
    batches.update(batch.pk, expected_version=1, lines=lines, due_at=tomorrow(), **values)
    with pytest.raises(VersionConflict):
        batches.update(batch.pk, expected_version=1, lines=lines, **values)
    site.move(linen, 5, site.dirty)
    refused("LINGE_INSUFFISANT", batches.send, batch.pk, expected_version=2)
    assert where(site, linen)["sale"] == 5  # Tout part, ou rien.
    refused("LOT_AVANCE", back, site, batch, clean=5)
    refused("MOTIF_OBLIGATOIRE", batches.cancel, batch.pk, reason=" ")
    assert batches.cancel(batch.pk, reason="Doublon").status == "annule"
    refused("LOT_CLOS", batches.send, batch.pk, expected_version=3)
    refused("LOT_CLOS", slips.render, Batch.objects.get(pk=batch.pk))


def test_a_sent_batch_does_not_change(site):
    linen = site.linen()
    batch = sent(site, linen, 10)
    refused("LOT_AVANCE", batches.cancel, batch.pk, reason="Erreur")
    line = batch.lines.get()
    for act in (
        lambda: BatchLine.objects.filter(pk=line.pk).update(sent=11),
        lambda: BatchLine.objects.filter(pk=line.pk).delete(),
        lambda: Batch.objects.filter(pk=batch.pk).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            act()
    back(site, batch, clean=10)
    batches.close(batch.pk, expected_version=3)
    with pytest.raises(IntegrityError), transaction.atomic():
        Batch.objects.filter(pk=batch.pk).update(note="Autre")


def test_damaged_linen_may_be_repaired(site):
    linen = site.linen()
    batch = sent(site, linen, 10)
    refused(
        "LIEU_INADAPTE",
        batches.receive,
        batch.pk,
        expected_version=2,
        lines=[
            {"line_id": batch.lines.get().pk, "clean": 10, "rewash": 0, "damaged": 0, "missing": 0}
        ],
        clean_place_id=site.dirty.pk,
    )
    back(site, batch, scrap=False, clean=6, rewash=3, damaged=1)
    assert (where(site, linen)["en_reparation"], where(site, linen)["sale"]) == (1, 3)
    assert not Discard.objects.exists()
    assert batches.close(batch.pk, expected_version=3).status == "clos"


def test_a_provider_and_its_price(site):
    values = {"name": "Pressing", "state": "en_lavage", "provider_name": "Kivu Clean"}
    refused("PRIX_INCOMPLET", places.create, site.pk, price_basis="kilo", **values)
    refused("FOURNISSEUR_INCONNU", places.create, site.pk, provider_id=uuid4(), **values)
    outside = places.create(site.pk, price_basis="kilo", unit_price=Decimal("1.5"), **values)
    linen = site.linen()
    site.move(linen, 10, site.dirty)
    batch = draft(site, (linen, 10), to_place_id=outside.pk)
    refused("POIDS_OBLIGATOIRE", batches.send, batch.pk, expected_version=1)
    batches.update(
        batch.pk,
        expected_version=1,
        from_place_id=site.dirty.pk,
        to_place_id=outside.pk,
        lines=[{"linen_type_id": linen.pk, "quantity": 10}],
        due_at=tomorrow(),
        weight=Decimal("12.5"),
    )
    batches.send(batch.pk, expected_version=2)
    # Le prix change ensuite : le lot garde celui du départ.
    places.update(
        outside.pk, expected_version=1, price_basis="piece", unit_price=Decimal("2"), **values
    )
    batch = Batch.objects.get(pk=batch.pk)
    assert (batch.carrier, batches.expected_cost(batch, "USD")) == ("Kivu Clean", Decimal("18.75"))
    assert modules.check(site.tenant.establishment, "laundry")["blockers"] == [
        f"Lot de lavage {batch.number} (Kivu Clean)"
    ]
    assert slips.render(batch)["pdf"].startswith(b"%PDF")
    # Hors d'un lieu de lavage, il n'y a pas de prestataire.
    plain = places.create(site.pk, name="Office", state="propre", provider_name="Kivu Clean")
    assert plain.provider_name == ""


def test_a_late_batch_is_told_once(site):
    linen = site.linen()
    batch = sent(site, linen, 5)
    assert batches.warn_late() == 0
    Batch.objects.filter(pk=batch.pk).update(due_at=timezone.now() - datetime.timedelta(hours=1))
    assert board.of(site.pk)["late_batches"] == 1
    assert (batches.warn_late(), batches.warn_late()) == (1, 0)
    assert Notification.objects.filter(kind="laundry.batch_late").exists()


def test_the_loss_alert_needs_a_limit(site):
    linen = site.linen()
    back(site, sent(site, linen, 10), clean=9, missing=1)
    assert board.of(site.pk)["losses"][0]["high"] is False
    site.set("laundry.loss_alert_percent", 10)
    assert board.of(site.pk)["losses"][0]["high"] is True


def test_random_batches_keep_the_sum(site):
    """Lots, déplacements et pertes mêlés : la somme des états égale le total en circulation."""
    dice, linen, out = random.Random(7), site.linen(), 0  # noqa: S311
    site.set("laundry.approval_pieces", 1000)
    site.move(linen, 500, site.dirty)
    running = []
    for _ in range(120):
        act = dice.random()
        try:
            if act < 0.35:
                batch = draft(site, (linen, dice.randint(1, 40)))
                running.append(batches.send(batch.pk, expected_version=1))
            elif act < 0.7 and running:
                batch = running.pop(dice.randrange(len(running)))
                left = batch.lines.get().sent
                row = {}
                for kind in ("damaged", "missing", "rewash"):
                    row[kind] = dice.randint(0, min(left, 3))
                    left -= row[kind]
                back(site, batch, clean=left, **row)
                out += row["damaged"]
                if row["missing"]:
                    outcome = dice.choice(("rendu", "perdu"))
                    answer(batch, outcome, row["missing"], site)
                    out += row["missing"] if outcome == "perdu" else 0
                batches.close(batch.pk, expected_version=version(batch))
            else:
                source, to = dice.sample(site.places, 2)
                site.move(linen, dice.randint(1, 30), to, source)
        except Refused as error:
            assert error.detail.code in ("LINGE_INSUFFISANT", "LINGE_EN_LOT")
    assert Batch.objects.filter(status="clos").count() > 10
    assert row_of(site, linen)["total"] == 500 - out
    assert where(site, linen)["en_lavage"] >= sum(b.lines.get().sent for b in running)

"""Linge neuf, produits, linge des chambres et uniformes (6.1, 6.2, 6.4, 6.5 ; lot BL-L4)."""

import datetime
import io
import json
from decimal import Decimal as D
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.utils import timezone
from PIL import Image

from apps.core.models import DomainEvent, Membership, Notification
from apps.core.services import domain_events, modules
from apps.inventory.services import items, warehouses
from apps.inventory.services import movements as stock_moves
from apps.laundry.models import (
    BatchProduct,
    Discard,
    LinenPurchase,
    Movement,
    RoomChange,
    UniformIssue,
)
from apps.laundry.services import (
    batches,
    board,
    cleaning,
    counts,
    discards,
    movements,
    places,
    programs,
    reports,
    restock,
    stock,
    types,
    uniforms,
)
from apps.pms.models import HousekeepingTask, Room
from apps.pms.services import housekeeping
from apps.pms.tests.test_reservations import prepare
from apps.purchasing.models import PurchaseRequest

from .conftest import acting
from .test_api import api  # noqa: F401
from .test_batches import back, sent, where
from .test_linen import refused, row_of

pytestmark = pytest.mark.django_db


def article(site, code, unit, quantity, cost):
    item = items.create(establishment_id=site.pk, code=code, name=code.title(), unit=unit)
    stock_moves.receive(
        establishment_id=site.pk,
        source_type="essai",
        source_id=uuid4(),
        lines=[
            {
                "item_id": item.pk,
                "warehouse": site.depot,
                "quantity": D(quantity),
                "cost": D(cost),
            }
        ],
        business_date=stock_moves.day_of(site.pk),
    )
    return item


@pytest.fixture
def shop(site):
    """Un dépôt : 50 draps neufs à 8, 10 kg de lessive à 4."""
    modules.subscribe("inventory", starts_on=datetime.date(2020, 1, 1))
    modules.activate(site.pk, "inventory")
    site.depot = warehouses.serving(site.pk)
    site.new = article(site, "DRAP", "piece", 50, 8)
    site.powder = article(site, "LESSIVE", "kg", 10, 4)
    return site


# Linge neuf (RG-LIN-05).


def test_new_linen_leaves_the_stock_in_the_same_gesture(shop):
    linen = shop.linen(stock_item_id=shop.new.pk)
    assert row_of(shop, linen)["linked"]
    refused("ORIGINE_OBLIGATOIRE", shop.move, linen, 5, shop.clean)
    gesture = uuid4()
    for _ in range(2):
        moved = shop.move(linen, 20, shop.clean, warehouse_id=shop.depot.pk, gesture_id=gesture)
    assert items.total(shop.new) == 30 and row_of(shop, linen)["total"] == 20
    assert moved.unit_cost == 8 and shop.depot.name in moved.note
    # Trop peu en stock : ni l'un ni l'autre ne bouge.
    refused("STOCK_INSUFFISANT", shop.move, linen, 31, shop.clean, warehouse_id=shop.depot.pk)
    assert items.total(shop.new) == 30 and row_of(shop, linen)["total"] == 20
    # Du linge déjà dans l'hôtel ne sort pas du stock.
    shop.move(linen, 3, shop.clean, already_ours=True)
    assert items.total(shop.new) == 30 and row_of(shop, linen)["total"] == 23


def test_a_cancelled_entry_goes_back_to_the_stock(shop):
    linen = shop.linen(stock_item_id=shop.new.pk)
    moved = shop.move(linen, 20, shop.clean, warehouse_id=shop.depot.pk)
    movements.reverse(moved.pk, note="Erreur", may_discard=True)
    assert items.total(shop.new) == 50 and row_of(shop, linen)["total"] == 0


def test_only_an_item_counted_in_pieces_is_linked(shop):
    refused("UNITE_INVALIDE", shop.linen, stock_item_id=shop.powder.pk)
    refused("ARTICLE_INCONNU", shop.linen, stock_item_id=uuid4())
    linen = shop.linen()
    refused("ARTICLE_NON_RELIE", shop.move, linen, 1, shop.clean, warehouse_id=shop.depot.pk)


def test_without_the_stock_linen_enters_by_hand(shop):
    linen = shop.linen(stock_item_id=shop.new.pk)
    modules.read_only(shop.pk, "inventory")
    modules.deactivate(shop.pk, "inventory")
    shop.move(linen, 5, shop.clean)
    assert row_of(shop, linen)["total"] == 5 and not row_of(shop, linen)["linked"]
    # Le lien reste quand le type se corrige.
    types.update(
        linen.pk, expected_version=1, name="Drap", allotments=[], stock_item_id=shop.new.pk
    )
    linen.refresh_from_db()
    assert linen.stock_item_name == "Drap"


# Manque et rachat.


def test_a_shortage_is_told_once_when_the_total_goes_under_the_need(site):
    linen = site.linen(allotments=[{"target": "table", "units": 10, "quantity": 1, "sets": 1}])
    site.set("laundry.approval_pieces", 100)
    site.move(linen, 12, site.clean)

    def leave(quantity):
        discards.request(
            site.pk,
            gesture_id=uuid4(),
            linen_type_id=linen.pk,
            place_id=site.clean.pk,
            quantity=quantity,
            cause="rebut",
            reason="Usé",
        )

    told = DomainEvent.objects.filter(kind="laundry.linen_shortage")
    leave(2)
    assert not told.exists()
    leave(1)
    leave(1)
    assert told.count() == 1 and told.get().payload["total"] == 9
    assert Notification.objects.filter(kind="laundry.linen_shortage").count() >= 2


def test_missing_linen_is_asked_to_purchasing(shop):
    linen = shop.linen(stock_item_id=shop.new.pk)
    other = shop.linen("Nappe")
    assert restock.departments(shop.pk) == []
    wanted = {
        "operation_id": uuid4(),
        "needed_on": timezone.localdate(),
        "lines": [
            {"linen_type_id": linen.pk, "quantity": 30},
            {"linen_type_id": other.pk, "quantity": 4},
        ],
    }
    refused("ACHATS_INACTIF", restock.ask, shop.pk, department_id=uuid4(), **wanted)
    modules.subscribe("purchasing", starts_on=datetime.date(2020, 1, 1))
    modules.activate(shop.pk, "purchasing")
    wanted["department_id"] = restock.departments(shop.pk)[0]["id"]
    with acting(shop.keeper):
        numbers = {restock.ask(shop.pk, **wanted) for _ in range(2)}
    request = PurchaseRequest.objects.get()
    assert numbers == {request.number} and request.status == "soumise"
    assert set(request.lines.values_list("stock_item_id", "quantity")) == {
        (shop.new.pk, 30),
        (None, 4),
    }
    assert LinenPurchase.objects.count() == 2
    assert row_of(shop, linen)["asked"] == [{"number": request.number, "quantity": 30}]
    PurchaseRequest.objects.update(status="refusee")
    assert row_of(shop, linen)["asked"] == []


# Produits de lavage (6.5).


def washing(shop, basis="kilo", dose="20", unit="g"):
    return programs.create(
        shop.pk,
        name=f"Coton {basis}",
        basis=basis,
        products=[
            {"item_id": shop.powder.pk, "unit": unit, "dose": D(dose)},
            {"name": "Eau de javel", "unit": "cl", "dose": D(5)},
        ],
    )


def returned(shop, **values):
    linen = shop.linen(f"Drap {uuid4().hex[:6]}")
    batch = sent(shop, linen, 10, **values)
    return back(shop, batch, clean=10)


def test_closing_takes_the_products_out_of_the_stock(shop):
    program = washing(shop)
    batch = returned(shop, weight=D(50))
    closed = batches.close(
        batch.pk, expected_version=3, program_id=program.pk, warehouse_id=shop.depot.pk
    )
    assert (closed.program_name, closed.status) == ("Coton kilo", "clos")
    powder, bleach = BatchProduct.objects.order_by("position")
    assert (powder.planned, powder.used, powder.cost) == (1000, 1000, 4)
    assert (bleach.name, bleach.used, bleach.cost, bleach.warehouse_name) == (
        "Eau de javel",
        250,
        None,
        "",
    )
    assert items.total(shop.powder) == 9
    with pytest.raises(DatabaseError), transaction.atomic():
        BatchProduct.objects.filter(pk=powder.pk).update(used=1)


def test_the_real_dose_is_what_leaves(shop):
    program = washing(shop, basis="cycle", dose="2", unit="kg")
    powder, bleach = program.products.order_by("position")
    batch = returned(shop)
    close = {"expected_version": 3, "program_id": program.pk, "warehouse_id": shop.depot.pk}
    refused("CYCLES_OBLIGATOIRES", batches.close, batch.pk, **close)
    refused(
        "ELEMENT_INCONNU",
        batches.close,
        batch.pk,
        cycles=2,
        products=[{"product_id": uuid4(), "used": D(1)}],
        **close,
    )
    batches.close(
        batch.pk,
        cycles=2,
        products=[
            {"product_id": powder.pk, "used": D(5)},
            {"product_id": bleach.pk, "used": D(0)},
        ],
        **close,
    )
    assert items.total(shop.powder) == 5
    day = timezone.localdate()
    found = reports.of(shop.pk, start=day - datetime.timedelta(1), end=day)
    (row,) = found["programs"]
    assert (row["batches"], row["cycles"], row["weight"]) == (1, 2, None)
    javel, powder = row["products"]
    assert (powder["planned"], powder["used"], powder["gap_percent"]) == (4, 5, 25)
    assert powder["cost"] == 20 and powder["per_kilo"] is None
    assert (javel["used"], javel["cost"]) == (0, 0)


def test_a_missing_product_or_weight_stops_the_closing(shop):
    program = washing(shop, dose="1", unit="kg")
    batch = returned(shop)
    close = {"expected_version": 3, "program_id": program.pk}
    refused("POIDS_OBLIGATOIRE", batches.close, batch.pk, **close)
    refused("DEPOT_OBLIGATOIRE", batches.close, batch.pk, weight=D(5), **close)
    refused(
        "STOCK_INSUFFISANT",
        batches.close,
        batch.pk,
        weight=D(11),
        warehouse_id=shop.depot.pk,
        **close,
    )
    batch.refresh_from_db()
    assert (batch.status, batch.weight, batch.products.count()) == ("recu", None, 0)
    assert items.total(shop.powder) == 10
    # Sans programme, le lot se clôt comme avant.
    batches.close(batch.pk, expected_version=3)


def test_a_provider_uses_its_own_products(shop):
    program = washing(shop)
    outside = places.create(shop.pk, name="Pressing", state="en_lavage", provider_name="Pressing")
    batch = returned(shop, to_place_id=outside.pk, weight=D(5))
    refused(
        "PROGRAMME_INTERNE",
        batches.close,
        batch.pk,
        expected_version=3,
        program_id=program.pk,
        warehouse_id=shop.depot.pk,
    )
    batches.close(batch.pk, expected_version=3)
    event = DomainEvent.objects.get(kind="laundry.batch_closed")
    assert event.payload["number"] == batch.number


def test_without_the_stock_products_are_only_noted(shop):
    program = washing(shop)
    modules.read_only(shop.pk, "inventory")
    modules.deactivate(shop.pk, "inventory")
    batch = returned(shop, weight=D(10))
    batches.close(batch.pk, expected_version=3, program_id=program.pk)
    assert list(BatchProduct.objects.values_list("cost", flat=True)) == [None, None]
    row = programs.update(
        program.pk,
        expected_version=1,
        name="Coton",
        basis="kilo",
        products=[{"item_id": shop.powder.pk, "unit": "g", "dose": D(25)}],
    )
    assert row.products.get().name == "Lessive"
    refused(
        "STOCK_INACTIF",
        programs.update,
        program.pk,
        expected_version=2,
        name="Coton",
        basis="kilo",
        products=[{"item_id": uuid4(), "unit": "g", "dose": D(25)}],
    )


def test_a_program_checks_its_products(shop):
    def make(*products):
        return programs.create(shop.pk, name="X", basis="kilo", products=list(products))

    powder = {"item_id": shop.powder.pk, "unit": "g", "dose": D(1)}
    refused("UNITE_INVALIDE", make, {**powder, "unit": "l"})
    refused("ELEMENT_EN_DOUBLE", make, powder, powder)
    refused("NOM_OBLIGATOIRE", make, {"unit": "g", "dose": D(1)})
    row = make(powder)
    refused("CODE_EXISTANT", make, powder)
    programs.set_archived(row.pk, expected_version=1, archived=True)
    make(powder)


# Linge des chambres (RG-LIN-07).


@pytest.fixture
def hotel(site):
    """Deux draps par chambre, une serviette de plus dans le type de la première."""
    modules.subscribe("pms", starts_on=datetime.date(2020, 1, 1))
    modules.activate(site.pk, "pms")
    prepare(site.tenant)
    site.room = Room.objects.filter(establishment_id=site.pk).order_by("number").first()
    site.sheet = site.linen(allotments=[{"target": "chambre", "quantity": 2}])
    site.towel = site.linen(
        "Serviette",
        allotments=[
            {"target": "type_chambre", "target_ref": site.room.room_type_id, "quantity": 1}
        ],
    )
    for linen in (site.sheet, site.towel):
        site.move(linen, 10, site.rooms)
        site.move(linen, 10, site.clean)
    site.set(cleaning.AUTO, True)
    return site


def cleaned(site, reason="depart", **values):
    task = HousekeepingTask.objects.create(
        establishment_id=site.pk, room=site.room, day=timezone.localdate(), reason=reason
    )
    housekeeping.finish(task.pk, membership_id=None, may_manage=True, **values)
    domain_events.deliver()
    return task


def test_a_finished_room_moves_its_linen_once(hotel):
    task = cleaned(hotel)
    sheets, towels = where(hotel, hotel.sheet), where(hotel, hotel.towel)
    assert (sheets["propre"], sheets["en_service"], sheets["sale"]) == (8, 10, 2)
    assert (towels["propre"], towels["en_service"], towels["sale"]) == (9, 10, 1)
    row = RoomChange.objects.get()
    assert (row.room, row.wanted, row.placed, row.collected) == (hotel.room.number, 3, 3, 3)
    # Contrôle refusé, ménage refait : la même tâche ne déplace rien de plus.
    housekeeping.inspect(hotel.room.pk, passed=False, reason="Poussière")
    housekeeping.finish(task.pk, membership_id=None, may_manage=True)
    domain_events.deliver()
    assert where(hotel, hotel.sheet) == sheets and RoomChange.objects.count() == 1
    assert board.of(hotel.pk)["cleaning"] == {"automatic": True, "rooms": 1, "problems": []}


@pytest.mark.parametrize(
    ("reason", "values", "moves"),
    [
        ("recouche", {}, False),
        ("recouche", {"linen_changed": True}, True),
        ("depart", {"linen_changed": False}, False),
        ("arrivee", {}, True),
    ],
)
def test_linen_moves_when_it_was_changed(hotel, reason, values, moves):
    cleaned(hotel, reason, **values)
    assert RoomChange.objects.exists() is moves


def test_nothing_moves_unless_the_hotel_asks(hotel):
    assert housekeeping.asks_linen(hotel.pk)
    hotel.set(cleaning.AUTO, False)
    assert not housekeeping.asks_linen(hotel.pk)
    cleaned(hotel)
    assert where(hotel, hotel.sheet)["sale"] == 0


def test_missing_linen_never_stops_the_cleaning(hotel):
    hotel.move(hotel.sheet, 9, hotel.dirty, hotel.clean)
    cleaned(hotel)
    assert where(hotel, hotel.sheet)["propre"] == 0
    (row,) = board.of(hotel.pk)["cleaning"]["problems"]
    assert row == {"room": hotel.room.number, "problem": "1 × Drap double"}


def test_each_floor_has_its_own_office(hotel):
    office = places.create(
        hotel.pk,
        name="Office",
        state="propre",
        after_cleaning=True,
        floor=hotel.room.floor or "1",
    )
    Room.objects.filter(pk=hotel.room.pk).update(floor=office.floor)
    # Deux lieux propres : sans choix pour les autres étages, rien ne se devine.
    assert cleaning.places_for(hotel.pk, office.floor)["propre"] == office
    assert cleaning.places_for(hotel.pk, "99")["propre"] is None
    refused(
        "LIEU_EN_DOUBLE",
        places.create,
        hotel.pk,
        name="Office bis",
        state="propre",
        after_cleaning=True,
        floor=office.floor,
    )
    hotel.move(hotel.sheet, 5, office, hotel.clean)
    cleaned(hotel)
    moved = Movement.objects.filter(source_type=cleaning.SOURCE, linen_type=hotel.sheet)
    assert set(moved.values_list("from_place__name", flat=True)) == {"Office", "Chambres"}


# Uniformes (6.4).


def signature():
    picture = io.BytesIO()
    Image.new("RGB", (60, 20), "white").save(picture, "PNG")
    return picture.getvalue()


@pytest.fixture
def dressed(site):
    """Dix vestes propres ; Lino en a reçu trois."""
    site.jacket = site.linen("Veste", uniform=True)
    site.move(site.jacket, 10, site.clean)
    with acting(site.keeper):
        site.issue = give(site, member_id=site.keeper.pk, signature=signature())
    return site


def give(site, quantity=3, **values):
    values.setdefault("gesture_id", uuid4())
    return uniforms.issue(
        site.pk,
        linen_type_id=values.pop("linen", site.jacket).pk,
        from_place_id=site.clean.pk,
        place_id=site.rooms.pk,
        quantity=quantity,
        **values,
    )


def test_a_uniform_is_given_against_a_signature(dressed):
    row = dressed.issue
    assert (row.person_name, row.held) == ("lino T", 3) and row.signature.sha256
    assert where(dressed, dressed.jacket)["en_service"] == 3
    refused("SIGNATURE_OBLIGATOIRE", give, dressed, person_name="Jean")
    refused("NOM_OBLIGATOIRE", give, dressed, on_paper=True)
    refused("ELEMENT_INCONNU", give, dressed, member_id=uuid4(), on_paper=True)
    refused("PAS_UN_UNIFORME", give, dressed, linen=dressed.linen(), person_name="J", on_paper=True)
    gesture = uuid4()
    for _ in range(2):
        paper = give(dressed, 1, person_name=" Jean ", on_paper=True, gesture_id=gesture)
    assert (paper.person_name, paper.signature) == ("Jean", None)
    assert where(dressed, dressed.jacket)["en_service"] == 4
    with pytest.raises(DatabaseError), transaction.atomic():
        UniformIssue.objects.filter(pk=row.pk).update(quantity=1)


def test_a_given_uniform_only_comes_back_from_its_holder(dressed):
    refused("LINGE_REMIS", dressed.move, dressed.jacket, 1, dressed.dirty, dressed.rooms)
    moved = Movement.objects.get(source_type=movements.UNIFORM)
    refused("MOUVEMENT_FIGE", movements.reverse, moved.pk, note="Erreur")
    refused(
        "UNIFORME_REMIS",
        types.update,
        dressed.jacket.pk,
        expected_version=1,
        name="Veste",
        allotments=[],
    )
    gesture = uuid4()
    for _ in range(2):
        row = uniforms.give_back(
            dressed.issue.pk, gesture_id=gesture, quantity=2, to_place_id=dressed.dirty.pk
        )
    assert (row.returned, row.held) == (2, 1)
    refused(
        "QUANTITE_INVALIDE",
        uniforms.give_back,
        row.pk,
        gesture_id=uuid4(),
        quantity=2,
        to_place_id=dressed.dirty.pk,
    )
    refused(
        "LIEU_INADAPTE",
        uniforms.give_back,
        row.pk,
        gesture_id=uuid4(),
        quantity=1,
        to_place_id=dressed.washing.pk,
    )
    uniforms.give_back(row.pk, gesture_id=uuid4(), quantity=1, to_place_id=dressed.clean.pk)
    assert not uniforms.outstanding().exists()


def test_a_worn_uniform_is_swapped_for_a_clean_one(dressed):
    gesture = uuid4()
    for _ in range(2):
        row = uniforms.swap(
            dressed.issue.pk,
            gesture_id=gesture,
            quantity=2,
            dirty_place_id=dressed.dirty.pk,
            clean_place_id=dressed.clean.pk,
        )
    found = where(dressed, dressed.jacket)
    assert row.held == 3
    assert (found["propre"], found["en_service"], found["sale"]) == (5, 3, 2)


def test_a_lost_uniform_waits_for_an_agreement(dressed):
    def lose():
        with acting(dressed.keeper):
            return uniforms.lose(
                dressed.issue.pk, gesture_id=uuid4(), quantity=1, cause="perte", reason="Égarée"
            )

    assert (lose().held, where(dressed, dressed.jacket)["en_service"]) == (2, 3)
    refused("LINGE_REMIS", dressed.move, dressed.jacket, 1, dressed.dirty, dressed.rooms)
    with acting(dressed.head):
        discards.refuse(Discard.objects.get().pk, reason="Retrouvée au vestiaire")
    dressed.issue.refresh_from_db()
    assert dressed.issue.held == 3
    lose()
    with acting(dressed.head):
        discards.approve(Discard.objects.get(status="a_approuver").pk)
    dressed.issue.refresh_from_db()
    assert (dressed.issue.lost, dressed.issue.held) == (1, 2)
    assert where(dressed, dressed.jacket)["en_service"] == 2


def test_given_uniforms_are_not_counted_in_the_place(dressed):
    dressed.move(dressed.jacket, 2, dressed.rooms, dressed.clean)
    with acting(dressed.keeper):
        count = counts.open_count(dressed.pk, place_id=dressed.rooms.pk)
        line = {"linen_type_id": dressed.jacket.pk, "counted": 1, "note": "Une de moins"}
        counts.save_lines(count.pk, [line])
        counts.submit(count.pk)
    assert count.lines.get().expected == 2
    with acting(dressed.head):
        counts.approve(count.pk, expected_version=2)
    assert where(dressed, dressed.jacket)["en_service"] == 4


# Rapport et routes.


def test_the_report_counts_what_entered_left_and_wore(site):
    linen = site.linen(life_washes=5, replacement_cost="8")
    site.move(linen, 20, site.clean)
    wrong = site.move(linen, 7, site.clean)
    movements.reverse(wrong.pk, note="Erreur", may_discard=True)
    site.set("laundry.approval_pieces", 100)
    batch = sent(site, site.linen("Taie"), 10)
    back(site, batch, clean=10)
    batches.close(batch.pk, expected_version=3)
    discards.request(
        site.pk,
        gesture_id=uuid4(),
        linen_type_id=linen.pk,
        place_id=site.clean.pk,
        quantity=2,
        cause="vol",
        reason="Disparus",
    )
    day = timezone.localdate()
    found = reports.of(site.pk, start=day - datetime.timedelta(1), end=day)
    sheet, case = found["linen"]
    assert (sheet["entered"], sheet["left"], sheet["cost"]) == (
        20,
        [{"cause": "vol", "quantity": 2}],
        16,
    )
    assert (case["washed"], case["worn"], sheet["worn"]) == (10, None, 0)
    assert found["without_program"] == 1
    refused("PERIODE_INVALIDE", reports.of, site.pk, start=day, end=day - datetime.timedelta(1))


def test_uniform_routes(api, client, dressed):  # noqa: F811
    listed = api(dressed.keeper, "get", "uniforms").json()["results"]
    assert [(r["person"], r["held"], r["signed"], r["left"]) for r in listed] == [
        ("lino T", 3, True, False)
    ]
    assert "lino T" in {p["name"] for p in api(dressed.keeper, "get", "uniforms/people").json()}
    path = f"uniforms/{dressed.issue.pk}/signature"
    assert api(dressed.keeper, "get", path)["Content-Type"] == "image/jpeg"
    body = {
        "gesture_id": str(uuid4()),
        "linen_type_id": str(dressed.jacket.pk),
        "from_place_id": str(dressed.clean.pk),
        "place_id": str(dressed.rooms.pk),
        "quantity": 1,
        "person_name": "Jean",
    }
    response = client.post(
        "/api/v1/laundry/uniforms",
        {"data": json.dumps(body), "signature": SimpleUploadedFile("s.png", signature())},
        headers={
            "X-Organisation-Id": str(dressed.tenant.organisation.pk),
            "X-Establishment-Id": str(dressed.pk),
        },
    )
    assert response.status_code == 201, response.content
    assert response.json()["signed"] is True
    with acting(dressed.keeper):
        Membership.objects.filter(pk=dressed.keeper.pk).update(status="suspended")
    listed = api(dressed.head, "get", "uniforms?search=lino").json()["results"]
    assert [r["left"] for r in listed] == [True]


def test_configuration_stays_with_the_administrator(api, shop):  # noqa: F811
    body = {
        "name": "Coton",
        "basis": "kilo",
        "products": [{"item_id": str(shop.powder.pk), "unit": "g", "dose": "12.5"}],
    }
    assert api(shop.keeper, "post", "programs", body).status_code == 403
    supply = api(shop.keeper, "get", "supply").json()
    assert supply["stock"] and "cost" not in json.dumps(supply)
    assert stock.choices(shop.pk)[0]["places"][0]["quantity"] == "50"

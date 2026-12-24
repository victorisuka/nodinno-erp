"""Lieux et équipements (spécifications 3.1 à 3.4)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Establishment
from apps.core.services import domain_events, modules
from apps.core.services.legal_entities import VersionConflict
from apps.maintenance.models import Equipment, Location, MeterReading, Team
from apps.maintenance.services import equipment, lists, locations, orders, requests
from apps.pms.services import rooms

pytestmark = pytest.mark.django_db


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected
    return str(error.value.detail)


def edited(row, **changes):
    values = {
        "name": row.name,
        "family_id": row.family_id,
        "criticality": row.criticality,
        "meter_unit": row.meter_unit,
        **changes,
    }
    return equipment.update(row.pk, expected_version=row.version, **values)


def test_activation_prepares_families_once(site):
    assert set(site.families) == set(lists.FAMILIES)
    lists.defaults(site.pk)
    assert len(site.families) == len(lists.FAMILIES)


def test_tree_reads_in_order(site):
    building = site.place("Aile nord", "batiment")
    second = site.place("Étage 10", "etage", building)
    first = site.place("Étage 2", "etage", building)
    site.place("Lingerie", "local", first)
    rows = locations.tree(list(locations.of_place(site.pk)))
    assert [(depth, path) for _, depth, path in rows] == [
        (0, "Aile nord"),
        (1, "Aile nord › Étage 2"),
        (2, "Aile nord › Étage 2 › Lingerie"),
        (1, "Aile nord › Étage 10"),
        (0, "Chaufferie"),
    ]
    refused(
        "PARENT_INVALIDE",
        locations.update,
        building.pk,
        expected_version=1,
        name="Aile nord",
        kind="batiment",
        parent_id=second.pk,
    )


def test_same_name_twice_in_one_place(site):
    refused("CODE_EXISTANT", site.place)
    site.place(parent=site.place("Sous-sol", "etage"))  # Ailleurs, le même nom est permis.


def test_used_place_is_archived_with_its_content_moved(site):
    """RG-EQU-05."""
    boiler, shelf = site.machine(), site.place("Étagère", "zone", site.boiler_room)
    room = site.boiler_room
    refused("ELEMENT_UTILISE", locations.remove, room.pk)
    refused("CONTENU_A_DEPLACER", locations.archive, room.pk, expected_version=1)
    refused("PARENT_INVALIDE", locations.archive, room.pk, expected_version=1, move_to=shelf.pk)
    target = site.place("Local technique")
    locations.archive(room.pk, expected_version=1, move_to=target.pk)
    boiler.refresh_from_db()
    shelf.refresh_from_db()
    assert boiler.location_id == target.pk and shelf.parent_id == target.pk
    assert boiler.moves.get().from_location_id == room.pk
    locations.remove(site.place("Essai").pk)


def test_place_with_open_work_stays(site):
    orders.create(site.pk, title="Purger", location_id=site.boiler_room.pk)
    refused("ELEMENT_UTILISE", locations.archive, site.boiler_room.pk, expected_version=1)


def test_place_of_another_establishment_is_unknown(site):
    entity = site.tenant.establishment.legal_entity_id
    twin = Establishment.objects.create(
        code="BIS", name="Bis", legal_entity_id=entity, address="x", type="hotel"
    )
    elsewhere = Location.objects.create(establishment=twin, name="Cave", kind="local")
    refused("ELEMENT_INCONNU", site.machine, place=elsewhere)
    refused("ELEMENT_INCONNU", orders.create, site.pk, title="x", location_id=elsewhere.pk)


# Chambres du PMS.


def hotel(site):
    return rooms.create_type(establishment_id=site.pk, code="DBL", name="Double", max_adults=2)


def room(site, kind, number, **more):
    found = rooms.create_room(establishment_id=site.pk, number=number, room_type_id=kind.pk, **more)
    domain_events.deliver()
    return found


def rows(site):
    return {path: row.status for row, _, path in locations.tree(list(locations.of_place(site.pk)))}


def test_rooms_come_from_the_pms(site):
    modules.read_only(site.pk, "pms")
    manual = site.place("101", "chambre")  # Sans hébergement, on la crée ici.
    modules.activate(site.pk, "pms")
    kind = hotel(site)
    first = room(site, kind, "101")
    second = room(site, kind, "201", building="Tour", floor="2")
    assert rows(site) == {
        "101": "actif",
        "Chaufferie": "actif",
        "Tour": "actif",
        "Tour › 2": "actif",
        "Tour › 2 › 201": "actif",
    }
    manual.refresh_from_db()
    assert manual.source_ref == str(first.pk)  # Adoptée, avec son historique.
    refused("CHAMBRE_DU_PMS", site.place, "102", "chambre")
    refused("CHAMBRE_DU_PMS", locations.archive, manual.pk, expected_version=manual.version)
    tower = Location.objects.get(name="Tour")
    floor = Location.objects.get(name="2")
    refused("CHAMBRE_DU_PMS", locations.archive, floor.pk, expected_version=1, move_to=tower.pk)
    # Renommer, déménager puis archiver la chambre là-bas.
    rooms.update_room(second.pk, expected_version=1, number="202", floor="3")
    domain_events.deliver()
    assert rows(site)["Tour › 3 › 202"] == "actif"
    rooms.set_room_archived(second.pk, True)
    domain_events.deliver()
    assert rows(site)["Tour › 3 › 202"] == "archive"


def test_two_rooms_swap_their_numbers(site):
    kind = hotel(site)
    a, b = room(site, kind, "101"), room(site, kind, "102")
    for pk, version, number in ((a.pk, 1, "tmp"), (b.pk, 1, "101"), (a.pk, 2, "102")):
        rooms.update_room(pk, expected_version=version, number=number)
    domain_events.deliver()
    places = {row.source_ref: row.name for row in Location.objects.filter(kind="chambre")}
    assert places == {str(a.pk): "102", str(b.pk): "101"}


def test_following_rooms_again_changes_nothing(site):
    room(site, hotel(site), "101", building="Tour", floor="1")
    before = list(Location.objects.order_by("pk").values_list("pk", "version", "updated_at"))
    locations.follow_rooms(site.pk)
    after = list(Location.objects.order_by("pk").values_list("pk", "version", "updated_at"))
    assert before == after


# Équipements.


def test_equipment_code_is_unique_and_automatic(site):
    first = site.machine()
    assert first.code == "EQ-H-ALPHA-00001"
    site.machine("Pompe", code="eq-h-alpha-00002")
    assert site.machine("Vanne").code == "EQ-H-ALPHA-00003"  # Le code pris à la main se saute.
    refused("CODE_EXISTANT", site.machine, code="EQ-H-ALPHA-00001")


def test_contained_equipment_follows_its_container(site):
    cold = site.machine("Chambre froide")
    motor = site.machine("Compresseur", parent_id=cold.pk)
    assert motor.location_id == cold.location_id
    refused("PARENT_INVALIDE", equipment.move, cold.pk, parent_id=motor.pk)
    kitchen = site.place("Cuisine")
    equipment.move(cold.pk, location_id=kitchen.pk)
    motor.refresh_from_db()
    assert motor.location_id == kitchen.pk and motor.moves.count() == 1


def test_equipment_with_history_leaves_instead_of_being_deleted(site):
    """RG-EQU-01 et RG-EQU-02."""
    boiler = site.machine()
    order = orders.create(site.pk, title="Purger", equipment_id=boiler.pk)
    refused("ELEMENT_UTILISE", equipment.remove, boiler.pk)
    refused("ELEMENT_UTILISE", equipment.set_status, boiler.pk, "sorti", reason="Vendue")
    orders.cancel(order.pk, expected_version=1, reason="Erreur")
    refused("MOTIF_OBLIGATOIRE", equipment.set_status, boiler.pk, "sorti")
    equipment.set_status(boiler.pk, "sorti", reason="Vendue")
    refused("EQUIPEMENT_SORTI", orders.create, site.pk, title="x", equipment_id=boiler.pk)
    refused(
        "EQUIPEMENT_SORTI",
        requests.create,
        site.pk,
        description="x",
        family_id=site.families["Autre"].pk,
        equipment_id=boiler.pk,
    )
    equipment.remove(site.machine("Erreur").pk)


def test_meter_never_goes_back(site):
    """RG-EQU-03."""
    generator = site.machine("Groupe", meter_unit="heures")
    equipment.read_meter(generator.pk, value=Decimal("120"))
    refused("RELEVE_INVALIDE", equipment.read_meter, generator.pk, value=Decimal("119.9"))
    equipment.read_meter(generator.pk, value=Decimal("0"), replaced=True)
    reading = equipment.read_meter(generator.pk, value=Decimal("5"))
    generator.refresh_from_db()
    assert generator.meter_value == Decimal("5") and generator.readings.count() == 3
    refused(
        "RELEVE_INVALIDE",
        equipment.read_meter,
        generator.pk,
        value=Decimal("9"),
        read_at=timezone.now() - datetime.timedelta(days=1),
    )
    refused("RELEVE_INVALIDE", edited, generator, meter_unit="cycles")
    refused("RELEVE_INVALIDE", equipment.read_meter, site.machine("Table").pk, value=1)
    with pytest.raises(DatabaseError), transaction.atomic():
        MeterReading.objects.filter(pk=reading.pk).update(value=1)


def test_edit_is_versioned_and_audited(site):
    boiler = site.machine()
    edited(boiler, brand="Atlantic", warranty_until=datetime.date(2030, 1, 1))
    log = AuditLog.objects.get(action="equipment.edit")
    assert log.before["brand"] == "" and log.after["brand"] == "Atlantic"
    with pytest.raises(VersionConflict):
        edited(boiler, brand="Autre")
    refused(
        "DATES_INVALIDES",
        site.machine,
        "Pompe",
        warranty_from=datetime.date(2030, 1, 2),
        warranty_until=datetime.date(2030, 1, 1),
    )


def test_supplier_is_free_text_without_purchasing(site):
    boiler = site.machine(supplier_name=" Froid Service ")
    assert (boiler.supplier_ref, boiler.supplier_name) == (None, "Froid Service")
    assert equipment.suppliers(site.pk) == [] and equipment.assets(site.pk) == []
    refused("FOURNISSEUR_INCONNU", site.machine, "x", supplier_id=site.pk)
    refused("FICHE_INCONNUE", site.machine, "x", asset_id=site.pk)


def test_supplier_comes_from_purchasing(site):
    from apps.purchasing.services import suppliers

    for code in ("inventory", "purchasing"):
        modules.subscribe(code, starts_on=datetime.date(2020, 1, 1))
        modules.activate(site.pk, code)
    known = suppliers.create(name="Froid Service", establishment_id=site.pk)
    assert equipment.suppliers(site.pk) == [{"id": known.pk, "name": "Froid Service"}]
    boiler = site.machine(supplier_id=known.pk, supplier_name="ignoré")
    assert (boiler.supplier_ref, boiler.supplier_name) == (known.pk, "Froid Service")


def test_history_mixes_moves_readings_and_orders(site):
    generator = site.machine("Groupe", meter_unit="heures")
    equipment.move(generator.pk, location_id=site.place("Cour", "zone").pk)
    equipment.read_meter(generator.pk, value=Decimal("12"))
    orders.create(site.pk, title="Vidange", equipment_id=generator.pk)
    kinds = [item["kind"] for item in equipment.history(generator)]
    assert kinds == ["ordre", "releve", "deplacement"]


# Équipes.


def test_team_holds_only_technicians(site):
    team = lists.save_team(site.pk, name="Jour", user_ids=[site.tech.user_id, site.other.user_id])
    assert team.members.count() == 2
    refused(
        "EXECUTANT_INCONNU", lists.save_team, site.pk, name="Nuit", user_ids=[site.desk.user_id]
    )
    lists.save_team(
        site.pk, team_id=team.pk, expected_version=1, name="Jour", user_ids=[site.tech.user_id]
    )
    assert Team.objects.get().members.get().user_id == site.tech.user_id


def test_open_work_blocks_deactivation(site):
    order = orders.create(site.pk, title="Purger", location_id=site.boiler_room.pk)
    modules.read_only(site.pk, "maintenance")
    assert "ordre" in refused("OPERATIONS_EN_COURS", modules.deactivate, site.pk, "maintenance")
    orders.cancel(order.pk, expected_version=1, reason="Erreur")
    modules.deactivate(site.pk, "maintenance")
    assert Equipment.objects.count() == 0

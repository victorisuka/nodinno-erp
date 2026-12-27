"""Contingent de chambres vu du dossier (10.3, 12.5 et 16.3 ; décision 0089)."""

import datetime
from decimal import Decimal

import pytest

from apps.core.models import AuditLog, Notification
from apps.core.services import domain_events, modules, roles
from apps.core.services.legal_entities import VersionConflict
from apps.events.models import Booking, Lodging, LodgingLine
from apps.events.services import lodging, sheets
from apps.pms.models import RatePlan, Reservation, ReservationGroup
from apps.pms.services import allotments, groups, rooms

from .conftest import DAY
from .test_api import api  # noqa: F401 (fixture)
from .test_occupancy import refused
from .test_outcome import cancel, confirm, feast, fresh, told
from .test_quotes import sale  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal
ONE = datetime.timedelta(days=1)
RELEASE = DAY - 14 * ONE


@pytest.fixture
def hotel(sale):  # noqa: F811
    """Quatre chambres doubles, sans aucun tarif : seul le prix négocié compte."""
    house = sale
    modules.activate(house.pk, "pms")
    house.double = rooms.create_type(
        establishment_id=house.pk, code="DBL", name="Double", max_adults=2
    )
    for number in ("101", "102", "103", "104"):
        rooms.create_room(establishment_id=house.pk, number=number, room_type_id=house.double.pk)
    house.plan = RatePlan.objects.get(establishment_id=house.pk, code="RO")
    feast(house)
    return house


def row(house, count=3, **values):
    return {
        "room_type_id": house.double.pk,
        "plan_id": house.plan.pk,
        "arrival": DAY,
        "departure": DAY + 2 * ONE,
        "rooms": count,
        "adults": 2,
        "price": D(70),
        **values,
    }


def save(house, *lines, release_on=RELEASE, billing="responsable"):
    found = Lodging.objects.filter(booking=house.booking).first()
    return lodging.save(
        house.booking.pk,
        expected_version=found and found.version,
        billing=billing,
        release_on=release_on,
        lines=list(lines),
    )


def sold(house):
    """Confirme, puis laisse passer les messages entre modules."""
    confirm(house, reason="Ambassade", may_override=True)
    domain_events.deliver()


def seen(house):
    return lodging.view(fresh(house))


def test_la_demande_part_avec_la_confirmation(hotel):
    save(hotel, row(hotel))
    refused("NON_VENDU", lodging.ask, hotel.booking.pk)
    assert not Reservation.objects.exists()
    confirm(hotel, reason="Ambassade", may_override=True)
    assert not Reservation.objects.exists()  # L'hôtel ne retient jamais la confirmation.
    domain_events.deliver()
    found = seen(hotel)
    assert found["lodging"].status == "accorde" and found["lines"][0].granted == 3
    (line,) = found["situation"]
    assert (line["held"], line["named"], line["unnamed"]) == (3, 0, 3)
    group = ReservationGroup.objects.get()
    assert group.leader_id == hotel.client.pk and hotel.booking.number in group.name
    assert told("events.lodging_short") == 0
    # Une seconde demande ne prend rien de plus.
    lodging.ask(hotel.booking.pk)
    assert Reservation.objects.count() == 3


def test_l_evenement_reste_confirme_quand_l_hotel_n_a_pas_tout(hotel):
    save(hotel, row(hotel, 6))
    sold(hotel)
    assert fresh(hotel).status == "confirme"
    found = seen(hotel)
    assert (
        found["lodging"].status == "partiel"
        and "4 chambre(s) libre(s) pour 6" in found["lines"][0].reason
    )
    note = Notification.objects.get(kind="events.lodging_short")
    assert (note.params["granted"], note.params["asked"]) == (4, 6)
    # Deux chambres de plus existent : on ne redemande que ce qui manque.
    for number in ("105", "106"):
        rooms.create_room(establishment_id=hotel.pk, number=number, room_type_id=hotel.double.pk)
    lodging.ask(hotel.booking.pk)
    found = seen(hotel)
    assert found["lodging"].status == "accorde" and found["lines"][0].reason == ""
    assert Reservation.objects.count() == 6 and ReservationGroup.objects.count() == 1


def test_un_refus_complet_se_dit(hotel):
    from apps.socle.models import Customer

    save(hotel, row(hotel))
    Customer.objects.filter(pk=hotel.client.pk).update(
        kind="societe", company_name="Mines", credit_limit=D(1)
    )
    sold(hotel)
    found = seen(hotel)["lodging"]
    assert found.status == "refuse" and "Plafond" in found.answer
    assert told("events.lodging_short") == 1 and not Reservation.objects.exists()


def test_une_ligne_accordee_ne_fait_qu_augmenter(hotel):
    save(hotel, row(hotel, 2))
    sold(hotel)
    refused("CONTINGENT_ACCORDE", save, hotel, row(hotel, 1))
    refused("CONTINGENT_ACCORDE", save, hotel, row(hotel, 2, price=D(60)))
    refused("CONTINGENT_ACCORDE", save, hotel, row(hotel, 1, arrival=DAY - ONE))
    refused("CONTINGENT_ACCORDE", save, hotel, row(hotel, 2), billing="occupant")
    save(hotel, row(hotel, 3), row(hotel, 1, arrival=DAY - ONE))
    assert seen(hotel)["lodging"].status == "partiel"
    lodging.ask(hotel.booking.pk)
    assert [r.granted for r in seen(hotel)["lines"]] == [3, 1]


def test_ce_qui_se_refuse_a_la_saisie(hotel):
    refused("DATES_INVALIDES", save, hotel, row(hotel, departure=DAY))
    refused(
        "DATES_INVALIDES", save, hotel, row(hotel, arrival=DAY + 5 * ONE, departure=DAY + 6 * ONE)
    )
    refused("CAPACITE_DEPASSEE", save, hotel, row(hotel, adults=3))
    refused("LIGNE_EN_DOUBLE", save, hotel, row(hotel), row(hotel))
    refused("LIGNE_OBLIGATOIRE", save, hotel)
    refused("LIBERATION_INVALIDE", save, hotel, row(hotel), release_on=DAY + ONE)
    refused("TYPE_INCONNU", save, hotel, row(hotel, room_type_id=hotel.plan.pk))
    refused("PLAN_INCONNU", save, hotel, row(hotel, plan_id=hotel.double.pk))
    save(hotel, row(hotel))
    with pytest.raises(VersionConflict):
        lodging.save(
            hotel.booking.pk,
            expected_version=None,
            billing="mixte",
            release_on=RELEASE,
            lines=[row(hotel)],
        )


def test_l_annulation_rend_toutes_les_chambres(hotel):
    save(hotel, row(hotel))
    sold(hotel)
    named = Reservation.objects.first()
    groups.set_rooming(
        named.group_id,
        [{"reservation_id": named.pk, "first_name": "Jean", "last_name": "Mbuyi"}],
    )
    cancel(hotel)
    domain_events.deliver()
    domain_events.deliver()  # L'hôtel répond par un message.
    assert set(Reservation.objects.values_list("status", flat=True)) == {"annulee"}
    assert Reservation.objects.filter(penalty__gt=0).count() == 0
    assert LodgingLine.objects.get().released == 3
    assert told("events.lodging_released") == 0  # Le responsable vient de l'annuler lui-même.


def test_la_liberation_previent_et_change_la_fiche(hotel, monkeypatch):
    save(hotel, row(hotel))
    sold(hotel)
    sheets.set_team(hotel.pk, "hebergement", [hotel.person("ida", "responsable_banquet").user_id])
    sheet = sheets.create(hotel.booking.pk)
    sheets.publish(hotel.booking.pk, expected_version=sheet.version)
    shown = sheets.view(fresh(hotel), user_id=hotel.seller.user_id, sees_all=True)
    part = next(p for p in shown["parts"] if p["team"] == "hebergement")
    entry = next(e for e in part["entries"] if e["kind"] == "chambres")
    assert (entry["label"], entry["quantity"]) == ("Double", "3")
    assert (entry["on_date"], entry["to_date"]) == ("2090-03-08", "2090-03-10")

    named = Reservation.objects.first()
    groups.set_rooming(
        named.group_id,
        [{"reservation_id": named.pk, "first_name": "Jean", "last_name": "Mbuyi"}],
    )
    assert not sheets.stale(sheets.current(fresh(hotel)), fresh(hotel))
    monkeypatch.setattr(rooms, "clock_day", lambda place: RELEASE)
    assert allotments.release_due() == 2
    domain_events.deliver()
    note = Notification.objects.get(kind="events.lodging_released")
    assert note.params["rooms"] == 2 and told("events.sheet_outdated") >= 1
    assert lodging.announced(fresh(hotel))[0]["rooms"] == 1


def test_changer_la_date_et_rendre_avant(hotel):
    save(hotel, row(hotel))
    sold(hotel)
    save(hotel, row(hotel), release_on=RELEASE + 3 * ONE)
    assert ReservationGroup.objects.get().release_on == RELEASE + 3 * ONE
    version = Lodging.objects.get().version
    assert lodging.release(hotel.booking.pk, expected_version=version) == 3
    domain_events.deliver()
    assert seen(hotel)["unnamed"] == 0 and told("events.lodging_released") == 0
    refused("RIEN_A_RENDRE", lodging.release, hotel.booking.pk, expected_version=version + 1)
    assert AuditLog.objects.filter(action="event_lodging.release").count() == 1


def stop(house):
    modules.read_only(house.pk, "pms")
    modules.deactivate(house.pk, "pms")


def test_sans_hebergement_les_chambres_restent_au_devis(sale):  # noqa: F811
    stop(sale)
    assert lodging.view(sale.booking)["available"] is False
    sale.double = sale.plan = sale.booking
    refused("HEBERGEMENT_INACTIF", save, sale, row(sale))
    feast(sale)
    sold(sale)  # Aucun contingent : la confirmation ne demande rien.
    cancel(sale)
    domain_events.deliver()


def test_un_module_arrete_entre_temps_se_dit(hotel):
    save(hotel, row(hotel))
    stop(hotel)
    sold(hotel)
    assert "pas actif" in seen(hotel)["lodging"].answer


def test_un_dossier_ferme_ne_demande_plus(hotel):
    save(hotel, row(hotel))
    sold(hotel)
    Booking.objects.filter(pk=hotel.booking.pk).update(status="clos")
    refused("DOSSIER_FERME", save, hotel, row(hotel, 4))
    refused("NON_VENDU", lodging.ask, hotel.booking.pk)


def test_l_api_et_les_droits(hotel, api):  # noqa: F811
    pk, seller = hotel.booking.pk, api(hotel.seller)
    empty = seller("get", "lodging", pk).json()
    assert empty["available"] and empty["lodging"] is None and empty["types"][0]["name"] == "Double"
    line = {
        "room_type_id": str(hotel.double.pk),
        "plan_id": str(hotel.plan.pk),
        "arrival": "2090-03-08",
        "departure": "2090-03-10",
        "rooms": 3,
        "adults": 2,
        "price": "70",
    }
    body = {"version": None, "billing": "mixte", "release_on": "2090-02-22", "lines": [line]}
    data = seller("put", "lodging", pk, body=body).json()
    assert data["lodging"]["status"] == "prevu" and data["lines"][0]["price"] == "70.00"
    assert seller("put", "lodging", pk, body=body).status_code == 409
    sold(hotel)
    data = seller("get", "lodging", pk).json()
    assert data["situation"][0]["unnamed"] == 3 and data["groups"][0]["number"].startswith("GRP-")
    version = {"version": data["lodging"]["version"]}
    reader = roles.create_role(actor=None, name="Lecture", permissions={"event.view": None})
    hotel.reader = hotel.person("luc")
    roles.assign(
        actor=None,
        membership_id=hotel.reader.pk,
        role_id=reader.pk,
        scope="organisation",
        establishment_ids=[],
    )
    watcher = api(hotel.reader)
    assert watcher("get", "lodging", pk).status_code == 200
    assert watcher("put", "lodging", pk, body=body).status_code == 403
    assert watcher("post", "lodging-ask", pk, body=version).status_code == 403
    assert watcher("post", "lodging-release", pk, body=version).status_code == 403
    seller = api(hotel.seller)
    assert seller("post", "lodging-ask", pk, body=version).status_code == 200
    data = seller("post", "lodging-release", pk, body=version).json()
    assert data["unnamed"] == 0 and data["situation"][0]["freed"] == 3

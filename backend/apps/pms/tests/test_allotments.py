"""Contingent de chambres demandé par un autre module (Événements, 10.3 ; décision 0089)."""

import threading
import uuid
from decimal import Decimal

import pytest
from django.db import connections

from apps.core.context import tenant_context
from apps.core.models import AuditLog, DomainEvent
from apps.pms.models import BookingSource, Reservation, ReservationGroup
from apps.pms.services import allotments, availability, groups, reservations, rooms, stays, tariffs
from apps.socle.services import customers

from .test_reservations import DAY, alpha, book, held, prepare, refused  # noqa: F401 (fixture)

D = Decimal
HOLDER = "events:essai"
db = pytest.mark.django_db


@pytest.fixture
def h(alpha):  # noqa: F811
    return prepare(alpha, room_count=4)


def ask(h, count=3, *, offset=20, nights=2, price="70", holder=HOLDER, release=10, **line):
    arrival = h["start"] + offset * DAY
    return allotments.request(
        establishment_id=h["eid"],
        holder=holder,
        name="Mariage Ilunga",
        leader_id=h["tenant"].customer.pk,
        billing="responsable",
        release_on=h["start"] + release * DAY,
        lines=[
            {
                "room_type_id": h["type"].pk,
                "plan_id": h["plan"].pk,
                "arrival": arrival,
                "departure": arrival + nights * DAY,
                "rooms": count,
                "adults": 2,
                "price": D(price),
                **line,
            }
        ],
    )


def rows():
    return Reservation.objects.filter(group__holder=HOLDER).order_by("number")


def free(h, offset=20):
    day = h["start"] + offset * DAY
    return availability.nightly(h["type"], day, day + DAY)[0]["free"]


def later(monkeypatch, h, days):
    monkeypatch.setattr(rooms, "clock_day", lambda place: h["start"] + days * DAY)


def person(name):
    return {"first_name": "Jean", "last_name": name}


@db
def test_le_contingent_retire_les_chambres_de_la_vente_au_prix_negocie(h):
    assert ask(h) == [{"granted": 3, "reason": ""}]
    group = ReservationGroup.objects.get(holder=HOLDER)
    assert group.release_on == h["start"] + 10 * DAY and group.number.startswith("GRP-")
    assert free(h) == 1 and rows().count() == 3
    first = rows()[0]
    # 70 par nuit au lieu de 80, TVA de 16 % en plus.
    assert [n.price for n in first.nights.all()] == [D(70), D(70)] and first.total == D("162.40")
    assert first.awaiting_name and first.source.code == "EVENEMENT"


@db
def test_l_hotel_accorde_ce_qui_est_libre_et_dit_ce_qui_manque(h):
    book(h, offset=21, nights=1)
    (answer,) = ask(h, 4)
    day = f"{h['start'] + 21 * DAY:%d/%m/%Y}"
    assert answer["granted"] == 3 and "3 chambre(s) libre(s) pour 4" in answer["reason"]
    assert day in answer["reason"]
    # Le complément rejoint le même groupe dès qu'une chambre se libère.
    reservations.cancel(
        Reservation.objects.get(group=None).pk, reason="Annulé", held=held(h), waive=False
    )
    assert ask(h, 1)[0]["granted"] == 1
    assert ReservationGroup.objects.count() == 1 and rows().count() == 4


@db
def test_rien_de_libre_ne_cree_aucun_groupe(h):
    for _ in range(4):
        book(h, offset=20)
    assert ask(h, 2)[0]["granted"] == 0
    assert not ReservationGroup.objects.exists()


@db
def test_un_refus_d_une_ligne_s_explique(h):
    assert "Capacité" in ask(h, adults=9)[0]["reason"]
    assert "n'existe plus" in ask(h, room_type_id=uuid.uuid4())[0]["reason"]
    assert "n'existe plus" in ask(h, plan_id=uuid.uuid4())[0]["reason"]
    assert not ReservationGroup.objects.exists()


@db
def test_le_plafond_de_credit_se_controle_sur_le_groupe(h):
    from apps.socle.models import Customer

    Customer.objects.filter(pk=h["tenant"].customer.pk).update(
        kind="societe", company_name="Mines", credit_limit=D(200)
    )
    refused("PLAFOND_DEPASSE", ask, h, 3)
    assert not Reservation.objects.exists() and not ReservationGroup.objects.exists()


@db
def test_la_date_de_liberation_est_a_venir_et_avant_la_premiere_arrivee(h):
    refused("LIBERATION_INVALIDE", ask, h, release=0)
    refused("LIBERATION_INVALIDE", ask, h, release=21)
    assert ask(h, release=20)[0]["granted"] == 3


@db
def test_les_noms_puis_la_liberation_sans_penalite(h, monkeypatch):
    # Un plan qui facture tout, quelle que soit la date.
    tariffs.update_plan(
        h["plan"].pk,
        expected_version=h["plan"].version,
        cancellation_hours=9000,
        penalty_kind="pourcentage",
        penalty_value=D(100),
    )
    ask(h)
    group = ReservationGroup.objects.get()
    first, second, _third = rows()
    groups.set_rooming(group.pk, [{"reservation_id": first.pk, **person("Mbuyi")}])
    # Le client prend lui-même une chambre : elle a son nom, elle ne se libère pas.
    leader = group.leader
    groups.set_rooming(
        group.pk,
        [
            {
                "reservation_id": second.pk,
                "first_name": leader.first_name,
                "last_name": leader.last_name or leader.company_name,
                "customer_id": leader.pk,
            }
        ],
    )
    (line,) = allotments.situation(HOLDER)["lines"]
    assert (line["held"], line["named"], line["unnamed"]) == (3, 2, 1)

    later(monkeypatch, h, 9)
    assert allotments.release_due() == 0
    later(monkeypatch, h, 10)
    assert allotments.release_due() == 1 and allotments.release_due() == 0
    (line,) = allotments.situation(HOLDER)["lines"]
    assert (line["held"], line["named"], line["unnamed"], line["freed"]) == (2, 2, 0, 1)
    gone = rows().get(status="annulee")
    assert gone.penalty == 0 and gone.penalty_invoice is None and free(h) == 2
    event = DomainEvent.objects.get(kind="reservation_group.released")
    assert event.payload["rooms"] == 1 and event.payload["automatic"] is True
    # Une chambre nommée suit à nouveau la règle de son plan.
    first.refresh_from_db()
    assert reservations.penalty(first) == D(140)


@db
def test_le_responsable_se_nomme_par_la_liste(h):
    me = customers.create(kind="personne", first_name="Aline", last_name="Kabeya")
    h["tenant"].customer = me
    ask(h, 1)
    entry = {"reservation_id": rows()[0].pk, "first_name": "Aline", "last_name": "Kabeya"}
    groups.set_rooming(ReservationGroup.objects.get().pk, [entry])
    row = rows()[0]
    assert not row.awaiting_name and row.customer_id == me.pk


@db
def test_changer_la_date_de_liberation(h, monkeypatch):
    ask(h)
    refused("LIBERATION_INVALIDE", allotments.postpone, HOLDER, h["start"] + 25 * DAY)
    allotments.postpone(HOLDER, h["start"] + 15 * DAY)
    later(monkeypatch, h, 12)
    assert allotments.release_due() == 0
    assert AuditLog.objects.filter(action="group.release_date").count() == 1


@db
def test_rendre_avant_la_date_puis_tout_annuler(h):
    ask(h)
    group = ReservationGroup.objects.get()
    groups.set_rooming(group.pk, [{"reservation_id": rows()[0].pk, **person("Mbuyi")}])
    assert allotments.release(HOLDER, reason="Moins de monde") == 2
    assert allotments.release(HOLDER, reason="Moins de monde") == 0
    assert allotments.release(HOLDER, reason="Annulé", everything=True) == 1
    assert free(h) == 4 and not rows().exclude(status="annulee").exists()
    # Une nouvelle demande ouvre un nouveau groupe.
    ask(h, 1)
    assert len(allotments.situation(HOLDER)["groups"]) == 2


@db
def test_un_client_arrive_n_est_jamais_libere(h, monkeypatch):
    customers.update_sensitive(
        h["tenant"].customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0009"}]
    )
    ask(h, 2, offset=1, release=1)
    monkeypatch.setattr(rooms, "today", lambda place: h["start"] + DAY)
    stays.check_in(rows()[0].pk, room_id=h["rooms"][0].pk)
    later(monkeypatch, h, 1)
    assert allotments.release_due() == 1
    (line,) = allotments.situation(HOLDER)["lines"]
    assert (line["arrived"], line["named"], line["held"]) == (1, 1, 1)
    assert allotments.release(HOLDER, reason="x", everything=True) == 0


@db
def test_le_prix_negocie_suit_les_dates_mais_pas_un_autre_type(h):
    ask(h, 1)
    row = rows()[0]
    changed = reservations.modify(
        row.pk, expected_version=row.version, departure=row.departure + DAY
    )
    assert changed["new_total"] == D("243.60")  # Trois nuits à 70.
    other = rooms.create_type(establishment_id=h["eid"], code="STE", name="Suite", max_adults=2)
    rooms.create_room(establishment_id=h["eid"], number="201", room_type_id=other.pk)
    tariffs.set_rate(
        establishment_id=h["eid"],
        plan_id=h["plan"].pk,
        room_type_id=other.pk,
        price=200,
        valid_from=h["start"],
    )
    row.refresh_from_db()
    changed = reservations.modify(row.pk, expected_version=row.version, room_type_id=other.pk)
    assert changed["new_total"] == D("696.00")
    row.refresh_from_db()
    assert row.agreed_price is None


@db
def test_une_chambre_ajoutee_ou_detachee_par_la_reception(h):
    ask(h, 2)
    group = ReservationGroup.objects.get()
    day = h["start"] + 20 * DAY
    line = {"room_type_id": h["type"].pk, "plan_id": h["plan"].pk, "rooms": 1, "adults": 1}
    groups.add_rooms(
        group.pk, arrival=day, departure=day + DAY, lines=[line], idempotency_key="ajout"
    )
    assert rows().filter(awaiting_name=True).count() == 3
    alone = rows()[0]
    groups.detach(group.pk, [alone.pk])
    alone.refresh_from_db()
    assert not alone.awaiting_name and alone.agreed_price == D(70)


@db
def test_un_groupe_ordinaire_ne_se_libere_pas(h, monkeypatch):
    source = BookingSource.objects.get(code="COMPTOIR")
    day = h["start"] + 5 * DAY
    groups.create(
        establishment_id=h["eid"],
        name="Équipe",
        leader_id=h["tenant"].customer.pk,
        source_id=source.pk,
        arrival=day,
        departure=day + DAY,
        lines=[{"room_type_id": h["type"].pk, "plan_id": h["plan"].pk, "rooms": 2, "adults": 1}],
        idempotency_key="g",
    )
    later(monkeypatch, h, 4)
    assert allotments.release_due() == 0


@pytest.mark.django_db(transaction=True)
def test_deux_demandes_simultanees_ne_survendent_pas(tenants):
    tenant = tenants[0]
    scope = {"organisation_id": tenant.organisation.id, "user_id": tenant.user.id}
    with tenant_context(**scope):
        h = prepare(tenant, room_count=4)
    given, barrier = [], threading.Barrier(2)

    def run(holder):
        try:
            with tenant_context(**scope):
                barrier.wait(timeout=20)
                given.append(ask(h, 3, holder=holder)[0]["granted"])
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run, args=(f"events:{n}",)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sorted(given) == [1, 3]

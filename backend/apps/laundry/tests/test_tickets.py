"""Linge des clients (EF-LAU-03, 7, RG-BLA-01 à 06) : dépôt, facturation, remise, réclamation."""

import datetime
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone
from PIL import Image

from apps.core.errors_identity import PermissionRefused
from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import domain_events, modules
from apps.core.services.legal_entities import VersionConflict
from apps.laundry.models import Balance, Ticket, TicketLine
from apps.laundry.services import articles, claims, slips, tickets
from apps.pms.models import Charge, Folio, LostItem, Stay
from apps.pms.services import dining, folios, stays
from apps.pms.tests.test_reservations import book, prepare
from apps.socle.models import Invoice
from apps.socle.services import customers, payments

from .conftest import acting
from .test_api import api  # noqa: F401
from .test_linen import refused

pytestmark = pytest.mark.django_db
D = Decimal
HOUR, DAY = datetime.timedelta(hours=1), datetime.timedelta(days=1)


@pytest.fixture
def shop(site):
    """Un tarif : chemise à 3 ou 2, robe à 11,60 ; TVA 16 % comprise."""
    site.shirt = articles.create(
        site.pk,
        name="Chemise",
        sales_family="services",
        prices=[
            {"service": "lavage", "price": D(3), "delay_hours": 8},
            {"service": "repassage", "price": D(2), "delay_hours": 4},
        ],
    )
    site.dress = articles.create(
        site.pk,
        name="Robe",
        sales_family="services",
        prices=[{"service": "nettoyage_sec", "price": D("11.60"), "delay_hours": 24}],
    )
    site.guest = site.tenant.customer
    return site


@pytest.fixture
def hotel(shop):
    """Le même établissement avec un client installé chambre 101 pour trois nuits."""
    modules.subscribe("pms", starts_on=datetime.date(2020, 1, 1))
    modules.activate(shop.pk, "pms")
    customers.update_sensitive(
        shop.guest.pk, documents=[{"doc_type": "passeport", "number": "OP-0077"}]
    )
    shop.hotel = prepare(shop.tenant)
    shop.reservation = stays.check_in(
        book(shop.hotel, offset=0, nights=3).pk, room_id=shop.hotel["rooms"][0].pk
    )
    shop.stay = Stay.objects.get(reservation=shop.reservation)
    return shop


def line(article, quantity=1, service=None, **more):
    service = service or article.prices.first().service
    return {"article_id": article.pk, "service": service, "quantity": quantity, **more}


def drop(shop, *lines, **values):
    """Un dépôt : 2 chemises lavées et 1 robe, sauf autre demande."""
    lines = lines or (line(shop.shirt, 2, "lavage"), line(shop.dress))
    if "stay_id" not in values:
        values.setdefault("customer_id", shop.guest.pk)
    values.setdefault("promised_at", timezone.now() + DAY)
    values.setdefault("gesture_id", uuid4())
    return tickets.create(shop.pk, lines=list(lines), **values)


def now(ticket) -> Ticket:
    return Ticket.objects.get(pk=ticket.pk)


def confirm(ticket, settlement="direct", **values):
    return tickets.confirm(
        ticket.pk, expected_version=now(ticket).version, settlement=settlement, **values
    )


def started(ticket, settlement="direct"):
    confirm(ticket, settlement)
    return tickets.start(ticket.pk, expected_version=now(ticket).version)


def done(ticket, counted=3):
    return tickets.ready(
        ticket.pk, expected_version=now(ticket).version, counted=counted, storage="Rayon B"
    )


def give(ticket, **values):
    return tickets.hand_over(
        ticket.pk, expected_version=now(ticket).version, handed_to="Mme Amani", **values
    )


def complain(ticket, rank=0, quantity=1, kind="perte"):
    row = ticket.lines.filter(withdrawn=False).order_by("position")[rank]
    return claims.declare(
        ticket.pk,
        expected_version=now(ticket).version,
        line_id=row.pk,
        kind=kind,
        quantity=quantity,
        declaration="Introuvable au contrôle",
    )


def invoices_of(ticket) -> int:
    return Invoice.objects.filter(origin_id=str(ticket.pk)).count()


def charged(shop):
    return sum((folios.charged(folio) for folio in shop.stay.folios.all()), D(0))


# Dépôt.


def test_prices_and_taxes_are_copied(shop):
    ticket = drop(shop)
    assert (ticket.total, ticket.total_ht, ticket.status) == (D("17.60"), D("15.17"), "depose")
    assert ticket.number.startswith("BL-")
    articles.update(
        shop.shirt.pk,
        expected_version=1,
        name="Chemise",
        sales_family="services",
        prices=[{"service": "lavage", "price": D(9), "delay_hours": 8}],
    )
    assert ticket.lines.get(name="Chemise").unit_price == 3
    confirm(ticket)
    assert tickets.bill(ticket.pk).invoice.total == D("17.60")


def test_the_same_deposit_sent_twice_counts_once(shop):
    key = uuid4()
    assert drop(shop, gesture_id=key).pk == drop(shop, gesture_id=key).pk
    assert Ticket.objects.count() == 1


def test_express_costs_more_and_its_hour_is_typed(shop):
    seen = tickets.preview(
        shop.pk, customer_id=shop.guest.pk, express=True, lines=[line(shop.shirt, 2, "lavage")]
    )
    assert (seen["total"], seen["lines"][0]["unit_price"]) == (D(9), D("4.50"))
    assert seen["promised_at"] is None  # Aucun délai express réglé.
    refused("RETOUR_OBLIGATOIRE", drop, shop, express=True, promised_at=None)
    shop.set("laundry.express_hours", 3)
    ticket = drop(shop, express=True, promised_at=None)
    assert abs(ticket.promised_at - timezone.now() - 3 * HOUR) < HOUR / 10
    shop.set("laundry.express_percent", 100)
    assert now(ticket).express_percent == 50


@pytest.mark.parametrize(
    ("deposit", "promised"), [((8, 30), (0, 16, 30)), ((9, 1), (1, 17, 0)), ((22, 0), (1, 17, 0))]
)
def test_after_the_cutoff_the_delay_starts_the_next_morning(shop, monkeypatch, deposit, promised):
    from apps.laundry.services import common

    zone = common.zone(shop.tenant.establishment)
    at = datetime.datetime(2026, 3, 10, *deposit, tzinfo=zone)
    monkeypatch.setattr(timezone, "now", lambda: at.astimezone(datetime.UTC))
    days, hours, minutes = promised
    found = tickets.promise(shop.tenant.establishment, [{"delay_hours": 8}], express=False)
    assert found == datetime.datetime(2026, 3, 10 + days, hours, minutes, tzinfo=zone)
    shop.set("laundry.cutoff_time", "")
    found = tickets.promise(shop.tenant.establishment, [{"delay_hours": 8}], express=False)
    assert found == at + 8 * HOUR


def test_a_deposit_can_be_corrected_until_confirmed(shop):
    ticket = drop(shop)
    values = {"customer_id": shop.guest.pk, "promised_at": timezone.now() + DAY}
    lines = [line(shop.shirt, 1, "repassage")]
    changed = tickets.update(ticket.pk, expected_version=1, lines=lines, **values)
    assert (changed.total, changed.lines.count()) == (2, 1)
    with pytest.raises(VersionConflict):
        tickets.update(ticket.pk, expected_version=1, lines=lines, **values)
    confirm(ticket)
    refused("TICKET_CONFIRME", tickets.update, ticket.pk, expected_version=3, lines=lines, **values)


def test_bad_deposits(shop):
    refused("LIGNES_OBLIGATOIRES", tickets.preview, shop.pk, customer_id=shop.guest.pk, lines=[])
    refused("ELEMENT_INCONNU", drop, shop, line(shop.dress, service="lavage"))
    refused("CLIENT_OBLIGATOIRE", drop, shop, customer_id=None)
    refused("RETOUR_OBLIGATOIRE", drop, shop, promised_at=timezone.now() - HOUR)
    articles.set_archived(shop.dress.pk, expected_version=1, archived=True)
    refused("ELEMENT_INCONNU", drop, shop)


def test_a_different_count_needs_an_answer(shop):
    ticket = drop(shop, announced=4)
    text = refused("COMPTE_DIFFERENT", confirm, ticket)
    assert "4 pièce(s)" in text and "3" in text
    assert confirm(ticket, difference_answer="Appelé : trois").status == "confirme"


# Sur la chambre (7.4).


def test_a_room_ticket_is_charged_once_at_confirmation(hotel):
    ticket = drop(hotel, stay_id=hotel.stay.pk)
    assert (ticket.room, charged(hotel)) == ("101", 0)
    confirm(ticket, "chambre")
    assert charged(hotel) == D("17.60")
    rows = list(Charge.objects.filter(origin="blanchisserie").order_by("created_at"))
    assert rows[0].label == f"Chemise, lavage (linge, ticket {ticket.number})"
    refused("TICKET_AVANCE", confirm, ticket, "chambre")
    refused("TICKET_SUR_CHAMBRE", tickets.bill, ticket.pk)
    assert charged(hotel) == D("17.60") and not invoices_of(ticket)
    refused("CHARGE_DE_LA_BLANCHISSERIE", folios.correct, rows[0].pk, reason="x")


def test_a_refused_stay_can_still_pay_directly(hotel):
    ticket = drop(hotel, stay_id=hotel.stay.pk)
    dining.set_charging(hotel.reservation.pk, "bloquee")
    refused("SEJOUR_NON_IMPUTABLE", confirm, ticket, "chambre")
    assert now(ticket).status == "depose" and charged(hotel) == 0
    assert confirm(ticket, "direct").settlement == "direct"
    outside = drop(hotel)
    refused("SEJOUR_NON_IMPUTABLE", confirm, outside, "chambre")


def test_a_return_after_the_departure_needs_the_guest(hotel):
    late = timezone.now() + 5 * DAY
    ticket = drop(hotel, stay_id=hotel.stay.pk, promised_at=late)
    refused("RETOUR_APRES_DEPART", confirm, ticket, "chambre")
    assert confirm(ticket, "chambre", late_accepted=True).late_accepted is True
    changed = tickets.set_promise(
        ticket.pk, expected_version=now(ticket).version, promised_at=timezone.now() + HOUR
    )
    assert changed.late_accepted is False


def test_a_correction_reverses_then_charges_again(hotel):
    ticket = drop(hotel, stay_id=hotel.stay.pk)
    confirm(ticket, "chambre")
    lines = [line(hotel.shirt, 2, "lavage", unit_price=D("2.50"))]
    values = {"expected_version": now(ticket).version, "lines": lines}
    refused("MOTIF_OBLIGATOIRE", tickets.correct, ticket.pk, reason=" ", **values)
    fixed = tickets.correct(ticket.pk, reason="La robe n'est pas au client", **values)
    assert (fixed.total, charged(hotel)) == (5, 5)
    assert fixed.lines.filter(withdrawn=True).count() == 2 and tickets.pieces(fixed) == 2
    trace = AuditLog.objects.get(action="laundry_ticket.correct")
    assert trace.after["reason"] == "La robe n'est pas au client"


def test_cancelling_a_confirmed_ticket_takes_a_manager(hotel):
    ticket = drop(hotel, stay_id=hotel.stay.pk)
    confirm(ticket, "chambre")
    with pytest.raises(PermissionRefused):
        tickets.cancel(ticket.pk, reason="Erreur")
    assert tickets.cancel(ticket.pk, reason="Erreur", may_adjust=True).status == "annule"
    assert charged(hotel) == 0
    other = drop(hotel)
    assert tickets.cancel(other.pk, reason="Changé d'avis").status == "annule"
    working = started(drop(hotel))
    refused("TICKET_AVANCE", tickets.cancel, working.pk, reason="Erreur", may_adjust=True)


def test_the_departure_warns_about_linen_left_behind(hotel):
    ticket = drop(hotel, stay_id=hotel.stay.pk)
    confirm(ticket, "chambre")
    payload = {"reservation_id": str(hotel.reservation.pk)}
    domain_events.publish("stay.closed", payload, producer="pms")
    Notification.objects.all().delete()
    domain_events.deliver()
    told = Notification.objects.filter(kind="laundry.ticket_left")
    assert told.exists() and told.first().params == {"number": ticket.number, "room": "101"}
    left = tickets.set_leaving(ticket.pk, leaving="expedier", note="Rue du Lac 4")
    assert (left.leaving, left.leaving_note) == ("expedier", "Rue du Lac 4")


# Traitement, paiement direct et remise.


def test_direct_ticket_is_billed_paid_then_handed_over(shop):
    ticket = started(drop(shop))
    refused("TICKET_INCOMPLET", done, ticket, counted=2)
    done(ticket)
    refused("TICKET_NON_FACTURE", give, ticket)
    billed = tickets.bill(ticket.pk)
    assert tickets.bill(ticket.pk).invoice_id == billed.invoice_id
    assert invoices_of(ticket) == 1 and tickets.due(billed) == D("17.60")
    refused("TICKET_NON_REGLE", give, ticket)
    refused("TICKET_NON_REGLE", give, ticket, may_adjust=True)  # Sans motif.
    with transaction.atomic():
        point = transaction.savepoint()
        note = "Paiera demain, accord de la direction"
        assert give(ticket, may_adjust=True, note=note).status == "remis"
        transaction.savepoint_rollback(point)
    method = payments.add_method(
        establishment_id=shop.pk, code="MM", name="Mobile", kind="mobile_money", currency="USD"
    )
    payments.record(
        establishment_id=shop.pk,
        customer_id=shop.guest.pk,
        method_id=method.pk,
        amount=D("17.60"),
        idempotency_key="k1",
        reference="TX1",
        allocations=[{"invoice_id": billed.invoice_id, "amount": None}],
    )
    over = give(ticket)
    assert (over.status, over.handed_to, over.storage) == ("remis", "Mme Amani", "Rayon B")
    kinds = DomainEvent.objects.filter(producer="laundry").values_list("kind", flat=True)
    assert set(kinds) == {"laundry.ticket_ready", "laundry.ticket_handed_over"}
    refused("TICKET_AVANCE", give, ticket)


def test_free_linen_needs_no_invoice(shop):
    gift = articles.create(
        shop.pk,
        name="Mouchoir",
        sales_family="services",
        prices=[{"service": "lavage", "price": D(0), "delay_hours": 4}],
    )
    ticket = started(drop(shop, line(gift)))
    refused("RIEN_A_PAYER", tickets.bill, ticket.pk)
    done(ticket, counted=1)
    assert give(ticket).status == "remis"


def test_guest_linen_never_counts_as_hotel_linen(shop):
    give_nothing = started(drop(shop))
    done(give_nothing)
    assert not Balance.objects.filter(quantity__gt=0).exists()  # RG-BLA-05.


# Réclamations (7.5).


def test_a_reduction_on_the_room(hotel):
    ticket = started(drop(hotel, stay_id=hotel.stay.pk), "chambre")
    with acting(hotel.keeper):
        claim = complain(ticket)
    assert now(ticket).status == "en_litige"
    refused("RECLAMATION_OUVERTE", give, ticket)
    told = Notification.objects.filter(kind="laundry.ticket_claim")
    assert told.filter(membership=hotel.head).exists()
    values = {"outcome": "reduction", "decision": "Une chemise perdue"}
    with acting(hotel.keeper):
        refused("PROPRE_DECLARATION", claims.decide, claim.pk, amount=D(3), **values)
    with acting(hotel.head):
        refused("REDUCTION_TROP_FORTE", claims.decide, claim.pk, amount=D("6.01"), **values)
        refused("MONTANT_OBLIGATOIRE", claims.decide, claim.pk, **values)
        hotel.set("laundry.claim_cap", 2)
        refused("PLAFOND_DEDOMMAGEMENT", claims.decide, claim.pk, amount=D(3), **values)
        hotel.set("laundry.claim_cap", 0)
        claims.decide(claim.pk, amount=D(3), **values)
    assert charged(hotel) == D("14.60")
    less = Charge.objects.get(origin="blanchisserie", total__lt=0)
    assert (less.total, less.total_ht, less.kind) == (D(-3), D("-2.58"), "ajustement")
    assert give(ticket).status == "remis"
    with acting(hotel.head):
        refused("TICKET_AVANCE", claims.decide, claim.pk, amount=D(3), **values)


def test_a_reduction_follows_a_transferred_charge_until_the_folio_is_billed(hotel):
    ticket = started(drop(hotel, stay_id=hotel.stay.pk), "chambre")
    row = Charge.objects.get(origin="blanchisserie", label__startswith="Chemise")
    other = folios.open_folio(hotel.stay, payer_id=hotel.guest.pk)
    folios.transfer(row.pk, folio_id=other.pk, reason="Autre payeur")
    claim = complain(ticket, quantity=2)
    values = {"outcome": "reduction", "decision": "Tachée", "amount": D(1)}
    with acting(hotel.head):
        Folio.objects.filter(pk=other.pk).update(status=Folio.Status.INVOICED)
        refused("FOLIO_FACTURE", claims.decide, claim.pk, **values)
        Folio.objects.filter(pk=other.pk).update(status=Folio.Status.OPEN)
        claims.decide(claim.pk, **values)
    assert folios.charged(other) == 5


def test_a_reduction_on_an_invoice_is_a_credit_note(shop):
    ticket = started(drop(shop))
    claim = complain(ticket, rank=1, kind="dommage")
    values = {"outcome": "reduction", "decision": "Robe tachée"}
    with acting(shop.head):
        refused("TICKET_NON_FACTURE", claims.decide, claim.pk, amount=D("5.80"), **values)
        tickets.bill(ticket.pk)
        decided = claims.decide(claim.pk, amount=D("5.80"), **values)
    assert (decided.credit_note.total, decided.amount) == (D("5.80"), D("5.80"))
    assert tickets.due(now(ticket)) == D("11.80")
    refused("QUANTITE_INVALIDE", complain, ticket, rank=1)
    shirt = complain(ticket, quantity=2)
    with acting(shop.head):
        claims.decide(shirt.pk, amount=D(6), **values)
    assert tickets.due(now(ticket)) == D("5.80")


def test_a_claim_can_end_without_money(shop):
    ticket = started(drop(shop))
    claim = complain(ticket)
    refused("MOTIF_OBLIGATOIRE", claims.decide, claim.pk, outcome="resolu", decision="")
    claims.decide(claim.pk, outcome="resolu", decision="Retrouvée dans un drap")
    tickets.bill(ticket.pk)
    assert give(ticket, may_adjust=True, note="Client connu").status == "remis"


# Linge oublié (RG-BLA-06).


def test_unclaimed_linen_is_reported_once_then_goes_to_lost_items(hotel):
    ticket = started(drop(hotel, stay_id=hotel.stay.pk), "chambre")
    done(ticket)
    assert tickets.warn_unclaimed() == 0
    refused("DELAI_NON_ECOULE", tickets.give_up, ticket.pk, reason="Jamais venu")
    Ticket.objects.filter(pk=ticket.pk).update(ready_at=timezone.now() - 31 * DAY)
    assert (tickets.warn_unclaimed(), tickets.warn_unclaimed()) == (1, 0)
    assert tickets.give_up(ticket.pk, reason="Jamais venu").status == "non_reclame"
    item = LostItem.objects.get()
    assert ticket.number in item.description and item.storage == "Rayon B"


def test_an_open_ticket_keeps_the_module(shop):
    ticket = drop(shop)
    modules.read_only(shop.pk, "laundry")
    text = refused("OPERATIONS_EN_COURS", modules.deactivate, shop.pk, "laundry")
    assert ticket.number in text


# La base.


def test_the_database_keeps_a_confirmed_ticket(shop):
    ticket = confirm(drop(shop))
    row = ticket.lines.first()
    for act in (
        lambda: TicketLine.objects.filter(pk=row.pk).update(total=1),
        lambda: TicketLine.objects.filter(pk=row.pk).delete(),
        lambda: Ticket.objects.filter(pk=ticket.pk).update(settlement="chambre"),
        lambda: Ticket.objects.filter(pk=ticket.pk).delete(),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            act()


# Imprimés, photos, droits.


def test_slip_and_labels(shop):
    ticket = drop(shop, line(shop.shirt, 2, "lavage", colour="Bleue", condition="Col usé"))
    shop.set("laundry.claim_cap", 50)
    assert slips.render_ticket(ticket)["pdf"].startswith(b"%PDF")
    labels = slips.render_labels(ticket)
    assert labels["pdf"].startswith(b"%PDF") and labels["name"].endswith("-etiquettes.pdf")


def picture():
    content = BytesIO()
    Image.new("RGB", (40, 30), "red").save(content, "PNG")
    content.seek(0)
    content.name = "chemise.png"
    return content


def test_the_whole_way_through_the_api(api, shop, client):  # noqa: F811
    keeper = shop.keeper
    body = {
        "customer_id": str(shop.guest.pk),
        "lines": [{"article_id": str(shop.shirt.pk), "service": "lavage", "quantity": 2}],
    }
    seen = api(keeper, "post", "tickets/preview", body).json()
    assert (seen["total"], seen["after_departure"]) == ("6.00", False)
    response = api(keeper, "post", "tickets", {**body, "gesture_id": str(uuid4())})
    assert response.status_code == 201, response.content
    ticket = response.json()
    path = f"tickets/{ticket['id']}"
    assert ticket["guest"] and ticket["lines"][0]["unit_price"] == "3.00"
    for step, more in (
        ("confirm", {"settlement": "direct"}),
        ("start", {}),
        ("ready", {"counted": 2, "storage": "A"}),
    ):
        ticket = api(keeper, "post", f"{path}/{step}", {"version": ticket["version"], **more})
        assert ticket.status_code == 200, ticket.content
        ticket = ticket.json()
    ticket = api(keeper, "post", f"{path}/bill", {}).json()
    assert ticket["due"] == "6.00" and ticket["invoice"]
    for name in ("slip", "labels"):
        assert api(keeper, "get", f"{path}/{name}")["Content-Type"] == "application/pdf"
    claim = {"line_id": ticket["lines"][0]["id"], "kind": "perte", "quantity": 1}
    claim |= {"version": ticket["version"], "declaration": "Perdue"}
    ticket = api(keeper, "post", f"{path}/claim", claim).json()
    decide = f"tickets/claims/{ticket['claims'][0]['id']}/decide"
    choice = {"outcome": "reduction", "amount": "3", "decision": "Perdue"}
    assert api(keeper, "post", decide, choice).status_code == 403
    ticket = api(shop.head, "post", decide, choice).json()
    assert (ticket["due"], ticket["claims"][0]["amount"]) == ("3.00", "3.00")
    rows = api(keeper, "get", "tickets?ongoing=true").json()["results"]
    assert [row["status"] for row in rows] == ["en_litige"]
    assert api(keeper, "get", "tickets?q=inconnu").json()["count"] == 0
    assert api(keeper, "post", "articles", {}).status_code == 403
    options = api(keeper, "get", "tickets/options").json()
    assert (options["cutoff"], options["express_percent"], options["stays"]) == ("09:00", 50, True)


def test_a_photo_is_stored_and_read_with_the_ticket(api, shop, client):  # noqa: F811
    ticket = drop(shop)
    api(shop.keeper, "get", f"tickets/{ticket.pk}")
    headers = {
        "X-Organisation-Id": str(shop.tenant.organisation.pk),
        "X-Establishment-Id": str(shop.pk),
    }
    response = client.post(
        f"/api/v1/laundry/tickets/{ticket.pk}/photos", {"file": picture()}, headers=headers
    )
    assert response.status_code == 200, response.content
    (photo,) = response.json()["photos"]
    assert photo["moment"] == "depot"
    read = api(shop.keeper, "get", f"tickets/photos/{photo['id']}")
    assert read["Content-Type"] == "image/jpeg"


def test_the_reception_finds_a_guest_and_the_name_stays_with_who_hands_over(api, hotel):  # noqa: F811
    desk = hotel.person("rosa", "receptionniste")
    (stay,) = api(desk, "get", "tickets/stays?q=101").json()
    assert (stay["stay_id"], stay["refusal"]) == (str(hotel.stay.pk), "")
    ticket = drop(hotel, stay_id=hotel.stay.pk)
    row = api(desk, "get", f"tickets?reservation={hotel.reservation.pk}").json()["results"][0]
    assert (row["id"], row["guest"]) == (str(ticket.pk), ticket.guest)
    found = api(desk, "get", f"tickets/customers?q={hotel.guest.number}").json()
    assert found[0]["id"] == str(hotel.guest.pk)

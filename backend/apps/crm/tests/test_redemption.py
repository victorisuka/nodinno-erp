"""Utiliser ses points, rendre ceux d'un avoir et chiffrer ce qui reste (8.4, 8.5 ; CRM-L9)."""

import datetime
import json
import re
import threading
import uuid
from decimal import Decimal

import pytest
from django.core import mail
from django.db import DatabaseError, connections, transaction
from django.urls import reverse
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import AuditLog, DomainEvent
from apps.core.services import modules
from apps.crm import tasks
from apps.crm.models import LoyaltyAccount, LoyaltyHold, LoyaltyValue
from apps.crm.services import criteria, liability, loyalty, redemption, tastes
from apps.crm.services import loyalty_program as programs
from apps.pms.models import Charge, Folio, Rate, RoomType
from apps.pms.services import folios, rooms
from apps.pms.services import loyalty as hotel
from apps.pos import pdf as pos_pdf
from apps.pos.models import Bill
from apps.pos.services import bills, discounts, orders, terminals
from apps.pos.tests.test_bills import ask, boss, pay, served, till  # noqa: F401 (fixtures)
from apps.pos.tests.test_menu import here
from apps.pos.tests.test_orders import add, alpha  # noqa: F401 (fixture)
from apps.pos.tests.test_preparation import define
from apps.pos.tests.test_preparation import person as staff
from apps.pos.tests.test_rooms import charge
from apps.socle import pdf as socle_pdf
from apps.socle.models import Invoice
from apps.socle.services import customers, invoices, payments, taxes

from .conftest import DAY, House, acting, refused
from .test_history import arrive, h, later, leave, person, told  # noqa: F401 (fixtures)
from .test_loyalty import back, ledger, publish

pytestmark = pytest.mark.django_db
API = "/api/v1/crm/loyalty/holds"
D = Decimal


@pytest.fixture
def place(h):  # noqa: F811
    """Un hôtel, son restaurant, et un membre qui a 500 points."""
    tenant = h["till"]
    house = House(tenant)
    house.h, house.till, house.today = h, tenant, tastes.today(tenant.establishment.pk)
    house.rules = publish(house, valid_from=house.today)
    programs.join(house.rights, house.pk, day=house.today)
    house.desk = house.person("rosa", "receptionniste")
    house.account = enrolled(house, tenant.customer)
    give(house.account, 500)
    return house


def enrolled(house, customer):
    with acting(house.desk):
        return loyalty.enrol(
            customer.pk, establishment_id=house.pk, method="papier", terms_number=1
        )


def give(account, points):
    loyalty.write(account, "ajustement", points, source_ref=str(uuid.uuid4()))


def note(house, count=4, **options):
    """Une part de `count` plats à 12,50, taxe comprise, vendue au comptoir."""
    options = {"table_id": None, "covers": None, **options}
    order = served(house.till, (house.till.dish, count), **options)
    (bill,) = ask(order, house.till)
    return bill


def hold(house, target, points, context="addition", account=None):
    return redemption.hold(
        (account or house.account).pk,
        establishment_id=house.pk,
        context=context,
        ref=target.pk,
        points=points,
    )


def use(house, target, points, **options):
    row = hold(house, target, points, **options)
    redemption.verify(row.pk, proof="piece_identite")
    return redemption.confirm(row.pk, proof="piece_identite", actor=boss(house.till))


def open_bill(bill):
    return bills.bills().get(order=bill.order_id, status="ouverte")


# Au restaurant.


def test_l_exemple_des_specifications(place):
    """8.4 : 480 points, 400 utilisés pour 20,00 ; il en reste 80, soit 4,00."""
    give(place.account, -20)
    bill = note(place)
    offer = redemption.offer(place.pk, "addition", bill.pk, search=place.account.number)
    (member,) = offer["members"]
    assert (offer["payable"], member["available"], member["most"]) == (50, 480, 480)
    row = hold(place, bill, 400)
    assert (row.amount, redemption.available(place.account)) == (20, 80)
    # Le solde ne bouge pas avant la facture.
    assert loyalty.balance(place.account) == 480
    redemption.verify(row.pk, proof="piece_identite")
    redemption.confirm(row.pk, proof="piece_identite", actor=boss(place.till))
    fresh = open_bill(bill)
    assert (fresh.total, fresh.loyalty_discount, fresh.loyalty_points) == (30, 20, 400)
    assert (fresh.discount, fresh.customer_id) == (0, place.account.customer_id)
    done = pay(fresh, place.till)
    piece = done.invoice
    assert (piece.total, piece.loyalty_points, piece.customer_id) == (
        30,
        400,
        place.account.customer_id,
    )
    assert sum(line.loyalty_amount for line in piece.lines.all()) == 20
    assert ledger(place.account)[-1] == ("utilisation", -400)
    assert loyalty.balance(place.account) == 80
    row.refresh_from_db()
    assert (row.status, row.piece_ref) == ("consommee", str(piece.pk))
    now = liability.shown(place.today)["now"]
    assert (now["points"], now["value"]) == (80, 4)
    # Les points se gagnent ensuite sur ce qui a été payé, remise déduite.
    told()
    assert loyalty.balance(place.account) == 80 + int(piece.total_ht)


def test_la_note_et_la_facture_le_montrent(place, monkeypatch):
    seen = []
    monkeypatch.setattr(pos_pdf, "_strip", lambda story, title: seen.append(story) or b"")
    monkeypatch.setattr(pos_pdf, "_table", lambda rows, **more: rows)
    bill = note(place)
    use(place, bill, 100)
    fresh = open_bill(bill)
    pos_pdf.render_note(fresh, 1, 1)
    assert "Fidélité (100 points)" in str(seen) and "-5" in str(seen)
    piece = pay(fresh, place.till).invoice
    said = []
    monkeypatch.setattr(
        socle_pdf, "Paragraph", lambda text, style: said.append(text) or RealParagraph(text, style)
    )
    socle_pdf.render_invoice(piece, {})
    assert any("remise de fidélité" in text and "100 points" in text for text in said)


RealParagraph = socle_pdf.Paragraph


def test_la_remise_laisse_toujours_quelque_chose_a_payer(place):
    give(place.account, 5000)
    bill = note(place)
    (member,) = redemption.offer(place.pk, "addition", bill.pk, search=place.account.number)[
        "members"
    ]
    assert (member["most"], member["worth"]) == (999, D("49.95"))
    with refused("REMISE_INVALIDE"):
        hold(place, bill, 1000)


def test_un_solde_insuffisant_refuse(place):
    with refused("POINTS_INSUFFISANTS"):
        hold(place, note(place), 501)
    with refused("POINTS_INVALIDES"):
        hold(place, note(place), 0)


def test_deux_notes_ne_partagent_pas_les_memes_points(place):
    first, second = note(place), note(place)
    hold(place, first, 300)
    with refused("POINTS_INSUFFISANTS"):
        hold(place, second, 300)
    # La même demande recommencée remplace la première.
    hold(place, first, 450)
    assert redemption.available(place.account) == 50


@pytest.mark.django_db(transaction=True)
def test_deux_caisses_au_meme_moment(tenants):
    """13.5 : un seul des deux appareils réserve les points."""
    from apps.pos.tests import test_bills, test_menu, test_orders
    from apps.socle.services import cash

    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        test_menu.activate(tenant)
        drawer = test_menu.register(tenant)
        tenant.place = test_menu.outlet(tenant, register_ids=[drawer.pk])
        tenant.session = cash.open(drawer.pk, user_id=tenant.user.pk)
        dish = test_menu.item(tenant)
        modules.subscribe("crm", starts_on=datetime.date(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "crm")
        house = House(tenant)
        house.till, house.today = tenant, tastes.today(house.pk)
        publish(house, valid_from=house.today)
        programs.join(house.rights, house.pk, day=house.today)
        house.desk = house.person("rosa", "receptionniste")
        house.account = enrolled(house, person("Kabongo"))
        give(house.account, 100)
        notes = []
        for key in ("a", "b"):
            order = orders.open_order(
                outlet_id=tenant.place.pk, actor=boss(tenant), key=key, **test_menu.here(tenant)
            )
            test_orders.add(order, boss(tenant), dish)
            test_bills.send(order, boss(tenant))
            notes += ask(order, tenant)
    barrier, results = threading.Barrier(2), []

    def attempt(bill):
        try:
            with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
                barrier.wait()
                hold(house, bill, 80)
                results.append("ok")
        except Exception as error:  # noqa: BLE001
            codes = getattr(error, "get_codes", None)
            results.append(codes() if codes else repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(bill,)) for bill in notes]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["POINTS_INSUFFISANTS", "ok"]


def test_retirer_la_remise_libere_les_points(place):
    bill = note(place)
    row = use(place, bill, 200)
    assert redemption.release(row.pk).status == "liberee"
    fresh = open_bill(bill)
    assert (fresh.total, fresh.loyalty_ref, fresh.customer_id) == (50, "", None)
    assert redemption.available(place.account) == 500
    assert ledger(place.account)[-1][0] == "ajustement"


def test_une_commande_modifiee_libere_les_points(place):
    """L'opération a changé : on applique de nouveau la remise."""
    bill = note(place)
    row = use(place, bill, 200)
    add(bill.order, boss(place.till), place.till.drink)
    row.refresh_from_db()
    assert row.status == "liberee"
    assert redemption.available(place.account) == 500


def test_une_reservation_echue_ne_paie_pas(place):
    bill = note(place)
    row = use(place, bill, 200)
    LoyaltyHold.objects.filter(pk=row.pk).update(expires_at=timezone.now() - DAY)
    with refused("RESERVATION_POINTS_EXPIREE"):
        pay(open_bill(bill), place.till)
    assert not Invoice.objects.filter(origin_id=str(open_bill(bill).pk)).exists()
    assert redemption.expire() == 1
    row.refresh_from_db()
    assert (row.status, open_bill(bill).total) == ("expiree", 50)
    pay(open_bill(bill), place.till)


def test_avec_la_remise_d_un_responsable(place):
    bill = note(place)
    version = bills.bills().get(pk=bill.pk).order.version
    discounts.discount_bill(
        bill.pk,
        actor=boss(place.till, discount_cap=None),
        expected_version=version,
        reason="Attente",
        percent=D(10),
    )
    row = use(place, open_bill(bill), 100)
    fresh = open_bill(bill)
    assert (fresh.total, fresh.discount, fresh.loyalty_discount) == (40, 5, 5)
    with refused("REMISE_FIDELITE_PRESENTE"):
        discounts.discount_bill(
            fresh.pk, actor=boss(place.till), expected_version=None, reason="x", percent=D(5)
        )
    redemption.release(row.pk)
    fresh = open_bill(bill)
    assert (fresh.total, fresh.discount) == (45, 5)
    line = fresh.lines.get()
    assert line.total == line.total_ht + sum(D(tax["amount"]) for tax in line.taxes)


def test_les_points_servent_sur_la_facture_du_membre(place):
    bill = note(place)
    use(place, bill, 100)
    fresh = open_bill(bill)
    place.till.stay = arrive(place.h).stay
    with refused("REMISE_FIDELITE_PRESENTE"):
        charge(fresh, place.till)
    with refused("NOTE_D_UN_AUTRE_PAYEUR"):
        pay(fresh, place.till, customer_id=person("Ilunga").pk)
    assert loyalty.balance(place.account) == 500


def test_un_avoir_rend_les_points_au_prorata(place):
    bill = note(place)
    use(place, bill, 400)
    piece = pay(open_bill(bill), place.till).invoice
    told()
    line = piece.lines.get()
    invoices.credit(piece.pk, reason="Plat froid", lines=[{"line_id": line.pk, "quantity": 1}])
    told()
    assert [p for k, p in ledger(place.account) if k == "restitution"] == [100]
    invoices.credit(piece.pk, reason="Tout")
    told()
    for event in DomainEvent.objects.filter(kind="credit_note.issued"):
        redemption.on_credit(event)
    returned = [p for k, p in ledger(place.account) if k == "restitution"]
    assert returned == [100, 300]
    # Les points gagnés sur cette facture sont repris, ceux utilisés sont rendus.
    assert loyalty.balance(place.account) == 500


def test_le_total_des_lignes_reste_exact(place):
    order = served(place.till, (place.till.dish, 1), (place.till.drink, 3))
    parts = ask(order, place.till, mode="egale", count=3)
    use(place, parts[1], 37)
    rows = bills.of(order)
    assert sum(b.total + b.loyalty_discount for b in rows) == D("21.50")
    for bill in rows:
        assert bill.total == sum(line.total for line in bill.lines.all())
        assert bill.loyalty_discount == sum(line.loyalty for line in bill.lines.all())
        for line in bill.lines.all():
            assert line.total == line.total_ht + sum(D(tax["amount"]) for tax in line.taxes)


# Prouver que c'est le membre.


def coded(place, bill, capture, points=100):
    customers.update(
        place.account.customer_id,
        expected_version=customers.resolve(place.account.customer_id).version,
        contacts=[{"channel": "email", "value": "kabongo@example.test"}],
    )
    row = hold(place, bill, points)
    mail.outbox.clear()
    with capture(execute=True):
        assert redemption.send_code(row.pk) == "email"
    (message,) = mail.outbox
    assert "5" in message.body and message.to == ["kabongo@example.test"]
    return row, re.search(r"\d{6}", message.body).group()


def test_un_code_par_e_mail_confirme(place, django_capture_on_commit_callbacks):
    row, code = coded(place, note(place), django_capture_on_commit_callbacks)
    row.refresh_from_db()
    assert code not in row.code_hash
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    for _ in range(redemption.MAX_TRIES):
        with refused("CODE_INVALIDE"):
            redemption.verify(row.pk, proof="code", code=wrong)
    with refused("CODE_EXPIRE"):
        redemption.verify(row.pk, proof="code", code=code)
    assert not AuditLog.objects.filter(after__icontains=code).exists()


def test_trois_codes_au_plus(place, django_capture_on_commit_callbacks):
    row, _ = coded(place, note(place), django_capture_on_commit_callbacks)
    redemption.send_code(row.pk)
    redemption.send_code(row.pk)
    with refused("TROP_DE_CODES"):
        redemption.send_code(row.pk)


def test_sans_adresse_une_piece_d_identite(place):
    row = hold(place, note(place), 10)
    with refused("CONTACT_INJOIGNABLE"):
        redemption.send_code(row.pk)


def test_un_salarie_n_utilise_pas_ses_propres_points(place):
    bill = note(place)
    LoyaltyAccount.objects.filter(pk=place.account.pk).update(staff=place.desk.user_id)
    with acting(place.desk), refused("COMPTE_PERSONNEL_INTERDIT"):
        hold(place, bill, 10)


# Sur la note de l'hôtel.


def test_les_points_sur_un_folio(place, monkeypatch):
    reservation = arrive(place.h)
    folios.post_nights(reservation.stay, reservation.departure)
    folio = Folio.objects.get(stay=reservation.stay)
    before = folios.charged(folio)
    use(place, folio, 400, context="folio")
    assert folios.charged(folio) == before - 20
    less = Charge.objects.get(folio=folio, origin="fidelite")
    assert less.total == -20
    assert less.total == less.total_ht + sum(D(tax["amount"]) for tax in less.taxes)
    assert "Loyalty discount (400 points)" in folios._label(less.label, "en")
    with refused("REMISE_FIDELITE_PRESENTE"):
        folios.correct(less.pk, reason="Essai")
    with refused("REMISE_FIDELITE_PRESENTE"):
        hold(place, folio, 10, context="folio")
    later(monkeypatch, place.h, 2)
    leave(place.h, reservation)
    folio.refresh_from_db()
    assert (folio.invoice.total, folio.invoice.loyalty_points) == (before - 20, 400)
    assert loyalty.balance(place.account) == 100
    invoices.credit(folio.invoice_id, reason="Erreur")
    told()
    assert loyalty.balance(place.account) == 500


def test_la_remise_d_un_folio_se_retire(place):
    reservation = arrive(place.h)
    folios.post_nights(reservation.stay, reservation.departure)
    folio = Folio.objects.get(stay=reservation.stay)
    before = folios.charged(folio)
    row = use(place, folio, 100, context="folio")
    redemption.release(row.pk)
    assert (folios.charged(folio), hotel.ref_of(folio)) == (before, "")
    assert len(folios._lines(folio)) == 2


def test_la_note_d_un_autre_payeur_est_refusee(place):
    reservation = arrive(place.h)
    company = customers.create(kind="societe", category="societe", company_name="Transco")
    folio = folios.open_folio(reservation.stay, payer_id=company.pk, routes=["nuitee"])
    folios.post_nights(reservation.stay, reservation.departure)
    assert redemption.offer(place.pk, "folio", folio.pk)["members"] == []
    with refused("NOTE_D_UN_AUTRE_PAYEUR"):
        hold(place, folio, 10, context="folio")


def test_le_surclassement_se_montre_si_une_chambre_est_libre(place):
    tenant, first = place.till, place.h["type"]
    reservation = arrive(place.h)
    suite = rooms.create_type(
        establishment_id=place.pk, code="SUI", name="Suite", max_adults=2,
        max_children=0, max_occupancy=2,
    )  # fmt: skip
    assert first.pk != suite.pk
    Rate.objects.filter(room_type=first).update(price=80)
    from apps.pms.services import tariffs

    tariffs.set_rate(
        establishment_id=place.pk, plan_id=place.h["plan"].pk, room_type_id=suite.pk, price=150,
        valid_from=place.h["start"],
    )  # fmt: skip
    assert hotel.upgrades(reservation) == []  # Aucune chambre de ce type.
    rooms.create_room(establishment_id=place.pk, number="501", room_type_id=suite.pk)
    assert [row["name"] for row in hotel.upgrades(reservation)] == ["Suite"]
    assert redemption.upgrades_with(tenant.customer, place.pk) == ""
    gold = place.rules.levels[2]["key"]
    back(place.account, level=gold)
    assert redemption.upgrades_with(tenant.customer, place.pk) == "Or"
    assert RoomType.objects.filter(pk=suite.pk).exists()


# Le compte pendant une réservation.


def test_un_compte_reserve_ne_se_clot_pas(place):
    hold(place, note(place), 450)
    place.account.refresh_from_db()
    version = place.account.version
    with refused("POINTS_RESERVES"):
        loyalty.set_status(place.account.pk, version=version, status="suspendu", reason="x")
    with refused("POINTS_INSUFFISANTS"):
        loyalty.adjust(
            place.account.pk, establishment_id=place.pk, version=version, points=-60, reason="x"
        )
    assert redemption.pending(place.pk)
    assert loyalty.detail(place.account, place.today, None)["reserved"] == 450


def test_l_anonymisation_retire_la_remise(place):
    bill = note(place)
    row = use(place, bill, 100)
    loyalty.anonymised(customers.resolve(place.account.customer_id))
    row.refresh_from_db()
    assert (row.status, open_bill(bill).loyalty_ref) == ("liberee", "")
    assert loyalty.balance(place.account) == 0


def test_ce_qui_est_fini_ne_change_plus(place):
    bill = note(place)
    row = use(place, bill, 100)
    piece = pay(open_bill(bill), place.till).invoice
    for change in (
        lambda: LoyaltyHold.objects.filter(pk=row.pk).update(status="reservee"),
        lambda: Invoice.objects.filter(pk=piece.pk).update(loyalty_points=1),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()
    with refused("POINTS_UTILISES"):
        redemption.release(row.pk)


# Valeur des points.


def test_la_valeur_s_arrete_chaque_mois(place):
    first = place.today.replace(day=1)
    later_on = criteria.months_before(first, -2)
    assert liability.close_months(place.today) == 0
    assert liability.close_months(later_on) == 2
    assert liability.close_months(later_on) == 0
    rows = LoyaltyValue.objects.order_by("month")
    assert [(row.points, row.value) for row in rows] == [(500, 25), (500, 25)]
    assert rows[0].month == first
    with pytest.raises(DatabaseError), transaction.atomic():
        rows.update(points=1)
    told_ = DomainEvent.objects.filter(kind="crm.points_liability_calculated")
    assert told_.count() == 2
    # Un compte négatif ne réduit pas ce qui est promis aux autres.
    other = enrolled(place, person("Ilunga"))
    give(other, -90)
    assert liability.on(place.today)["points"] == 500


def test_la_tache_libere_les_reservations_meme_la_nuit(place, monkeypatch):
    row = hold(place, note(place), 10)
    LoyaltyHold.objects.filter(pk=row.pk).update(expires_at=timezone.now() - DAY)
    clock = timezone.localtime().replace(hour=3)
    monkeypatch.setattr(timezone, "localtime", lambda *args: clock)
    assert tasks.follow_loyalty() == 1


def test_le_partage_d_un_montant(place):
    assert taxes.shares([D(1), D(1), D(1)], D(10), "USD") == [D("3.33"), D("3.34"), D("3.33")]
    assert taxes.shares([D(0), D(0)], D(0), "USD") == [0, 0]


# Par l'API.


def test_qui_peut_utiliser_des_points(client, place):
    bill = note(place)
    waiter = place.person("sam", "serveur")
    asked = {
        "context": "addition",
        "ref": str(bill.pk),
        "account_id": str(place.account.pk),
        "points": 100,
    }

    def call(user, verb, path="", body=None):
        client.force_login(user)
        more = {"data": json.dumps(body), "content_type": "application/json"} if body else {}
        return getattr(client, verb)(f"{API}{path}", headers=place.headers, **more)

    assert call(waiter.user, "post", "", asked).status_code == 403
    desk = place.desk.user
    shown = call(desk, "get", f"?context=addition&ref={bill.pk}&search={place.account.number}")
    assert shown.json()["members"][0]["most"] == 500, shown.content
    made = call(desk, "post", "", asked)
    assert made.status_code == 201, made.content
    path = f"/{made.json()['id']}"
    # Un essai manqué reste compté malgré le refus.
    LoyaltyHold.objects.update(code_hash="x" * 64)
    assert call(desk, "post", f"{path}/confirm", {"proof": "code", "code": "1"}).status_code == 409
    assert LoyaltyHold.objects.get().tries == 1
    head = place.person("lea", "chef_de_salle").user
    done = call(head, "post", f"{path}/confirm", {"proof": "piece_identite"})
    assert done.status_code == 200, done.content
    assert done.json()["confirmed"] and done.json()["amount"] == "5.00"
    page = client.get(f"/api/v1/pos/orders/{bill.order_id}", headers=place.headers).json()
    assert page["bills"][0]["loyalty_member"] == "Kabongo"
    assert Bill.objects.filter(loyalty_points=100).count() == 1
    assert call(desk, "post", f"{path}/release", {}).json()["status"] == "liberee"


def test_les_paiements_restent_ceux_de_la_facture(place):
    bill = note(place)
    use(place, bill, 100)
    piece = pay(open_bill(bill), place.till).invoice
    assert (payments.balance_due(piece), piece.status) == (0, "soldee")


def test_un_chef_identifie_par_son_code_pin(client, place):
    """Sur la tablette d'un serveur, le chef de salle agit en son nom, sauf pour ses points."""
    tenant, bill = place.till, note(place)
    _, code = terminals.create(outlet_id=tenant.place.pk, name="T1", **here(tenant))
    _, key = terminals.pair(place.pk, code)
    shared, chief = staff(tenant, "Tablette", "serveur"), staff(tenant, "Max", "chef_de_salle")
    pin = define(chief, "9173")
    client.force_login(shared.user)
    base = {**place.headers, "X-Terminal-Key": key}

    def post(path, body, **extra):
        return client.post(
            path, json.dumps(body), content_type="application/json", headers={**base, **extra}
        )

    asked = {
        "context": "addition",
        "ref": str(bill.pk),
        "account_id": str(place.account.pk),
        "points": 100,
    }
    # Le compte de la tablette n'a pas ce droit ; la personne identifiée, si.
    assert post(API, asked).status_code == 403
    opened = post(reverse("pos-terminal-pin-login"), {"pin_id": str(pin.pk), "pin": "9173"})
    as_chief = {"X-Server-Token": opened.json()["token"]}
    LoyaltyAccount.objects.filter(pk=place.account.pk).update(staff=chief.user.pk)
    refusal = post(API, asked, **as_chief)
    assert (refusal.status_code, refusal.json()["code"]) == (409, "COMPTE_PERSONNEL_INTERDIT")
    LoyaltyAccount.objects.filter(pk=place.account.pk).update(staff=None)
    made = post(API, asked, **as_chief)
    assert made.status_code == 201, made.content
    path = f"{API}/{made.json()['id']}/confirm"
    done = post(path, {"proof": "piece_identite"}, **as_chief)
    assert done.status_code == 200, done.content
    row = LoyaltyHold.objects.get()
    assert row.requested_by_id == row.confirmed_by_id == chief.user.pk
    assert open_bill(bill).loyalty_points == 100

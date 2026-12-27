"""Événements servis au point de vente (spécifications phase 6, 10.4 à 10.6 ; lot EV-L6)."""

import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.errors_identity import PermissionRefused
from apps.core.models import AuditLog, Establishment, User
from apps.core.services import parameters
from apps.core.services.legal_entities import VersionConflict
from apps.events.models import Supplement, TabCharge, TabItem, TabPlan
from apps.events.services import account, bookings, reports, review, running, tabs
from apps.events.tests.conftest import DAY, house  # noqa: F401 (fixture)
from apps.events.tests.test_outcome import (
    bill as invoice,
)
from apps.events.tests.test_outcome import (
    cancel as cancel_event,
)
from apps.events.tests.test_outcome import (
    confirm,
    feast,
    finish,
    fresh,
)
from apps.events.tests.test_outcome import (
    pay as deposit,
)
from apps.events.tests.test_quotes import sale  # noqa: F401 (fixture)
from apps.pos.models import Bill, EventCharge, Inclusion, Order
from apps.pos.services import banquets, bills, moves, rooms
from apps.pos.services import reports as sales
from apps.pos.services.clock import today
from apps.socle.models import Invoice, Payment
from apps.socle.services import cash, invoices

from .test_bills import ask, boss, pay, served, till  # noqa: F401 (fixture)
from .test_menu import refused
from .test_orders import add, alpha, begin, waiter  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def party(till, sale, monkeypatch):  # noqa: F811
    """Un mariage confirmé, le jour même : 100 USD de boissons au compte de l'organisateur."""
    feast(sale)
    deposit(sale, "1252.80")
    confirm(sale)
    monkeypatch.setattr("apps.events.services.quotes.today", lambda place: DAY)
    till.sale = sale
    till.event = sale.booking.pk
    return till


def plan(tenant, limit="100", *items):
    found = TabPlan.objects.filter(booking_id=tenant.event).first()
    return tabs.save(
        tenant.event,
        expected_version=found and found.version,
        limit=limit and D(limit),
        items=[{"item_id": i.pk, "quantity": n, "per_person": p} for i, n, p in items],
    )


def link(order, tenant, booking="same", actor=None):
    return banquets.attach(
        order.pk,
        actor=actor or boss(tenant),
        expected_version=Order.objects.get(pk=order.pk).version,
        booking_id=tenant.event if booking == "same" else booking,
    )


def at_table(tenant, *dishes):
    return link(served(tenant, *dishes), tenant)


def charge(bill, tenant, *, key=None, actor=None, **options):
    return banquets.charge(
        bill.pk, actor=actor or boss(tenant), key=key or str(uuid.uuid4()), **options
    )


def undo(bill, tenant, **options):
    return banquets.reverse(
        bill.pk, actor=options.get("actor") or boss(tenant), reason=options.get("reason", "Erreur")
    )


def include(order, tenant, *items):
    return banquets.include(
        order.pk,
        actor=boss(tenant),
        expected_version=Order.objects.get(pk=order.pk).version,
        items=[{"line_id": line.pk, "quantity": n} for line, n in items],
    )


def of_drawer(tenant):
    now = today(tenant.establishment.pk)
    return sales.of_days(tenant.establishment.pk, start=now, end=now)


def seen(order, tenant):
    return banquets.situation(order.pk, boss(tenant))


# Au compte de l'organisateur.


def test_une_addition_va_au_compte_sans_facture_ni_argent(party):
    plan(party)
    order = at_table(party, (party.dish, 2), (party.drink, 1))
    (bill,) = ask(order, party)
    done = charge(bill, party, key="k1")
    assert charge(bill, party, key="k1").pk == done.pk  # Même envoi reçu deux fois.
    refused("ADDITION_DEJA_REGLEE", charge, bill, party)
    assert (done.status, done.invoice_id, done.charged_to_event) == ("reglee", None, True)
    row = TabCharge.objects.get()
    assert (row.total, row.total_ht, row.over) == (D(28), D("24.14"), D(0))
    assert [line["label"] for line in row.lines] == ["Poulet", "Primus"]
    assert not Invoice.objects.filter(origin_type="pos_bill").exists()
    assert not Payment.objects.filter(origin_type="pos_bill").exists()
    assert cash.expected(party.session)["USD"] == 0
    assert Order.objects.get(pk=order.pk).status == "cloturee"
    assert AuditLog.objects.filter(action="bill.charge_to_event").count() == 1
    content, name = bills.ticket(bill.pk, actor=boss(party))
    assert content.startswith(b"%PDF") and name == "Evenement-1.pdf"


def test_la_limite_previent_puis_demande_un_accord(party):
    plan(party, "30")
    first = at_table(party, (party.dish, 2))
    # La commande ouverte compte déjà : 25 sur 30, au-delà des 80 %.
    assert (seen(first, party)["level"], seen(first, party)["left"]) == ("proche", D(5))
    (bill,) = ask(first, party)
    charge(bill, party)
    second = at_table(party, (party.dish, 1))
    assert seen(second, party)["level"] == "atteinte"
    (more,) = ask(second, party)
    refused("LIMITE_ATTEINTE", charge, more, party)
    lea = waiter()
    Order.objects.filter(pk=second.pk).update(server=lea.user_id)
    refused("LIMITE_ATTEINTE", charge, more, party, actor=lea, accept=True)
    assert Bill.objects.get(pk=more.pk).status == "ouverte"
    charge(more, party, accept=True)
    row = TabCharge.objects.get(bill_ref=more.pk)
    assert (row.over, row.approved_by_id) == (D("7.50"), party.user.pk)


def test_l_organisateur_accepte_de_depasser(party):
    plan(party, "10")
    (bill,) = ask(at_table(party, (party.dish, 1)), party)
    charge(bill, party, agreed_name="  Aline K. ")
    row = TabCharge.objects.get()
    assert (row.over, row.agreed_name, row.approved_by_id) == (D("2.50"), "Aline K.", None)
    trace = AuditLog.objects.get(action="event.tab_charged")
    assert "Aline" not in str(trace.after) and trace.after["agreed_by"] == "organisateur"
    tabs.forget(party.sale.client)
    assert TabCharge.objects.get().agreed_name == "(effacé)"


def test_sans_compte_ouvert_la_personne_paie(party):
    plan(party, None, (party.drink, 2, False))
    order = at_table(party, (party.dish, 1))
    (bill,) = ask(order, party)
    refused("COMPTE_NON_OUVERT", charge, bill, party)
    pay(bill, party)
    assert Order.objects.get(pk=order.pk).status == "cloturee"


def test_quels_evenements_se_servent(party, monkeypatch):
    here = party.establishment.pk
    order = served(party, (party.dish, 1))
    assert banquets.listed(here) == []  # Rien de réglé au dossier.
    refused("EVENEMENT_FERME", link, order, party)
    plan(party)
    (found,) = banquets.listed(here)
    assert set(found) == {"booking_id", "number", "title"}
    monkeypatch.setattr(
        "apps.events.services.quotes.today", lambda place: DAY.replace(day=DAY.day - 1)
    )
    assert banquets.listed(here) == []  # La veille.
    refused("EVENEMENT_FERME", link, order, party)


def test_une_autre_organisation_ne_voit_rien(party, tenants):
    from apps.core.context import tenant_context
    from apps.events.models import Booking

    plan(party)
    order = served(party, (party.dish, 1))
    with pytest.raises(Booking.DoesNotExist):
        link(order, party, uuid.uuid4())
    other = tenants[1]
    with tenant_context(organisation_id=other.organisation.id, user_id=other.user.id):
        assert not TabPlan.objects.exists() and not EventCharge.objects.exists()


def test_une_annexe_sert_les_evenements_de_son_etablissement(party):
    main = Establishment.objects.get(pk=party.establishment.pk)
    annex = Establishment.objects.create(
        code="ANX", name="Paillote", legal_entity_id=main.legal_entity_id, parent=main
    )
    assert banquets.place(annex.pk) == main
    assert party.establishment.pk in banquets.places(main.pk)


# Annuler, détacher, fusionner.


def test_une_addition_portee_par_erreur_redevient_a_payer(party):
    plan(party)
    order = at_table(party, (party.dish, 1))
    (bill,) = ask(order, party)
    charge(bill, party)
    with pytest.raises(PermissionRefused):
        undo(bill, party, actor=boss(party, may_refund=False))
    refused("MOTIF_OBLIGATOIRE", undo, bill, party, reason=" ")
    undo(bill, party)
    assert Bill.objects.get(pk=bill.pk).status == "imputation_annulee"
    assert TabCharge.objects.get().cancelled_at
    refused("IMPUTATION_ABSENTE", undo, bill, party)
    assert seen(order, party)["used"] == 0
    (again,) = [b for b in bills.of(order) if b.status == "ouverte"]
    pay(again, party)
    assert cash.expected(party.session)["USD"] == D("12.50")


def test_une_commande_engagee_garde_son_evenement(party):
    plan(party)
    order = at_table(party, (party.dish, 2))
    first, _ = ask(order, party, "egale", count=2)
    charge(first, party)
    refused("EVENEMENT_ENGAGE", link, order, party, None)
    undo(first, party)
    assert link(order, party, None).event_number == ""


def test_une_version_perimee_est_refusee(party):
    plan(party)
    order = served(party, (party.dish, 1))
    with pytest.raises(VersionConflict):
        banquets.attach(order.pk, actor=boss(party), expected_version=99, booking_id=party.event)


def test_deux_commandes_reunies_suivent_l_evenement(party):
    plan(party)
    other = party.place.tables.exclude(pk=party.table.pk).first()
    source = at_table(party, (party.dish, 1))
    target = served(party, (party.drink, 1), table_id=other and other.pk)
    moves.merge(
        source.pk,
        actor=boss(party),
        expected_version=Order.objects.get(pk=source.pk).version,
        target_id=target.pk,
    )
    assert Order.objects.get(pk=target.pk).event_ref == party.event


# Compris dans le forfait.


def test_le_forfait_sort_a_prix_nul_jusqu_a_epuisement(party):
    plan(party, None, (party.drink, 3, False))
    order = at_table(party, (party.drink, 4), (party.dish, 1))
    drink = order.lines.get(item=party.drink)
    dish = order.lines.get(item=party.dish)
    refused("FORFAIT_EPUISE", include, order, party, (drink, 4))
    refused("ARTICLE_NON_COMPRIS", include, order, party, (dish, 1))
    include(order, party, (drink, 3))
    assert seen(order, party)["items"][0]["left"] == 0
    (bill,) = ask(order, party)
    assert bill.total == D("15.50")  # Une bière de plus et le plat.
    row = Inclusion.objects.get()
    version = Order.objects.get(pk=order.pk).version
    rooms.withdraw(row.pk, actor=boss(party), expected_version=version)
    assert TabItem.objects.get().used == 0


def test_le_forfait_par_personne_suit_le_nombre_garanti(party):
    plan(party, None, (party.drink, 2, True))
    assert tabs.view(fresh(party.sale))["items"][0]["planned"] == 160


def test_le_reglage_ne_descend_pas_sous_ce_qui_est_servi(party):
    plan(party, "50", (party.drink, 3, False))
    order = at_table(party, (party.drink, 2), (party.dish, 1))
    include(order, party, (order.lines.get(item=party.drink), 2))
    (bill,) = ask(order, party)
    charge(bill, party)
    refused("LIMITE_INVALIDE", plan, party, "10", (party.drink, 3, False))
    refused("LIMITE_INVALIDE", plan, party, None, (party.drink, 3, False))
    refused("FORFAIT_ENTAME", plan, party, "50", (party.drink, 1, False))
    refused("FORFAIT_ENTAME", plan, party, "50")
    plan(party, "50", (party.drink, 2, False))
    with pytest.raises(VersionConflict):
        tabs.save(party.event, expected_version=1, limit=D(80), items=[])


def test_on_ne_regle_qu_un_evenement_vendu(house):  # noqa: F811
    booking = house.ask(house.slot(house.a))
    refused("NON_VENDU", tabs.save, booking.pk, expected_version=None, limit=D(5), items=[])


# Facture, bilan, rapports.


def test_l_organisateur_recoit_une_seule_facture(party, monkeypatch):
    plan(party, "100", (party.drink, 2, False))
    order = at_table(party, (party.dish, 2), (party.drink, 2))
    include(order, party, (order.lines.get(item=party.drink), 2))
    (bill,) = ask(order, party)
    finish(party.sale, monkeypatch)
    refused("ADDITION_OUVERTE", invoice, party.sale)
    charge(bill, party)
    before = Invoice.objects.count()
    booking = invoice(party.sale)
    assert Invoice.objects.count() == before + 1
    # 3 132 du contrat et 25 du bar, TVA de l'addition reprise telle quelle.
    assert (booking.invoice.total, booking.invoice.total_ht) == (D(3157), D("2721.55"))
    line = booking.invoice.lines.get(label__startswith="Poulet")
    assert (line.quantity, line.total) == (D(2), D(25))
    refused("EVENEMENT_FACTURE", undo, bill, party)
    late = served(party, (party.dish, 1))
    refused("EVENEMENT_FERME", link, late, party)


def test_les_memes_articles_se_regroupent_sur_la_facture(party):
    plan(party)
    for _ in range(2):
        (bill,) = ask(at_table(party, (party.dish, 1)), party)
        charge(bill, party)
    rows = [r for r in account.view(fresh(party.sale))["lines"] if r["group"] == "consommation"]
    (row,) = rows
    assert (row["count"], row["total"]) == (D(2), D(25))


def test_un_avoir_rouvre_le_compte_avec_ses_consommations(party, monkeypatch):
    plan(party)
    (bill,) = ask(at_table(party, (party.dish, 1)), party)
    charge(bill, party)
    finish(party.sale, monkeypatch)
    booking = invoice(party.sale)
    assert booking.review
    invoices.credit(booking.invoice_id, reason="Erreur")
    row = bookings.reopen(booking.pk, expected_version=booking.version)
    assert row.status == "termine" and row.review == {}
    assert account.view(row)["total"] == D("3144.50")


def test_un_evenement_consomme_ne_s_annule_plus(party):
    plan(party)
    order = at_table(party, (party.dish, 1))
    refused("ADDITION_OUVERTE", cancel_event, party.sale)
    (bill,) = ask(order, party)
    charge(bill, party)
    refused("ADDITION_RATTACHEE", cancel_event, party.sale)


def test_le_bilan_compare_et_s_arrete_a_la_facture(party, monkeypatch):
    plan(party)
    (bill,) = ask(at_table(party, (party.dish, 2)), party)
    charge(bill, party)
    Supplement.objects.create(
        booking_id=party.event,
        label="Heure",
        quantity=2,
        unit_price=50,
        cost=20,
        sales_family="services",
    )
    finish(party.sale, monkeypatch, present=90)
    found = review.of(fresh(party.sale))
    groups = {g["group"]: (g["planned"], g["real"]) for g in found["groups"]}
    assert groups["restauration"] == (D(2000), D(2250))  # 90 présents au lieu de 80.
    assert groups["supplement"] == (D(0), D(100))
    assert groups["consommation"] == (D(0), D("21.55"))
    assert (found["planned"], found["real"]) == (D(2700), D("3071.55"))
    # Seul le supplément a un coût connu : 100 vendus, 40 de coût.
    margin = found["real_margin"]
    assert (margin["margin"], margin["percent"], margin["unknown"]) == (D(60), D("60.0"), 4)
    invoice(party.sale)
    Supplement.objects.update(cost=49)
    assert review.of(fresh(party.sale)) == found


def test_le_rapport_d_une_periode(party, monkeypatch):
    plan(party)
    here = party.establishment.pk
    found = reports.of_period(here, start=DAY, end=DAY, with_margin=True)
    rooms_ = {row["name"]: row for row in found["spaces"]}
    assert (rooms_["Salle A"]["days"], rooms_["Salle A"]["percent"]) == (1, 100)
    assert rooms_["Salle A"]["hours"] == 5 and rooms_["Salle B"]["days"] == 0
    (money_,) = found["revenue"]
    assert (money_["coming"], money_["invoiced"]) == (D(2700), D(0))
    finish(party.sale, monkeypatch)
    invoice(party.sale)
    (money_,) = reports.of_period(here, start=DAY, end=DAY, with_margin=True)["revenue"]
    assert (money_["coming"], money_["invoiced"]) == (D(0), D(2700))
    assert (money_["unknown"], money_["margin"]) == (3, None)  # Aucun coût saisi.
    refused("DATES_INVALIDES", reports.of_period, here, start=DAY, end=DAY.replace(year=2092))


def test_la_conversion_compte_les_dossiers_decides(house):  # noqa: F811
    first, _ = house.ask(house.slot(house.a)), house.ask(title="Autre")
    bookings.lose(first.pk, expected_version=first.version, reason="Trop cher")
    now = today(house.pk)
    found = reports.of_period(house.pk, start=now, end=now)["conversion"]
    assert (found["total"]["asked"], found["total"]["percent"]) == (2, 0)
    assert found["total"]["open"] == 1
    assert found["reasons"] == [{"reason": "Trop cher", "count": 1}]


def test_le_rapport_de_caisse_montre_les_evenements(party):
    plan(party, "100", (party.drink, 2, False))
    order = at_table(party, (party.dish, 1), (party.drink, 1))
    include(order, party, (order.lines.get(item=party.drink), 1))
    (bill,) = ask(order, party)
    charge(bill, party)
    content = of_drawer(party)
    assert [(e["amount"], e["reversed"]) for e in content["events"]] == [("12.50", False)]
    assert content["included"][0]["meal"].startswith("Événement EV-")
    undo(bill, party)
    content = of_drawer(party)
    assert content["events"][1]["amount"] == "-12.50"
    assert content["sales"][0]["net"] == "0.00"
    report, _ = sales.document(party.establishment.pk, content)
    assert report.startswith(b"%PDF")
    assert sales.workbook(party.establishment.pk, content)["content"]


def test_le_jour_j_ne_montre_aucun_montant(party):
    plan(party, "20")
    at_table(party, (party.dish, 1))
    (event,) = running.board(party.establishment.pk, DAY)
    assert event["tab"] == {"level": "libre", "open_orders": 1}


# Base et routes.


def test_la_base_fige_une_imputation(party):
    plan(party)
    (bill,) = ask(at_table(party, (party.dish, 1)), party)
    charge(bill, party)
    for rows, values in (
        (TabCharge.objects.all(), {"total": 1}),
        (EventCharge.objects.all(), {"event_number": "X"}),
        (Bill.objects.filter(pk=bill.pk), {"charged_to_event": False}),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            rows.update(**values)


def test_par_les_routes(party, client):
    plan(party, "10", (party.drink, 1, False))
    order = served(party, (party.dish, 1))
    client.force_login(User.objects.get(pk=party.user.pk))
    headers = {
        "X-Organisation-Id": str(party.organisation.pk),
        "X-Establishment-Id": str(party.establishment.pk),
    }

    def call(method, name, *args, **body):
        options = {} if method == "get" else {"data": body, "content_type": "application/json"}
        more = {"Idempotency-Key": "k9"} if method == "post" else {}
        return getattr(client, method)(
            reverse(name, args=args), headers={**headers, **more}, **options
        )

    assert call("get", "pos-order-event", order.pk).status_code == 204
    (row,) = call("get", "pos-event-list").json()
    linked = call(
        "put", "pos-order-event", order.pk, version=order.version, booking_id=row["booking_id"]
    )
    assert linked.status_code == 200 and linked.json()["event_number"] == row["number"]
    shown = call("get", "pos-order-event", order.pk).json()
    assert (shown["limit"], shown["level"]) == ("10.00", "atteinte")
    (bill,) = ask(order, party)
    denied = call("post", "pos-bill-charge-to-event", bill.pk)
    assert denied.status_code == 409 and denied.json()["code"] == "LIMITE_ATTEINTE"
    done = call("post", "pos-bill-charge-to-event", bill.pk, agreed_name="Aline")
    assert done.json()["event_charge"]["event_number"] == row["number"]
    tab = call("get", "events-tab", party.event).json()
    assert (tab["used"], tab["charges"][0]["over"]) == ("12.50", "2.50")
    menu = call("get", "events-tab-menu").json()
    assert {"Poulet", "Primus"} <= {item["name"] for item in menu}
    found = call("get", "events-review", party.event).json()
    assert found["planned"] == "2700.00"
    report = call("get", "events-report")
    assert report.status_code == 200
    book = call("get", "events-report-export")
    assert book.status_code == 200 and book.content[:2] == b"PK"


def test_la_marge_demande_son_droit(party):
    from django.test import Client

    seller = party.sale.seller
    client = Client()
    client.force_login(User.objects.get(pk=seller.user_id))
    headers = {
        "X-Organisation-Id": str(party.organisation.pk),
        "X-Establishment-Id": str(party.establishment.pk),
    }
    answer = client.get(reverse("events-review", args=[party.event]), headers=headers)
    assert answer.status_code in (200, 403)
    if answer.status_code == 200:
        assert answer.json()["real_margin"] is None
    assert client.get(reverse("events-report"), headers=headers).status_code == 403


def test_une_conversion_garde_le_hors_taxe_exact(till):  # noqa: F811
    from apps.socle.services import money

    money.add_rate(source="USD", target="CDF", rate=D("2800"))
    line = {
        "quantity": D(3),
        "unit_ht": D("2.5862"),
        "total_ht": D("7.76"),
        "total": D(9),
        "discount_ht": D(0),
        "taxes": [{"code": "TVA16", "rate": "16", "amount": "1.24"}],
        "cost": None,
    }
    found = money.convert_line(line, "USD", "CDF")
    assert found["total"] == D(25200)
    assert found["total_ht"] + found["taxes"][0]["amount"] == found["total"]
    assert found["cost"] is None
    assert parameters.get("events.tab_warning_percent", till.establishment.pk) == 80

"""Profil, historique et mesures (spécifications du CRM, section 3 ; lot CRM-L2)."""

import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.core.context import current, tenant_context
from apps.core.models import AuditLog, DomainEvent, Establishment
from apps.core.services import domain_events, modules, rights
from apps.crm import tasks
from apps.crm.models import ConsentEvent, CustomerFact, CustomerMetric, CustomerProfile
from apps.crm.services import history, measures, profiles
from apps.events.services import offers, quotes
from apps.events.tests.conftest import prepare as event_house
from apps.events.tests.test_outcome import cancel as cancel_event
from apps.events.tests.test_outcome import confirm, feast
from apps.events.tests.test_quotes import TERMS
from apps.pms.models import Rate
from apps.pms.services import folios, reservations, rooms, stays
from apps.pms.tests.test_reservations import book, held, prepare
from apps.pos.services import bills, menu
from apps.pos.tests.test_bills import ask, pay, served, till  # noqa: F401 (fixture)
from apps.pos.tests.test_menu import here
from apps.pos.tests.test_orders import alpha, begin  # noqa: F401 (fixture)
from apps.pos.tests.test_rooms import charge, undo
from apps.socle.services import customers, invoices, taxes
from apps.socle.services import history as pieces

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
MEASURES = ("stays", "nights", "visits", "events", "stays_year", "no_shows", "due", "last_visit_on")


@pytest.fixture
def h(till):  # noqa: F811
    """Un hôtel, son restaurant et le CRM ; le client loge chambre 101 à 110 la nuit."""
    modules.subscribe("crm", starts_on=datetime.date(2020, 1, 1))
    modules.activate(till.establishment.pk, "crm")
    guest = till.customer = person("Kabongo")
    customers.update_sensitive(guest.pk, documents=[{"doc_type": "passeport", "number": "OP-0099"}])
    till.h = prepare(till, room_count=3)
    till.h["till"] = till
    Rate.objects.update(price=110)
    return till.h


def told():
    """Livre tous les messages en attente."""
    while domain_events.deliver():
        pass


def later(monkeypatch, h, days):
    day = h["start"] + days * DAY
    monkeypatch.setattr(rooms, "today", lambda establishment_id: day)
    monkeypatch.setattr(rooms, "clock_day", lambda establishment_id: day)
    monkeypatch.setattr(stays, "local_date", lambda establishment: day)


def leave(h, reservation):
    return stays.check_out(
        reservation.pk, held=held(h), allow_unpaid=True, may_allow=True, reason="Essai"
    )


def arrive(h, room=0, nights=2, **options):
    row = book(h, offset=0, nights=nights)
    return stays.check_in(row.pk, room_id=h["rooms"][room].pk, accept_dirty=True, **options)


def stay(h, monkeypatch, nights=2, **options):
    row = arrive(h, nights=nights, **options)
    later(monkeypatch, h, nights)
    return leave(h, row)


def kinds(customer):
    rows = CustomerFact.objects.filter(profile__customer=customer)
    return sorted(rows.values_list("kind", flat=True))


def numbers(customer):
    rows = CustomerMetric.objects.filter(profile__customer=customer).order_by("establishment_id")
    return list(rows.values(*MEASURES))


def money_of(customer, h):
    return profiles.amounts(customer, [h["eid"]])


def picture():
    """Tout l'historique, sans les identifiants des lignes."""
    names = [*history.COPIED, "source_module", "source_ref", "profile__customer_id"]
    return sorted(map(str, CustomerFact.objects.values_list(*names))), sorted(
        map(str, CustomerMetric.objects.values_list("profile__customer_id", *MEASURES))
    )


def person(name, **more):
    return customers.create(kind="personne", last_name=name, force=True, **more)


@pytest.fixture
def example(h, monkeypatch):
    """3.3 : deux nuits payées par la société, un dîner à 38,00 mis sur la chambre."""
    tenant = h["till"]
    company = customers.create(kind="societe", category="societe", company_name="Transco")
    guest = customers.update(
        tenant.customer.pk,
        expected_version=customers.resolve(tenant.customer.pk).version,
        company_id=company.pk,
    )
    row = arrive(h)
    folios.open_folio(row.stay, payer_id=company.pk, routes=["nuitee"])
    dinner = menu.create_item(
        name="Dîner", category_id=tenant.food.pk, price="44.08", **here(tenant)
    )
    (bill,) = ask(served(tenant, (dinner, 1), covers=2), tenant)
    charge(bill, tenant, stay=row.stay)
    later(monkeypatch, h, 2)
    leave(h, row)
    told()
    h["guest"], h["company"], h["row"] = guest, company, row
    return h


def test_the_example_counts_nothing_twice(example):
    guest, company = example["guest"], example["company"]
    assert kinds(guest) == ["covered", "invoice", "reservation", "stay", "visit"]
    (seen,) = numbers(guest)
    assert (seen["stays"], seen["nights"], seen["visits"]) == (1, 2, 1)
    assert seen["last_visit_on"] == example["start"] + 2 * DAY
    mine, theirs = money_of(guest, example), money_of(company, example)
    assert (mine["totals"][0]["paid"], mine["totals"][0]["currency"]) == ("38.00", "USD")
    assert mine["covered"] == [{"own_company": True, "currency": "USD", "amount": "220.00"}]
    assert (theirs["totals"][0]["paid"], theirs["covered"]) == ("220.00", [])
    assert kinds(company) == ["invoice"]
    (traveller,) = profiles.travellers(company, [example["eid"]])
    assert (traveller["customer_id"], traveller["nights"]) == (guest.pk, 2)
    visit, stayed = (CustomerFact.objects.get(kind=kind) for kind in ("visit", "stay"))
    assert (visit.covers, visit.item_ref) == (2, str(example["till"].table.outlet_id))
    # Vendue au comptoir ; la société paie les nuits, le client garde son repas.
    assert (stayed.origin, stayed.payer_id) == ("direct", company.pk)
    assert stayed.item_ref == str(example["type"].pk)


def test_a_message_replayed_three_times_changes_nothing(example):
    before = picture()
    ids = set(CustomerFact.objects.values_list("pk", flat=True))
    readers = {event: name for name, names in crm_readers().items() for event in names}
    for _ in range(3):
        for event in DomainEvent.objects.filter(kind__in=readers).order_by("-occurred_at"):
            getattr(history, readers[event.kind])(event)
    assert picture() == before
    assert set(CustomerFact.objects.values_list("pk", flat=True)) == ids


def crm_readers():
    from apps.crm.manifest import READ

    return READ


def test_a_rebuild_gives_the_same_history_and_leaves_consents(example):
    before, organisation = picture(), current().organisation_id
    CustomerFact.objects.all().delete()
    CustomerProfile.objects.all().delete()
    assert picture() == ([], [])
    assert tasks.rebuild_history(str(organisation), str(example["eid"])) > 0
    assert picture() == before
    assert history.rebuild(organisation, example["eid"]) == 0
    assert not ConsentEvent.objects.exists()


def test_a_rebuild_forgets_what_no_longer_exists(example):
    profile = CustomerProfile.objects.get(customer=example["guest"])
    CustomerFact.objects.create(
        profile=profile,
        establishment_id=example["eid"],
        kind="visit",
        source_module="pos",
        source_ref="00000000-0000-0000-0000-000000000000",
        occurred_on=example["start"],
    )
    history.rebuild(current().organisation_id, example["eid"])
    assert kinds(example["guest"]).count("visit") == 1


def test_a_credit_note_takes_the_amount_back(example):
    fact = CustomerFact.objects.get(kind="invoice", profile__customer=example["company"])
    invoices.credit(fact.source_ref, reason="Erreur")
    told()
    theirs = money_of(example["company"], example)["totals"]
    assert (theirs[0]["paid"], theirs[0]["invoices"], theirs[0]["average"]) == ("0.00", 0, None)
    # Le client ne voit plus rien de pris en charge ; son séjour, lui, a bien eu lieu.
    assert money_of(example["guest"], example)["covered"] == []
    assert numbers(example["guest"])[0]["stays"] == 1


def test_two_rooms_on_the_same_dates_make_one_stay(h, monkeypatch):
    first, second = arrive(h), arrive(h, room=1)
    later(monkeypatch, h, 2)
    leave(h, first)
    told()
    guest = h["till"].customer
    assert numbers(guest)[0]["stays"] == 1
    leave(h, second)
    told()
    (seen,) = numbers(guest)
    assert (seen["stays"], seen["nights"], seen["due"]) == (1, 2, 2)
    assert seen["stays_year"] == 1


def test_a_stay_counts_only_once_ended(h):
    arrive(h)
    told()
    (seen,) = numbers(h["till"].customer)
    assert (seen["stays"], seen["last_visit_on"], seen["due"]) == (0, None, 1)
    assert not CustomerFact.objects.get(kind="stay").done


def test_occupants_have_their_stay_but_not_children(h, monkeypatch):
    friend = person("Ilunga")
    child = person("Petit")
    customers.update_sensitive(child.pk, birth_date=h["start"] - 8 * 365 * DAY)
    stay(h, monkeypatch, occupant_ids=[friend.pk, child.pk])
    told()
    (seen,) = numbers(friend)
    # Il a dormi là, mais ce n'est pas sa réservation.
    assert (seen["stays"], seen["nights"], seen["due"]) == (1, 2, 0)
    assert kinds(friend) == ["stay"]
    assert not CustomerProfile.objects.filter(customer=child).exists()


def test_no_shows_and_cancellations(h):
    guest = h["till"].customer
    row = book(h, offset=0)
    reservations.no_show(row.pk, held=held(h), reason="Absent")
    reservations.cancel(book(h, offset=3).pk, held=held(h), reason="Changement")
    told()
    # La nuit de la non-présentation est facturée : ce n'est pas un passage pour autant.
    assert kinds(guest) == ["cancellation", "invoice", "no_show", "reservation", "reservation"]
    (seen,) = numbers(guest)
    assert (seen["no_shows"], seen["due"], seen["last_visit_on"]) == (1, 1, None)


def test_a_walk_in_has_no_history_until_the_bill_takes_a_name(h):
    tenant = h["till"]
    told()
    before = picture()
    (bill,) = ask(served(tenant, (tenant.dish, 1)), tenant)
    pay(bill, tenant)
    told()
    assert picture() == before
    from apps.pos.tests.test_bills import boss

    named = person("Tshala")
    bills.reissue(bill.pk, actor=boss(tenant), customer_id=named.pk)
    told()
    assert kinds(named) == ["invoice", "visit"]
    assert money_of(named, h)["totals"][0]["paid"] == "10.78"


def test_a_company_that_pays_the_meal_did_not_dine(h):
    tenant = h["till"]
    company = customers.create(kind="societe", category="societe", company_name="Transco")
    (bill,) = ask(served(tenant, (tenant.dish, 1)), tenant)
    pay(bill, tenant, customer_id=company.pk)
    told()
    assert kinds(company) == ["invoice"]


def test_a_reversed_room_charge_takes_the_visit_back(h):
    tenant, row = h["till"], arrive(h)
    (bill,) = ask(served(tenant, (tenant.dish, 1)), tenant)
    charge(bill, tenant, stay=row.stay)
    told()
    assert "visit" in kinds(tenant.customer)
    undo(bill, tenant)
    told()
    assert "visit" not in kinds(tenant.customer)
    assert numbers(tenant.customer)[0]["visits"] == 0


def test_events_leave_no_name_behind(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        house = event_house(tenant)
        modules.subscribe("crm", starts_on=datetime.date(2020, 1, 1))
        modules.activate(house.pk, "crm")
        taxes.add_family(code="essai", name="Essai")
        house.terms = offers.save_terms(house.pk, **TERMS)
        house.booking = house.ask(house.slot(house.a))
        house.quote = quotes.create(house.booking.pk, user_id=house.seller.user_id)
        feast(house)
        confirm(house, reason="Client connu", may_override=True)
        told()
        fact = CustomerFact.objects.get(kind="event")
        assert (fact.detail, fact.reference, fact.done) == (
            "mariage",
            house.booking.number,
            False,
        )
        assert "Mariage" not in str(list(CustomerFact.objects.values()))
        assert numbers(house.client)[0]["events"] == 0
        cancel_event(house)
        told()
        assert "event_cancelled" in kinds(house.client) and "event" not in kinds(house.client)


# Fusion et anonymisation.


def test_a_merge_unites_the_facts_without_doubling_a_stay(h, monkeypatch):
    guest = h["till"].customer
    twin = person("Double")
    stay(h, monkeypatch, occupant_ids=[twin.pk])
    told()
    assert numbers(twin)[0]["stays"] == 1
    customers.merge(guest.pk, twin.pk)
    told()
    assert (
        numbers(guest)[0]["stays"] == 1
        and not CustomerProfile.objects.filter(customer=twin).exists()
    )
    before = picture()
    assert history.rebuild(current().organisation_id, h["eid"]) == 0
    assert picture() == before


def test_merging_into_a_card_without_history(h, monkeypatch):
    guest, fresh = h["till"].customer, person("Neuve")
    stay(h, monkeypatch)
    told()
    customers.merge(fresh.pk, guest.pk)
    assert numbers(fresh)[0]["stays"] == 1
    assert history.rebuild(current().organisation_id, h["eid"]) == 0


def test_anonymised_facts_lead_to_nobody_even_after_a_rebuild(example):
    from apps.socle.models import Customer

    guest = example["guest"]
    count = CustomerFact.objects.count()
    history.anonymised(guest)
    Customer.objects.filter(pk=guest.pk).update(status="anonymise")
    assert CustomerFact.objects.count() == count
    assert not CustomerProfile.objects.filter(customer=guest).exists()
    assert not profiles.listing([example["eid"]], search=guest.last_name).exists()
    assert history.rebuild(current().organisation_id, example["eid"]) == 0
    assert CustomerFact.objects.filter(profile=None).count() == 5


# Mesures qui vieillissent.


def test_a_returning_guest_needs_two_stays_within_twelve_months(h, monkeypatch):
    guest = h["till"].customer
    stay(h, monkeypatch, nights=1)
    later(monkeypatch, h, 0)
    told()
    fact = CustomerFact.objects.get(kind="stay")
    today = datetime.date.today()
    for number, ended in enumerate((30, 100)):
        CustomerFact.objects.create(
            profile=fact.profile,
            establishment_id=h["eid"],
            kind="stay",
            source_module="pms",
            source_ref=f"ancien-{number}",
            occurred_on=today - (ended + 1) * DAY,
            starts_on=today - (ended + 1) * DAY,
            ends_on=today - ended * DAY,
            nights=1,
        )
    pair = {(fact.profile_id, h["eid"])}
    measures.refresh(pair)
    assert profiles.summary(guest, h["eid"])["returning"]
    metric = CustomerMetric.objects.get(profile=fact.profile)
    assert metric.refresh_on == today - 100 * DAY + 365 * DAY
    # Un an plus tard, la même mesure se refait sans nouveau fait.
    CustomerFact.objects.filter(source_ref__startswith="ancien").update(
        ends_on=today - 400 * DAY, starts_on=today - 401 * DAY
    )
    CustomerMetric.objects.filter(profile=fact.profile).update(refresh_on=today)
    assert tasks.follow_measures() == 1
    assert not profiles.summary(guest, h["eid"])["returning"]


def test_the_year_before_a_leap_day():
    assert measures.year_before(datetime.date(2028, 2, 29)) == datetime.date(2027, 2, 28)


# Module inactif, puis activé.


def test_history_starts_when_the_module_does(till, django_capture_on_commit_callbacks):  # noqa: F811
    till.customer = person("Kabongo")
    house = prepare(till)
    book(house)
    told()
    assert not CustomerFact.objects.exists()
    modules.subscribe("crm", starts_on=datetime.date(2020, 1, 1))
    with django_capture_on_commit_callbacks() as calls:
        modules.activate(house["eid"], "crm")
    assert calls
    history.rebuild(current().organisation_id, house["eid"])
    assert kinds(till.customer) == ["reservation"]


# Ce que chacun voit (3.5).


@pytest.fixture
def two(example):
    """Une réceptionniste et une responsable limitées au premier hôtel ; un fait dans l'autre."""
    from apps.core.models import Role, RoleAssignment
    from apps.core.services import roles

    from .conftest import House

    tenant = example["till"]
    other = Establishment.objects.create(
        organisation=tenant.organisation,
        legal_entity=tenant.entity,
        code="AUTRE",
        name="Autre hôtel",
        type=tenant.establishment.type,
        status="actif",
        timezone=tenant.establishment.timezone,
        main_currency="USD",
    )
    modules.activate(other.pk, "crm")
    profile = CustomerProfile.objects.get(customer=example["guest"])
    CustomerFact.objects.create(
        profile=profile,
        establishment=other,
        kind="invoice",
        source_module="socle",
        source_ref="ailleurs",
        reference="F-AILLEURS",
        occurred_on=example["start"],
        amount=999,
        base_amount=999,
        currency="USD",
    )
    measures.refresh({(profile.pk, other.pk)})
    house = House(tenant)
    for name, code in (("rosa", "receptionniste"), ("carla", "responsable_relation_client")):
        member = house.person(name, code)
        RoleAssignment.objects.filter(membership=member).delete()
        roles.assign(
            actor=None,
            membership_id=member.pk,
            role_id=Role.objects.get(code=code).pk,
            scope="etablissements",
            establishment_ids=[example["eid"]],
        )
        setattr(house, name, member)
    rights.invalidate()
    house.other, house.guest = other, example["guest"]
    return house


def test_another_hotel_shows_one_line_only(client, two):
    path = f"/api/v1/crm/profiles/{two.guest.pk}"
    client.force_login(two.carla.user)
    seen = client.get(path, headers=two.headers).json()
    assert seen["elsewhere"] is True and len(seen["establishments"]) == 1
    for part in ("", "/timeline", "/amounts"):
        text = client.get(path + part, headers=two.headers).content.decode()
        assert "AILLEURS" not in text and "Autre" not in text and "999" not in text
    # Une seule trace par consultation des montants, sans le montant.
    (trace,) = AuditLog.objects.filter(action="customer_profile.view_amounts")
    assert "38" not in str(trace.after)


def test_the_desk_sees_the_summary_and_nothing_more(client, two):
    path = f"/api/v1/crm/profiles/{two.guest.pk}"
    client.force_login(two.rosa.user)
    seen = client.get(f"{path}/summary", headers=two.headers)
    assert seen.status_code == 200
    assert seen.json() | {"last_visit_on": None} == {
        "stays": 1,
        "visits": 1,
        "events": 0,
        "last_visit_on": None,
        "returning": False,
        "elsewhere": True,
        "preferences": [],
        "birthday": None,
        "complaint": None,
        "loyalty": None,
    }
    for part in ("", "/timeline", "/amounts"):
        assert client.get(path + part, headers=two.headers).status_code == 403
    assert client.get("/api/v1/crm/profiles", headers=two.headers).status_code == 403
    elsewhere = {**two.headers, "X-Establishment-Id": str(two.other.pk)}
    assert client.get(f"{path}/summary", headers=elsewhere).status_code in (403, 404)


def test_list_and_timeline_filters(client, two):
    client.force_login(two.carla.user)

    def names(query=""):
        found = client.get(f"/api/v1/crm/profiles{query}", headers=two.headers)
        assert found.status_code == 200, found.content
        return [row["name"] for row in found.json()["results"]]

    guest = two.guest.display_name
    assert {guest, "Transco"} <= set(names())
    assert names("?search=transco") == ["Transco"]
    assert names("?kind=personne&order=nights")[0] == guest
    assert names("?returning=true") == []
    assert names("?absent_since=2020-01-01") == []
    path = f"/api/v1/crm/profiles/{two.guest.pk}/timeline"
    rows = client.get(f"{path}?kind=stay&kind=visit", headers=two.headers).json()["results"]
    assert {row["kind"] for row in rows} == {"stay", "visit"}
    assert all("amount" not in row for row in rows)
    assert client.get(f"{path}?kind=covered", headers=two.headers).json()["results"] == []


def test_a_customer_without_history_still_has_a_page(client, two):
    unknown = person("Inconnu")
    client.force_login(two.carla.user)
    seen = client.get(f"/api/v1/crm/profiles/{unknown.pk}", headers=two.headers).json()
    assert (seen["measures"]["stays"], seen["elsewhere"], seen["next_reservation"]) == (
        0,
        False,
        None,
    )


def test_the_next_reservation_is_shown(client, two, example):
    expected = book(example, offset=10)
    client.force_login(two.carla.user)
    seen = client.get(f"/api/v1/crm/profiles/{two.guest.pk}", headers=two.headers).json()
    assert seen["next_reservation"]["number"] == expected.number


def test_rebuild_is_asked_from_the_settings(client, two, django_capture_on_commit_callbacks):
    client.force_login(two.rosa.user)
    path = "/api/v1/crm/history/rebuild"
    assert client.post(path, headers=two.headers).status_code == 403
    client.force_login(two.carla.user)
    assert client.post(path, headers=two.headers).status_code == 202
    assert AuditLog.objects.filter(action="customer_history.rebuild").count() == 1


def test_another_currency_is_converted_with_the_rate_of_the_invoice(h):
    day, base = h["start"], pieces.base_currency()

    def piece(currency, **more):
        return SimpleNamespace(currency=currency, main_currency=base, **more)

    amount = Decimal("100.00")
    assert pieces._in_base(piece(base, exchange_rate=None), amount, day) == amount
    assert pieces._in_base(piece("XAF", exchange_rate=Decimal("0.5")), amount, day) == 50
    # Aucun taux ce jour-là : on ne l'invente pas.
    assert pieces._in_base(piece("XAF", exchange_rate=None), amount, day) is None


def test_an_amount_without_a_rate_stays_apart():
    today = datetime.date(2030, 6, 1)

    def fact(ref, currency, amount, base_amount, **more):
        return CustomerFact(
            source_ref=ref,
            currency=currency,
            amount=Decimal(amount),
            base_amount=base_amount and Decimal(base_amount),
            **{"kind": "invoice", "occurred_on": today, **more},
        )

    usd, eur = measures.amounts(
        [
            fact("a", "USD", "100", "100"),
            fact("b", "CDF", "50000", "20"),
            fact("c", "CDF", "-50000", "-20", kind="credit_note", reverses="b"),
            fact("d", "EUR", "30", None),
            fact("e", "USD", "40", "40", occurred_on=datetime.date(2028, 1, 1)),
        ],
        "USD",
        today,
    )
    assert (usd["currency"], usd["paid"], usd["year"]) == ("USD", 140, 100)
    # La facture annulée ne fait pas baisser la moyenne.
    assert (usd["invoices"], usd["average"]) == (2, 70)
    assert (eur["currency"], eur["paid"], eur["invoices"]) == ("EUR", 30, 1)

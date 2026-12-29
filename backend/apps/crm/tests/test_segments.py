"""Segments de clients (spécifications du CRM, section 6 ; lot CRM-L5)."""

import datetime
import io
import json
import zipfile
from decimal import Decimal
from itertools import count

import pytest
from django.utils import timezone

from apps.core.models import AuditLog, Establishment, Notification, RoleAssignment
from apps.core.services import modules, parameters, rights, roles
from apps.crm import tasks
from apps.crm.models import (
    CustomerFact,
    CustomerPreference,
    CustomerProfile,
    Segment,
    SegmentMember,
)
from apps.crm.services import complaints, consents, criteria, measures, segments, tastes
from apps.pms.tests.test_reservations import prepare
from apps.socle.models import Customer, CustomerAddress
from apps.socle.services import customers

from .conftest import refused

pytestmark = pytest.mark.django_db
API = "/api/v1/crm"
DAY = datetime.timedelta(days=1)
D = Decimal
numbers = count(1)


def rule(*rows, match="all", **more):
    return {"match": "all", "groups": [group(*rows, match=match, **more)]}


def group(*rows, match="all", exclude=False):
    return {"match": match, "exclude": exclude, "criteria": list(rows)}


def crit(criterion, op=None, value=None, **more):
    found = {"criterion": criterion, **more}
    return found if op is None else {**found, "op": op, "value": D(value)}


@pytest.fixture
def book(house):
    """Des clients et leurs faits, écrits comme l'historique les écrit."""
    parameters.update("organisation", values={segments.ASSESSED: True})
    house.today = timezone.localdate()

    def someone(name, **more):
        return customers.create(kind="personne", last_name=name, force=True, **more)

    def fact(customer, kind, day, *, place=None, ref=None, **more):
        profile, _ = CustomerProfile.objects.get_or_create(customer=customer)
        place = place or house.pk
        row = CustomerFact.objects.create(
            profile=profile,
            establishment_id=place,
            kind=kind,
            source_module="pms",
            source_ref=ref or f"r{next(numbers)}",
            occurred_on=day,
            **more,
        )
        measures.refresh({(profile.pk, place)})
        return row

    def slept(customer, ago, nights=2, **more):
        """Séjour terminé il y a `ago` jours."""
        end = house.today - ago * DAY
        start = end - nights * DAY
        return fact(customer, "stay", start, starts_on=start, ends_on=end, nights=nights, **more)

    def dined(customer, ago, **more):
        return fact(customer, "visit", house.today - ago * DAY, **more)

    def paid(customer, ago, amount, kind="invoice", **more):
        return fact(
            customer,
            kind,
            house.today - ago * DAY,
            amount=D(amount),
            currency="USD",
            base_amount=D(amount),
            **more,
        )

    house.someone, house.fact, house.slept = someone, fact, slept
    house.dined, house.paid = dined, paid
    house.held = rights.for_membership(house.head.pk)
    return house


def who(book, wanted, places=None):
    """Noms que la règle désigne, après relecture."""
    places = places or (book.pk,)
    kept = criteria.read(wanted, places)
    assert json.loads(json.dumps(kept)) == kept
    rows = criteria.matching(kept, criteria.Scope(tuple(places), book.today))
    return {row.customer.last_name or row.customer.company_name for row in rows}


def live(book, wanted, name="Habitués", held=None, place="here"):
    held = held or book.held
    place = book.pk if place == "here" else place
    row = segments.create(held, name=name, rule=wanted, establishment_id=place)
    return segments.activate(held, row.pk)


def names(segment):
    return {row.customer.last_name for row in segments.members(segment)}


# Critères.


def test_plus_de_trois_sejours_veut_dire_quatre(book):
    three, four = book.someone("Trois"), book.someone("Quatre")
    for ago in (10, 40, 70):
        book.slept(three, ago)
        book.slept(four, ago)
    book.slept(four, 100)
    # Deux chambres aux mêmes dates font un séjour, avec ou sans période.
    book.slept(three, 10)
    assert who(book, segments.PROVIDED["regulars"]) == {"Quatre"}
    assert who(book, rule(crit("stays", "at_least", 4, months=12))) == {"Quatre"}
    assert who(book, rule(crit("stays", "exactly", 3, months=12))) == {"Trois"}
    assert who(book, rule(crit("nights", "exactly", 6, months=12))) == {"Trois"}
    assert who(book, rule(crit("nights", "at_most", 7))) == {"Trois"}


def test_les_segments_fournis(book):
    back, fresh, eater, weekend = map(book.someone, ("Revenir", "Frais", "Gourmand", "Weekend"))
    book.slept(back, 300)
    book.slept(back, 400)
    book.slept(fresh, 20, origin="plateforme")
    for ago in (3, 5, 8):
        book.dined(eater, ago)
    friday = book.today - ((book.today.weekday() - 4) % 7 + 14) * DAY
    for start in (friday, friday - 6 * DAY):  # Un vendredi, puis un samedi.
        book.fact(weekend, "stay", start, starts_on=start, ends_on=start + 2 * DAY, nights=2)
    transco = customers.create(kind="societe", category="societe", company_name="Transco")
    book.paid(transco, 5, 900)
    for ago in (30, 60):
        book.slept(fresh if ago == 30 else back, ago + 400, nights=6, payer=transco)
    provided = {code: who(book, found) for code, found in segments.PROVIDED.items()}
    assert provided["win_back"] == {"Revenir"}
    assert provided["restaurant_only"] == {"Gourmand"}
    assert provided["weekend"] >= {"Weekend"}
    assert provided["platforms"] == {"Frais"}
    assert provided["active_companies"] == set()  # Ces nuits ont plus d'un an.
    book.slept(eater, 15, nights=10, payer=transco)
    assert who(book, segments.PROVIDED["active_companies"]) == {"Transco"}


def test_un_premier_sejour_recent(book):
    fresh, old = book.someone("Frais"), book.someone("Ancien")
    book.slept(fresh, 59)
    book.slept(old, 60)
    assert who(book, segments.PROVIDED["first_stays"]) == {"Frais"}


def test_chaque_critere_trouve_son_client(book):
    yes, no = book.someone("Oui"), book.someone("Non")
    double = str(prepare(book.tenant)["type"].pk)
    book.slept(no, 200, nights=1, origin="direct")
    book.slept(yes, 50, nights=7, origin="agence", item_ref=double)
    book.dined(no, 90)
    ahead = book.today + 40 * DAY
    book.fact(yes, "reservation", book.today, starts_on=ahead, ends_on=ahead + DAY)
    gone = book.fact(no, "reservation", book.today, starts_on=ahead, ends_on=ahead, ref="annulee")
    book.fact(no, "cancellation", book.today, starts_on=ahead, ref=gone.source_ref)
    book.fact(yes, "event", book.today - 9 * DAY, ends_on=book.today - 8 * DAY, detail="mariage")
    CustomerAddress.objects.create(customer=yes, kind="domicile", city="Goma")
    CustomerAddress.objects.create(customer=no, kind="domicile", city="Kinshasa")
    Customer.objects.filter(pk=yes.pk).update(language="en-US")
    Customer.objects.filter(pk=no.pk).update(language="fr")
    for customer, code in ((yes, "table_calme"), (no, "the")):
        tastes.record(customer.pk, code, source="client", establishment_id=book.pk, user_id=None)
    complaints.create(book.pk, description="Bruit", place="Bar", customer_id=yes.pk)
    found = {
        "origin": who(book, rule(crit("booking_source", choices=["agence", "societe"]))),
        "length": who(book, rule(crit("stay_length", "at_least", 5))),
        "ahead": who(book, rule(crit("upcoming_stay"))),
        "event": who(book, rule(crit("event", choices=["mariage"], months=1))),
        "any_event": who(book, rule(crit("event"))),
        "no_cancel": who(book, rule(crit("cancellations", "exactly", 0))),
        "city": who(book, rule(crit("city", choices=["Goma"]))),
        "language": who(book, rule(crit("language", choices=["en"]))),
        "taste": who(book, rule(crit("preference", choices=["table_calme"]))),
        "complaint": who(book, rule(crit("open_complaint"))),
        "recent": who(book, rule({**crit("last_visit", "within", 2), "unit": "months"})),
        "room": who(book, rule(crit("room_type", choices=[double]))),
        "no_meal": who(book, rule(crit("visits", "at_most", 0))),
    }
    assert found == dict.fromkeys(found, {"Oui"})
    assert who(book, rule(crit("lead_time", "at_least", 40))) == {"Oui", "Non"}
    assert who(book, rule(crit("lead_time", "at_least", 41))) == set()
    assert who(book, rule({**crit("last_meal", "older", 2), "unit": "months"})) == {"Non"}


def test_les_montants_deduisent_les_avoirs(book):
    big, undone = book.someone("Grand"), book.someone("Rendu")
    book.paid(big, 10, 300)
    book.paid(big, 400, 100)
    first = book.paid(undone, 10, 500)
    book.paid(undone, 9, -500, kind="credit_note", reverses=first.source_ref)
    assert who(book, rule(crit("paid", "at_least", 300, months=12))) == {"Grand"}
    assert who(book, rule(crit("paid", "at_least", 301, months=12))) == set()
    assert who(book, rule(crit("paid", "at_most", 0))) == {"Rendu"}
    assert who(book, rule(crit("average", "at_least", 200))) == {"Grand"}
    assert who(book, rule(crit("average", "at_least", 201))) == set()
    assert who(book, rule(crit("average", "at_most", 100))) == {"Rendu"}


def test_et_ou_sauf(book):
    a, b, c = map(book.someone, "ABC")
    book.slept(a, 10)
    book.dined(b, 10)
    book.slept(c, 10)
    book.dined(c, 10)
    slept, dined = crit("stays", "at_least", 1), crit("visits", "at_least", 1)
    assert who(book, rule(slept, dined)) == {"C"}
    assert who(book, rule(slept, dined, match="any")) == {"A", "B", "C"}
    two = {"match": "any", "groups": [group(slept), group(dined, exclude=True)]}
    assert who(book, two) == {"A"}
    assert who(book, {**two, "groups": [group(slept), group(dined)]}) == {"A", "B", "C"}
    assert who(book, {"match": "all", "groups": [group(slept), group(dined)]}) == {"C"}


def test_ni_archive_ni_anonyme_ni_passage_ni_mineur(book):
    rows = {name: book.someone(name) for name in ("Reste", "Archive", "Enfant", "Majeur")}
    for customer in rows.values():
        book.slept(customer, 10)
    Customer.objects.filter(pk=rows["Archive"].pk).update(status="archive")
    birth = criteria.months_before(book.today, 18 * 12)
    Customer.objects.filter(pk=rows["Enfant"].pk).update(birth_date=birth + DAY)
    Customer.objects.filter(pk=rows["Majeur"].pk).update(birth_date=birth)
    passing = book.someone("Passage")
    book.slept(passing, 10)
    Customer.objects.filter(pk=passing.pk).update(walk_in_establishment=book.pk)
    assert who(book, rule(crit("stays", "at_least", 1))) == {"Reste", "Majeur"}


# Règle fermée.


@pytest.mark.parametrize(
    "criterion", ["age", "gender", "nationality", "religion", "health", "watchlist", "1=1"]
)
def test_aucun_critere_sensible(book, criterion):
    with refused("CRITERE_INTERDIT"):
        who(book, rule(crit(criterion, "at_least", 1)))


def test_une_preference_reservee_au_client_ne_cible_personne(book):
    row = tastes.propose(family="restauration", label="Repas halal", client_only=True, user_id=None)
    tastes.review(row.code, approved=True, user_id=None)
    assert row.code not in criteria.choices((book.pk,))["preferences"]
    with refused("CRITERE_INTERDIT"):
        who(book, rule(crit("preference", choices=[row.code])))


@pytest.mark.parametrize(
    "wanted",
    [
        {"match": "all", "groups": []},
        rule(crit("stays", "at_least", 1), exclude=True),
        rule(),
        rule(*[crit("stays", "at_least", 1)] * 9),
        rule(crit("stays")),
        rule(crit("stays", "at_least", 0)),
        rule(crit("stays", "at_least", "1.5")),
        rule(crit("stays", "within", 1)),
        rule(crit("paid", "exactly", 1)),
        rule(crit("last_visit", "older", 9)),
        rule(crit("stays", "at_least", 1, months=999)),
        rule(crit("booking_source")),
        rule(crit("booking_source", choices=["autre"])),
        rule(crit("room_type", choices=["'; DROP TABLE crm_segment; --"])),
        rule(crit("company", choices=["x"])),
        rule(crit("city", choices=["Atlantide"])),
    ],
)
def test_une_regle_incomplete_est_refusee(book, wanted):
    with refused("REGLE_INVALIDE"):
        who(book, wanted)


# Vie d'un segment.


def test_un_segment_vit_et_garde_la_trace(book):
    one, two = book.someone("Un"), book.someone("Deux")
    book.slept(one, 10)
    row = segments.create(
        book.held,
        name=" Venus  une fois ",
        rule=rule(crit("stays", "at_least", 1)),
        establishment_id=book.pk,
    )
    assert (row.name, row.status, row.size) == ("Venus une fois", "brouillon", None)
    with refused("SEGMENT_INACTIF"):
        segments.recount(row.pk)
    row = segments.activate(book.held, row.pk)
    assert (row.size, names(row)) == (1, {"Un"})
    with refused("SEGMENT_ACTIF"):
        segments.discard(book.held, row.pk)
    book.slept(two, 5)
    CustomerFact.objects.filter(profile__customer=one).delete()
    measures.refresh({(CustomerProfile.objects.get(customer=one).pk, book.pk)})
    assert tasks.follow_segments() == 1
    row.refresh_from_db()
    assert (row.size, names(row)) == (1, {"Deux"})
    # Rejoué, le calcul ne change rien.
    before = list(SegmentMember.objects.order_by("pk").values("pk", "entered_at", "left_at"))
    segments.recount(row.pk)
    assert before == list(
        SegmentMember.objects.order_by("pk").values("pk", "entered_at", "left_at")
    )
    SegmentMember.objects.filter(customer=one).update(
        entered_at=timezone.now() - datetime.timedelta(days=60)
    )
    (line,) = segments.listing(book.held)
    assert (line.entered, line.left, line.frozen) == (1, 1, 0)
    row = segments.update(
        book.held,
        row.pk,
        name="Dîneurs",
        rule=rule(crit("visits", "at_least", 1)),
        expected_version=row.version,
    )
    assert (row.rule_version, row.size) == (2, 0)
    segments.archive(book.held, row.pk)
    assert not segments.listing(book.held).exists()
    assert segments.listing(book.held, status="archive").count() == 1
    with refused("SEGMENT_INACTIF"):
        segments.freeze(book.held, row.pk, name="x", user_id=None)
    actions = AuditLog.objects.filter(object_id=row.pk).values_list("action", flat=True)
    assert set(actions) == {f"segment.{a}" for a in ("create", "activate", "update", "archive")}


def test_l_analyse_d_impact_vient_avant(book):
    parameters.update("organisation", values={segments.ASSESSED: False})
    book.slept(book.someone("Un"), 5)
    wanted = rule(crit("stays", "at_least", 1))
    assert segments.preview(book.held, wanted, book.pk)["size"] == 1
    with refused("ANALYSE_IMPACT_ABSENTE"):
        live(book, wanted)


def test_deux_segments_ne_portent_pas_le_meme_nom(book):
    wanted = rule(crit("stays", "at_least", 1))
    row = live(book, wanted)
    with refused("NOM_EXISTANT"):
        live(book, wanted, name="habitués")
    segments.archive(book.held, row.pk)
    live(book, wanted)


def test_une_liste_figee_ne_bouge_plus(book):
    one, two = book.someone("Un"), book.someone("Deux")
    book.slept(one, 10)
    row = live(book, rule(crit("stays", "at_least", 1)))
    frozen = segments.freeze(book.held, row.pk, name="Invitation", user_id=None)
    book.slept(two, 5)
    segments.recount(row.pk)
    assert names(row) == {"Un", "Deux"}
    assert [e.customer_id for e in segments.members(row, frozen.pk)] == [one.pk]
    assert (frozen.size, frozen.rule) == (1, row.rule)


# Qui voit quoi (RG-SEG-03).


def second_hotel(book):
    place = Establishment.objects.create(
        organisation=book.tenant.organisation,
        legal_entity=book.tenant.entity,
        code="AUTRE",
        name="Autre hôtel",
        type=book.place.type,
        status="actif",
        timezone=book.place.timezone,
        main_currency="USD",
    )
    modules.activate(place.pk, "crm")
    return place


def test_le_groupe_ne_se_compte_qu_avec_le_droit_partout(book):
    other = second_hotel(book)
    guest = book.someone("Voyageur")
    book.slept(guest, 10)
    book.slept(guest, 40, place=other.pk)
    wanted = rule(crit("stays", "at_least", 2))
    assert live(book, wanted, name="Ici").size == 0
    everywhere = live(book, wanted, name="Partout", place=None)
    assert everywhere.size == 1
    member = book.person("max", "charge_marketing")
    given = RoleAssignment.objects.get(membership=member)
    roles.revoke_assignment(given.pk, actor=None)
    roles.assign(
        actor=None,
        membership_id=member.pk,
        role_id=given.role_id,
        scope="etablissements",
        establishment_ids=[book.pk],
    )
    held = rights.for_membership(member.pk)
    assert [row.name for row in segments.listing(held)] == ["Ici"]
    with refused("PORTEE_REFUSEE"):
        segments.preview(held, wanted, None)
    with refused("PORTEE_REFUSEE"):
        segments.archive(held, everywhere.pk)


def test_un_critere_de_montant_suit_le_droit_aux_montants(book):
    held = rights.for_membership(book.person("max", "charge_marketing").pk)
    wanted = rule(crit("paid", "at_least", 100))
    for n in range(5):
        book.paid(book.someone(f"C{n}"), 5, 100 + n)
    with refused("MONTANTS_REFUSES"):
        segments.preview(held, wanted, book.pk)
    row = live(book, wanted)
    assert row.uses_amounts and row.size == 5
    assert not segments.listing(held).exists()
    assert segments.total_paid(book.held, row)["amount"] == "510.00"
    codes = {shape["code"] for shape in segments.offered(held, book.pk)["criteria"]}
    assert not codes & {"paid", "average"}


# Pourquoi (6.3).


def test_la_presence_s_explique(book):
    guest = book.someone("Fidèle")
    for ago in (400, 300, 200, 100, 30):
        book.slept(guest, ago)
    row = live(book, segments.PROVIDED["regulars"])
    found = segments.why(row, guest)
    (reason,) = found["reasons"]
    assert (reason["count"], reason["on"]) == (5, book.today - 30 * DAY)
    assert [s.name for s in segments.of_customer(book.held, guest)] == ["Habitués"]
    assert segments.why(row, book.someone("Inconnu"))["reasons"] == []


def test_seuls_les_criteres_remplis_s_expliquent(book):
    guest = book.someone("Dîneur")
    book.dined(guest, 3)
    book.paid(guest, 3, 38)
    wanted = {
        "match": "any",
        "groups": [
            group(crit("stays", "at_least", 1), crit("visits", "at_least", 1), match="any"),
            group(crit("paid", "at_least", 30)),
            group(crit("stays", "at_least", 9)),
            group(crit("stays", "at_least", 8), exclude=True),
        ],
    }
    reasons = segments.why(live(book, wanted), guest)["reasons"]
    assert [r["rule"]["criterion"] for r in reasons] == ["visits", "paid"]
    assert (reasons[0]["count"], reasons[1]["amount"]) == (1, "38.00")


@pytest.mark.parametrize("code", list(criteria.CRITERIA))
def test_chaque_critere_sait_s_expliquer(book, code):
    guest = book.someone("Tous")
    book.slept(guest, 10)
    profile = CustomerProfile.objects.get(customer=guest)
    known = criteria.CRITERIA[code]
    row = {"criterion": code, "op": "at_least", "value": 1}
    if known.since:
        row |= {"op": "older", "unit": "days"}
    if known.choices:
        row["choices"] = ["1"] if known.choices == "days" else ["fr"]
        if known.choices in ("companies", "campaigns"):
            row["choices"] = [str(guest.pk)]
    scope = criteria.Scope((book.pk,), book.today)
    assert isinstance(known.proof(scope, criteria.values(row), profile), dict)
    criteria.population(scope).filter(known.where(scope, criteria.values(row))).count()


# Petits nombres et export (RG-SEG-04, RG-SEG-06).


def crowd(book, size, agreed):
    found = []
    for n in range(size):
        mail = f"client{n}@example.test"
        guest = book.customer(f"Client{n}", values=(mail, f"+24381000010{n}"))
        book.slept(guest, 5)
        if n < agreed:
            book.yes(guest, mail)
        found.append(guest)
    return found


def read_sheet(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return archive.read("xl/worksheets/sheet1.xml").decode()


def test_l_export_ne_sort_que_les_contacts_avec_accord(book):
    book.text()
    guests = crowd(book, 5, 2)
    row = live(book, rule(crit("stays", "at_least", 1)))
    with refused("PORTEE_REFUSEE"):  # Aucun rôle modèle n'exporte : une personne désignée.
        segments.export(book.held, row.pk, reason="Invitation", purpose="offres", place=book.place)

    def out(**more):
        asked = {"reason": "Invitation", "purpose": "offres", "place": book.place, **more}
        return segments.export(book.rights, row.pk, **asked)

    with refused("MOTIF_OBLIGATOIRE"):
        out(reason=" ")
    with refused("ACCORD_ABSENT"):
        out(purpose="satisfaction")
    sheet = read_sheet(out()[1])
    assert "client0@" in sheet and "client1@" in sheet
    assert "client2@" not in sheet and "+243" not in sheet and "Client2" not in sheet
    frozen = segments.freeze(book.held, row.pk, name="Vœux", user_id=None)
    consents.withdraw(guests[0].pk, establishment_id=book.pk, method="reception")
    assert "client0@" not in read_sheet(out(list_id=frozen.pk)[1])
    trace = AuditLog.objects.filter(action="segment.export").latest("created_at")
    assert (trace.after["reason"], trace.after["people"]) == ("Invitation", 1)
    assert "client" not in json.dumps(trace.after)
    assert Notification.objects.filter(kind="segment.exported").exists()


def test_moins_de_cinq_personnes_ne_s_exportent_pas(book):
    book.text()
    crowd(book, 4, 4)
    row = live(book, rule(crit("stays", "at_least", 1)))
    assert segments.total_paid(book.rights, row) is None
    assert segments.preview(book.rights, row.rule, book.pk)["paid"] is None
    with refused("SEGMENT_TROP_PETIT"):
        segments.export(book.rights, row.pk, reason="x", purpose="offres", place=book.place)


# Fusion et anonymisation.


def test_fusion_et_anonymisation(book):
    keep, drop, last = map(book.someone, ("Garde", "Double", "Seul"))
    for customer in (keep, drop, last):
        book.slept(customer, 5)
    row = live(book, rule(crit("stays", "at_least", 1)))
    segments.freeze(book.held, row.pk, name="Liste", user_id=None)
    customers.merge(keep.pk, drop.pk)
    row.refresh_from_db()
    assert (row.size, names(row)) == (2, {"Garde", "Seul"})
    customers.anonymise(last.pk)
    row.refresh_from_db()
    assert (row.size, names(row)) == (1, {"Garde"})
    assert segments.members(row, row.lists.get().pk).count() == 1
    assert not SegmentMember.objects.filter(customer=last).exists()
    assert not CustomerPreference.objects.exists()
    segments.recount(row.pk)
    assert Segment.objects.get(pk=row.pk).size == 1


# Routes.


def test_le_parcours_par_les_routes(book, client):
    guests = crowd(book, 6, 0)
    client.force_login(book.head.user)

    def send(method, path, status=200, **body):
        found = getattr(client, method)(
            f"{API}/{path}", body, content_type="application/json", headers=book.headers
        )
        assert found.status_code == status, found.content
        return found.json() if found.content else None

    def get(path, status=200):
        found = client.get(f"{API}/{path}", headers=book.headers)
        assert found.status_code == status, found.content
        return found.json()

    options = get("segments/options")
    assert len(options["provided"]) == 7 and options["assessed"] and not options["group"]
    wanted = rule(crit("stays"))
    wanted["groups"][0]["criteria"] = [{"criterion": "stays", "op": "at_least", "value": "1"}]
    seen = send("post", "segments/preview", rule=wanted)
    assert (seen["size"], len(seen["examples"])) == (6, 5)
    row = send("post", "segments", 201, name="Venus", rule=wanted)
    path = f"segments/{row['id']}"
    assert row["rule"]["groups"][0]["criteria"][0]["value"] == "1"
    assert (row["may_edit"], row["may_export"], row["may_see_people"]) == (True, False, True)
    row = send("post", f"{path}/activate")
    assert (row["size"], row["paid"]["amount"]) == (6, "0.00")
    row = send("post", f"{path}/freeze", 201, name="Liste")
    assert row["frozen_lists"][0]["author"] == "carla T"
    assert get(f"{path}/members")["count"] == 6
    assert get(f"{path}/members?list={row['frozen_lists'][0]['id']}")["count"] == 6
    assert get(f"profiles?segment={row['id']}")["count"] == 6
    assert get(f"profiles/{guests[0].pk}/segments") == [{"id": row["id"], "name": "Venus"}]
    assert get(f"{path}/members/{guests[0].pk}")["reasons"][0]["count"] == 1
    send("put", path, 409, name="Venus", rule=wanted, version=1)
    row = send("put", path, name="Déjà venus", rule=wanted, version=row["version"])
    assert (row["rule_version"], row["name"]) == (1, "Déjà venus")
    refusal = send(
        "post", "segments/preview", 409, rule=rule({"criterion": "religion", "choices": ["x"]})
    )
    assert "CRITERE_INTERDIT" in json.dumps(refusal)
    send("post", f"{path}/export", 403, reason="x", purpose="offres")
    send("post", f"{path}/refresh")
    send("post", f"{path}/archive")
    assert get("segments")["count"] == 0
    draft = send("post", "segments", 201, name="Essai", rule=wanted)
    send("delete", f"segments/{draft['id']}", 204)
    get(f"segments/{draft['id']}", 404)


def test_la_reception_ne_lit_pas_les_segments(book, client):
    client.force_login(book.desk.user)
    assert client.get(f"{API}/segments", headers=book.headers).status_code == 403

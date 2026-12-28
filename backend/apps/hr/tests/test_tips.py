"""Pourboires : exemple de 7.4, arrondi, une seule fois, règle du jour, paie (RG-POU)."""

import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import modules, rights
from apps.hr.models import PayrollItem, TipLine, TipPool, TipShare
from apps.hr.services import accounts, lists, payroll, tips

from .conftest import acting
from .test_clock import DAY, MONDAY, Desk
from .test_employees import refused
from .test_hours import profile  # noqa: F401 (fixture)
from .test_payroll import JUNE, Pay
from .test_planning import sign

pytestmark = pytest.mark.django_db
D = Decimal
SUNDAY = MONDAY + 6 * DAY
BAR = "00000000-0000-0000-0000-0000000000b1"


class Till:
    """Un point de vente dont les encaissements sont donnés par l'essai."""

    def __init__(self, site):
        self.site, self.rows, self.gone = site, [], set()

    def tip(self, amount, member, day=MONDAY, currency="USD"):
        import uuid

        from apps.pos.services.staffing import Tip

        name = f"{member.user.first_name} T"
        row = Tip(uuid.uuid4(), day, member.user_id, name, currency, D(amount))
        self.rows.append(row)
        return row

    def give_back(self, row):
        self.gone.add(row.payment_id)

    def tips(self, establishment_id, *, outlet_id=None, first=None, last=None):
        return [
            r
            for r in self.rows
            if r.payment_id not in self.gone
            and (first is None or r.day >= first)
            and (last is None or r.day <= last)
        ]


@pytest.fixture
def desk(site):
    return Pay(site)


@pytest.fixture
def till(site, monkeypatch):
    import uuid
    from types import SimpleNamespace

    from apps.pos.services import staffing

    modules.subscribe("pos", starts_on=datetime.date(2020, 1, 1))
    modules.activate(site.pk, "pos")
    found = Till(site)
    outlet = SimpleNamespace(pk=uuid.UUID(BAR), name="Bar")
    monkeypatch.setattr(staffing, "outlets", lambda place: [outlet])
    monkeypatch.setattr(staffing, "tips", found.tips)
    monkeypatch.setattr(staffing, "taken_back", lambda ids: found.gone & set(ids))
    return found


def work(desk, who, count, day=MONDAY):
    """Autant de journées de huit heures, puis le reste, validées."""
    while count > 0:
        length = min(8, count)
        desk.shift("08:00", f"{8 + length:02}:00", day, who=who)
        desk.punch("a08:00", f"d{8 + length:02}:00", day=day, who=who)
        desk.validate(day=day, who=who, by="head" if hasattr(desk.site, "head") else "chief")
        count, day = count - length, day + DAY


def share(desk, method="heures", weights=(), valid_from=JUNE, outlet=None, departments=None):
    return tips.add_rule(
        desk.site.pk,
        outlet_id=outlet,
        method=method,
        valid_from=valid_from,
        department_ids=departments or [desk.site.floors.pk],
        weights=[{"position_id": p.pk, "weight": D(w)} for p, w in weights],
    )


def typed(desk, amount="300", first=MONDAY, last=SUNDAY, who=None, **values):
    lines = [{"day": first, "amount": D(amount), "employee_id": who and who.pk}]
    return tips.enter(
        desk.site.pk, label="Bar", currency="usd", starts_on=first, ends_on=last,
        **{"lines": lines, **values},
    )  # fmt: skip


def give(desk, pool, by="boss"):
    pool.refresh_from_db()
    member = getattr(desk.site, by)
    with acting(member):
        held = rights.for_membership(member.pk)
        return tips.distribute(held, desk.site.pk, pool.pk, expected_version=pool.version)


def amounts(pool) -> dict:
    return {s.employee.first_name: s.amount for s in pool.shares.select_related("employee")}


def test_the_example_of_the_specifications(desk, site):
    """7.4 : 40, 32, 40 et 35 heures ; coefficients 1, 1, 0,5 et 0,8."""
    commis, barman = (lists.create_position(name=n) for n in ("Commis", "Barman"))
    people = {
        "Ana": (40, site.maid),
        "Bob": (32, site.maid),
        "Cam": (40, commis),
        "Dan": (35, barman),
    }
    for name, (hours, position) in people.items():
        work(desk, site.hire(name, "Essai", position=position), hours)
    share(desk, "heures_ponderees", [(site.maid, 1), (commis, "0.5"), (barman, "0.8")])
    pool = typed(desk)
    assert amounts(pool) == {"Ana": 100, "Bob": 80, "Cam": 50, "Dan": 70}
    assert sum(s.parts for s in pool.shares.all()) == 120


def test_an_equal_share_adds_up_exactly(desk, site):
    for name in ("Ana", "Bob", "Cam"):
        work(desk, site.hire(name, "Essai"), 8)
    share(desk)
    pool = typed(desk, "100")
    assert sorted(amounts(pool).values()) == [D("33.33"), D("33.33"), D("33.34")]
    assert tips.split(D(100), {"a": D(1), "b": D(5)}, "USD") == {"a": D("16.67"), "b": D("83.33")}
    # 0,05 en six : l'arrondi dépasse, la plus grande part l'absorbe.
    parts = tips.split(D("0.05"), {n: D(1) for n in "abcdef"}, "USD")
    assert sum(parts.values()) == D("0.05") and min(parts.values()) >= 0


def test_without_a_rule_everyone_keeps_their_own(desk, site, till):
    accounts.link(desk.paul.pk, expected_version=1, membership_id=site.head.pk)
    till.tip("12.50", desk.member)
    till.tip("7.50", desk.member, MONDAY + DAY)
    till.tip(4, site.head)
    till.tip(900, desk.member, currency="CDF")
    asked = {(p["outlet"], p["currency"]): p["amount"] for p in tips.pending(site.pk)}
    assert asked == {("Bar", "USD"): 24, ("Bar", "CDF"): 900}
    pool = compute(desk)
    assert amounts(pool) == {"Marie": 20, "Paul": 4}
    assert [p["currency"] for p in tips.pending(site.pk)] == ["CDF"]
    refused("POURBOIRE_ABSENT", compute, desk)  # RG-POU-02
    give(desk, pool)
    event = DomainEvent.objects.get(kind="hr.tips_distributed")
    assert (event.payload["amount"], "Marie" in str(event.payload)) == ("24.00", False)
    assert Notification.objects.filter(kind="employee.tips_shared").count() == 2


def compute(desk, first=MONDAY, last=SUNDAY, currency="USD"):
    import uuid

    return tips.compute(
        desk.site.pk,
        outlet_id=uuid.UUID(BAR),
        currency=currency,
        starts_on=first,
        ends_on=last,
    )


def test_a_server_without_a_file_is_named(desk, site, till):
    till.tip(5, site.boss)
    with pytest.raises(Exception, match="dora T"):
        compute(desk)
    assert not TipPool.objects.exists()
    share(desk, outlet=_bar())
    work(desk, desk.marie, 8)
    assert amounts(compute(desk)) == {"Marie": 5}  # Partagé selon les heures : peu importe qui.


def _bar():
    import uuid

    return uuid.UUID(BAR)


def test_what_a_customer_took_back_is_deducted_next_time(desk, till):
    first = till.tip(10, desk.member)
    give(desk, compute(desk))
    till.give_back(first)
    small = till.tip(8, desk.member, SUNDAY + DAY)
    week = {"first": SUNDAY + DAY, "last": SUNDAY + 7 * DAY}
    pool = compute(desk, **week)
    assert pool.amount == 8  # Trop petit pour le déduire : la reprise attend encore.
    tips.discard(desk.site.pk, pool.pk, expected_version=pool.version)
    till.tip(20, desk.member, SUNDAY + 2 * DAY)
    pool = compute(desk, **week)
    assert (pool.amount, amounts(pool)) == (18, {"Marie": 18})
    back = pool.lines.get(amount__lt=0)
    assert (back.amount, back.payment_ref) == (-10, first.payment_id)
    # Repris entre le calcul et la confirmation : il faut recalculer.
    till.give_back(small)
    refused("CALCUL_PERIME", give, desk, pool)
    pool = tips.recompute(desk.site.pk, pool.pk, expected_version=pool.version)
    assert pool.amount == 10
    give(desk, pool)
    till.tip(50, desk.member, SUNDAY + 8 * DAY)
    third = compute(desk, SUNDAY + 8 * DAY, SUNDAY + 8 * DAY)
    assert third.amount == 50  # Déduit une seule fois.


def test_the_rule_of_the_day_applies(desk, site):
    """RG-POU-03 : une règle qui change en cours de semaine partage chaque jour selon la sienne."""
    work(desk, desk.marie, 16)
    work(desk, desk.paul, 8, MONDAY + 3 * DAY)
    share(desk, valid_from=MONDAY + 3 * DAY)
    lines = [
        {"day": MONDAY, "amount": D(30), "employee_id": desk.marie.pk},
        {"day": MONDAY + 3 * DAY, "amount": D(40)},
    ]
    pool = typed(desk, lines=lines)
    assert tips.methods(pool) == ["individuelle", "heures"]
    assert amounts(pool) == {"Marie": 30, "Paul": 40}
    refused("REGLE_DEJA_APPLIQUEE", share, desk, valid_from=SUNDAY)
    share(desk, valid_from=SUNDAY + DAY)
    refused("REGLE_EXISTANTE", share, desk, valid_from=SUNDAY + DAY)


def test_only_validated_hours_count(desk, site):
    share(desk)
    refused("HEURES_ABSENTES", typed, desk)
    work(desk, desk.marie, 8)
    pool = typed(desk, "50")
    desk.shift("08:00", "12:00", MONDAY + DAY, who=desk.paul)
    desk.punch("a08:00", "d12:00", day=MONDAY + DAY, who=desk.paul)
    assert tips.waiting(pool) == 1
    refused("FEUILLE_NON_VALIDEE", give, desk, pool)
    desk.validate(day=MONDAY + DAY, who=desk.paul)
    refused("CALCUL_PERIME", give, desk, pool)
    pool = tips.recompute(site.pk, pool.pk, expected_version=1)
    assert sum(amounts(pool).values()) == 50 and len(amounts(pool)) == 2


def test_a_position_without_coefficient_stops_the_sharing(desk, site):
    share(desk, "heures_ponderees", [(site.cook, 1)])
    work(desk, desk.marie, 8)
    refused("COEFFICIENT_ABSENT", typed, desk)


def test_nobody_confirms_their_own_share(desk, site):
    accounts.link(desk.paul.pk, expected_version=1, membership_id=site.boss.pk)
    pool = typed(desk, "20", who=desk.paul)
    refused("AUTO_VALIDATION_INTERDITE", give, desk, pool)
    done = give(desk, pool, by="head")
    assert done.status == "repartie"
    refused("REPARTITION_FIGEE", give, desk, pool, by="head")
    refused("REPARTITION_FIGEE", tips.discard, site.pk, pool.pk, expected_version=done.version)
    trace = AuditLog.objects.filter(action="tip_pool.distribute").get()
    assert "Paul" not in str(trace.after)


def test_a_distribution_is_frozen_by_the_base(desk):
    pool = typed(desk, "20", who=desk.marie)
    give(desk, pool)
    row = pool.shares.get()
    for act in (
        lambda: TipShare.objects.filter(pk=row.pk).update(amount=1),
        lambda: TipShare.objects.filter(pk=row.pk).delete(),
        lambda: TipLine.objects.create(pool=pool, day=MONDAY, amount=1),
        lambda: TipPool.objects.filter(pk=pool.pk).update(amount=1),
        lambda: TipPool.objects.filter(pk=pool.pk).update(status="calculee"),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            act()


def test_one_payment_is_never_shared_twice(desk, till):
    row = till.tip(5, desk.member)
    pool = compute(desk)
    with pytest.raises(IntegrityError), transaction.atomic():
        TipLine.objects.create(pool=pool, payment_ref=row.payment_id, day=MONDAY, amount=5)


def test_what_is_typed_is_checked(desk, site, elsewhere):
    stranger = site.hire("Nia", "Ailleurs", department=elsewhere)
    refused("MONTANT_INVALIDE", typed, desk, "0", who=desk.marie)
    refused("MONTANT_INVALIDE", typed, desk, "1.005", who=desk.marie)
    refused("ELEMENT_INCONNU", typed, desk, who=stranger)
    refused("SERVEUR_SANS_DOSSIER", typed, desk)
    today = tips.common.today()
    refused("PERIODE_EN_COURS", typed, desk, first=today, last=today, who=desk.marie)
    refused("PERIODE_INVALIDE", typed, desk, first=SUNDAY, last=MONDAY, who=desk.marie)


def test_the_share_goes_to_payroll_once(desk, profile):  # noqa: F811
    sign(desk.site, desk.marie, signed_on=datetime.date(2026, 1, 1))
    pool = typed(desk, "20", who=desk.marie)
    period = desk.start()

    def sent(content):
        return [
            (i.element, i.value, i.currency) for i in content.items if i.source == "repartition"
        ]

    assert sent(payroll.content(period)) == []  # Calculé seulement : rien ne part.
    give(desk, pool)
    assert sent(payroll.content(period)) == [("pourboires", 20, "USD")]
    desk.close(period)
    item = PayrollItem.objects.get(source="repartition")
    assert (item.employee_id, item.source_ref) == (desk.marie.pk, pool.shares.get().pk)
    # Répartis après la clôture, les pourboires de juin passent en régularisation.
    give(desk, typed(desk, "15", who=desk.marie))
    july = desk.start(ends_on=datetime.date(2026, 7, 31), starts_on=None)
    (late,) = [i for i in payroll.content(july).items if i.source == "repartition"]
    assert (late.value, late.fact_period.pk) == (15, period.pk)


def test_through_the_api(desk, site, api):
    body = {
        "outlet_id": None, "method": "heures_ponderees", "valid_from": "2026-06-01",
        "department_ids": [str(site.floors.pk)],
        "weights": [{"position_id": str(site.maid.pk), "weight": "1"}],
    }  # fmt: skip
    api(site.chief, "post", "tip-rules", body, 403)
    api(site.boss, "post", "tip-rules", body, 204)
    work(desk, desk.marie, 8)
    made = api(
        site.head, "post", "tip-pools",
        {
            "label": "Bar", "currency": "USD", "starts_on": str(MONDAY), "ends_on": str(SUNDAY),
            "lines": [{"day": str(MONDAY), "amount": "10.00"}],
        },
        201,
    )  # fmt: skip
    assert [(s["employee"], s["amount"]) for s in made["shares"]] == [("Marie Ilunga", "10.00")]
    assert (made["manual"], made["waiting"], made["methods"]) == (True, 0, ["heures_ponderees"])
    path = f"tip-pools/{made['id']}"
    assert api(site.boss, "get", f"{path}/document")["Content-Type"] == "application/pdf"
    api(site.boss, "post", f"{path}/distribute", {"version": 9}, 409)
    api(site.boss, "post", f"{path}/distribute", {"version": 1})
    desk_view = api(site.boss, "get", "tip-pools")
    assert [p["status"] for p in desk_view["pools"]] == ["repartie"]
    assert desk_view["rules"][0]["weights"][0]["weight"] == "1.00"
    own = api(desk.member, "get", "me")["employee"]["tips"]
    assert [(t["outlet"], t["amount"], t["minutes"]) for t in own] == [("Bar", "10.00", 480)]


def test_the_desk_stays_a_desk(site):
    assert isinstance(Pay(site), Desk)

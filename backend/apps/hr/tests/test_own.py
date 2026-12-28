"""« Mon espace » : ses propres données, sans rôle, et rien d'autre (10.1)."""

import pytest

from apps.core.models import AuditLog, User
from apps.hr.services import accounts, common, papers, planning, private, publishing

from .test_contracts import tells_pay
from .test_planning import DAY, Board, sign

pytestmark = pytest.mark.django_db
PATHS = ("me", "me/week", "me/private")


@pytest.fixture
def mine(site, client):
    """Maria a un compte sans aucun rôle : elle ne voit aucun établissement."""
    week = planning.monday(common.today()) + 14 * DAY
    desk = Board(site, week)
    member = accounts_without_role("maria")
    accounts.link(desk.maria.pk, expected_version=1, membership_id=member.pk)
    desk.member = member

    def call(method, path, status=200, who=member):
        client.force_login(User.objects.get(pk=who.user_id))
        response = getattr(client, method)(
            f"/api/v1/hr/{path}",
            headers={"X-Organisation-Id": str(site.tenant.organisation.pk)},
        )
        assert response.status_code == status, response.content
        return response.json() if "json" in response.get("Content-Type", "") else response

    desk.call = call
    return desk


def accounts_without_role(name):
    from apps.core.models import Membership
    from apps.core.services import accounts as core

    from .conftest import acting

    member, _ = core.create_local_account(username=name, first_name=name, last_name="T")
    Membership.objects.filter(pk=member.pk).update(status="active")
    member.refresh_from_db()
    with acting(member):
        User.objects.filter(pk=member.user_id).update(must_change_password=False)
    return member


def test_drafts_stay_hidden_until_published(mine):
    schedule = mine.draft()
    mine.put(schedule)
    mine.put(schedule, day=1, who=None)
    assert mine.call("get", "me")["employee"]["coming"] == []
    week = f"me/week?week={mine.week}"
    assert mine.call("get", week)["shifts"] == mine.call("get", week)["teams"] == []
    mine.publish(schedule)
    seen = mine.call("get", "me")["employee"]
    assert [(s["starts"], s["department"]) for s in seen["coming"]] == [("07:00", "Étages")]
    shown = mine.call("get", week)
    assert [p["name"] for p in shown["teams"][0]["people"]] == ["Maria Ilunga"]
    assert set(shown["teams"][0]["people"][0]["shifts"][0]) == {"day", "starts", "ends", "letter"}


def test_a_late_change_is_confirmed_once(mine):
    tomorrow = common.today() + DAY
    schedule = mine.draft(week=planning.monday(tomorrow))
    mine.put(schedule, day=tomorrow.weekday(), starts=20, ends=23)
    mine.publish(schedule)
    # Une seconde version tardive ne demande pas deux confirmations.
    again = mine.draft(week=schedule.week)
    planning.remove(mine.rights, again.shifts.get().pk)
    mine.put(again, day=tomorrow.weekday(), starts=19, ends=23)
    mine.publish(again)
    assert publishing.unseen(mine.site.floors, schedule.week).count() == 1
    waiting = mine.call("get", "me")["employee"]["to_confirm"]
    assert [n["department"] for n in waiting] == ["Étages"]
    mine.call("post", f"me/notices/{waiting[0]['id']}/seen", 204)
    assert mine.call("get", "me")["employee"]["to_confirm"] == []
    assert not publishing.unseen(mine.site.floors, schedule.week).exists()


def test_each_person_reads_only_the_own_file(mine, site):
    private.write(mine.maria.pk, expected_version=0, address="Rue 5")
    pay = {"amount": 450, "currency": "usd", "frequency": "mois"}
    terms = sign(site, mine.maria, salary=pay).versions.get()
    theirs = sign(site, mine.paul, salary=pay).versions.get()
    own = papers.add(mine.maria.pk, category="identite", name="Carte", content=b"%PDF-1.4")
    other = papers.add(mine.paul.pk, category="diplome", name="Diplôme", content=b"%PDF-1.4")
    seen = mine.call("get", "me")["employee"]
    assert [d["name"] for d in seen["documents"]] == ["Carte"]
    assert [v["id"] for v in seen["contracts"][0]["versions"]] == [str(terms.pk)]
    assert not tells_pay(seen) and "Rue 5" not in str(seen)
    assert mine.call("get", "me/private")["address"] == "Rue 5"
    assert mine.call("post", f"me/terms/{terms.pk}/salary")["salary"]["amount"] == "450.00"
    assert mine.call("get", f"me/documents/{own.pk}").content.startswith(b"%PDF")
    mine.call("get", f"me/terms/{terms.pk}/file", 204)
    mine.call("post", f"me/terms/{theirs.pk}/salary", 404)
    mine.call("get", f"me/terms/{theirs.pk}/file", 404)
    mine.call("get", f"me/documents/{other.pk}", 404)
    logged = AuditLog.objects.filter(action="employment_contract.view_salary")
    assert logged.count() == 1 and logged.get().actor_id == mine.member.user_id


def test_an_account_without_a_file_sees_nothing(mine, site):
    assert mine.call("get", "me", who=site.boss) == {"employee": None}
    assert mine.call("get", "me/week", who=site.boss)["shifts"] == []
    mine.call("get", "me/private", 204, who=site.boss)


def test_the_menu_shows_the_space_to_employees_only(mine, site, client):
    def routes(member):
        client.force_login(User.objects.get(pk=member.user_id))
        reply = client.get(
            "/api/v1/me/context",
            headers={"X-Organisation-Id": str(site.tenant.organisation.pk)},
        ).json()
        return [item["route"] for group in reply["menus"] for item in group["items"]]

    assert routes(mine.member) == ["/mon-espace"]
    assert "/mon-espace" not in routes(site.boss)


def test_the_space_closes_with_the_module(mine, site):
    from apps.core.services import modules

    modules.read_only(site.pk, "hr")
    mine.call("get", "me")
    modules.deactivate(site.pk, "hr")
    for path in PATHS:
        assert mine.call("get", path, 403)["code"] == "MODULE_INACTIF"

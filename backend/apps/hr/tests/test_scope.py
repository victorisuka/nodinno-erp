"""Qui voit quoi : équipe d'un chef, établissement, organisation, support (10.2, 10.3)."""

import datetime

import pytest

from apps.core import tenant
from apps.core.models import SupportAccess
from apps.core.services import rights
from apps.hr.services import accounts, assignments, common, lists

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


@pytest.fixture
def team(site):
    """La cheffe dirige les étages ; un cuisinier n'est pas de son équipe."""
    site.maria = site.hire("Maria", "Ilunga", phone="0812345678")
    site.paul = site.hire("Paul", "Kabila", site.kitchen, site.cook)
    head = site.hire("Chloé", "Mbuyi")
    accounts.link(head.pk, expected_version=1, membership_id=site.chief.pk)
    lists.update_department(site.floors.pk, expected_version=1, name="Étages", manager_id=head.pk)
    return site


def names(api, member, query=""):
    return {row["first_name"] for row in api(member, "get", f"employees{query}")["results"]}


def test_a_chief_sees_only_the_team_even_by_the_api(team, api):
    assert names(api, team.chief) == {"Maria", "Chloé"}
    assert names(api, team.chief, f"?department={team.kitchen.pk}") == set()
    assert api(team.chief, "get", f"employees/{team.paul.pk}", status=404)["code"] == "INTROUVABLE"
    api(team.chief, "get", f"employees/{team.paul.pk}/photo", status=404)
    seen = api(team.chief, "get", f"employees/{team.maria.pk}")
    assert (seen["phone"], seen["whole"], seen["account"]) == ("+243812345678", False, None)
    options = api(team.chief, "get", "options")
    assert [row["name"] for row in options["departments"]] == ["Étages"]
    # Ni données privées, ni compte de paiement, ni écriture.
    path = f"employees/{team.maria.pk}"
    api(team.chief, "get", f"{path}/private", status=403)
    api(team.chief, "get", f"{path}/bank-accounts", status=403)
    api(team.chief, "patch", path, {"version": 1}, status=403)
    api(team.chief, "get", "accounts", status=403)
    api(team.chief, "get", "departments", status=403)


def test_a_chief_loses_who_leaves_and_reads_only_the_own_services(team, api):
    assignments.add(
        team.maria,
        team.rights,
        department_id=team.kitchen.pk,
        position_id=team.cook.pk,
        starts_on=common.today() + DAY,
    )
    rows = api(team.chief, "get", f"employees/{team.maria.pk}")["assignments"]
    assert [row["department"] for row in rows] == ["Étages"]
    assert len(api(team.head, "get", f"employees/{team.maria.pk}")["assignments"]) == 2
    row = team.maria.assignments.get(department=team.floors)
    type(row).objects.filter(pk=row.pk).update(ends_on=common.today() - DAY)
    assert names(api, team.chief) == {"Chloé"}


def test_without_a_service_a_chief_sees_nobody(site, api):
    site.hire()
    assert names(api, site.chief) == set()
    assert names(api, site.head) == {"Marie"}


def test_an_establishment_reads_its_own_people(team, elsewhere, api):
    abroad = team.hire("Zoé", "Tshala", elsewhere)
    local = team.person("lea", "responsable_rh", [team.pk])
    assert "Zoé" in names(api, team.head)  # Toute l'organisation.
    assert names(api, team.head, f"?place={elsewhere.establishment_id}") == {"Zoé"}
    assert names(api, local) == {"Maria", "Paul", "Chloé"}
    api(local, "get", f"employees/{abroad.pk}", status=404)
    api(local, "get", f"employees/{abroad.pk}/private", status=404)
    body = {
        "department_id": str(elsewhere.pk),
        "position_id": str(team.maid.pk),
        "starts_on": str(common.today()),
    }
    refused = api(local, "post", f"employees/{team.paul.pk}/assignments", body, 409)
    assert refused["code"] == "ELEMENT_INCONNU"
    # Paul part dans l'autre hôtel : son dossier le suit.
    assignments.add(team.paul, team.rights, **{**body, "starts_on": common.today()})
    row = team.paul.assignments.get(ends_on__isnull=False)
    assert "Paul" not in names(api, local)
    api(local, "patch", f"assignments/{row.pk}", {"version": 2}, status=404)
    # Partie sans autre travail : le dernier établissement garde le dossier.
    team.maria.assignments.update(ends_on=common.today() - DAY)
    assert "Maria" in names(api, local)


def test_search_by_words_number_and_phone(team, api):
    for query in ("ilunga MAR", "S00001", "812345", "+243 812"):
        assert names(api, team.head, f"?q={query.replace('+', '%2B')}") == {"Maria"}, query
    assert names(api, team.head, "?q=inconnue") == set()
    assert names(api, team.head, f"?position={team.cook.pk}") == {"Paul"}
    assert names(api, team.head, "?status=archive") == set()


def test_support_never_reads_sensitive_data(team, api):
    access = SupportAccess(level="ecriture", granted_at=None, ends_at=None)
    given = rights.for_support(access)
    assert given.has("employee.view_private", team.pk)  # Le CORE donne tout au support…

    paths = [
        ("get", f"employees/{team.maria.pk}/private", None),
        ("put", f"employees/{team.maria.pk}/private", {"version": 0}),
        ("get", f"employees/{team.maria.pk}/bank-accounts", None),
        ("post", f"employees/{team.maria.pk}/bank-accounts", {}),
        ("get", "bank-accounts/pending", None),
    ]
    with pytest.MonkeyPatch.context() as patch:
        real = tenant.TenantAPIView.initial

        def initial(self, request, *args, **kwargs):
            real(self, request, *args, **kwargs)
            self.support, self.rights = access, given

        patch.setattr(tenant.TenantAPIView, "initial", initial)
        assert names(api, team.head) == {"Maria", "Paul", "Chloé"}
        for method, path, body in paths:
            # … sauf ici : la route s'arrête avant de lire (10.3).
            user = team.boss if "pending" in path else team.head
            api(user, method, path, body, status=403)

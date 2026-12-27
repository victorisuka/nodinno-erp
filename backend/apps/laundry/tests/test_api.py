"""Routes du linge : droits, comptage à l'aveugle, erreurs lisibles."""

from uuid import uuid4

import pytest

from apps.core.models import User
from apps.laundry.services import counts

pytestmark = pytest.mark.django_db


@pytest.fixture
def api(client, site):
    def call(member, method, path, body=None):
        client.force_login(User.objects.get(pk=member.user_id))
        extra = {} if body is None else {"data": body, "content_type": "application/json"}
        return getattr(client, method)(
            f"/api/v1/laundry/{path}",
            headers={
                "X-Organisation-Id": str(site.tenant.organisation.pk),
                "X-Establishment-Id": str(site.pk),
            },
            **extra,
        )

    return call


def test_keeper_moves_and_reads(api, site):
    linen = site.linen(replacement_cost="8")
    body = {
        "gesture_id": str(uuid4()),
        "to_place_id": str(site.clean.pk),
        "lines": [{"linen_type_id": str(linen.pk), "quantity": 5}],
    }
    response = api(site.keeper, "post", "movements", body)
    assert response.status_code == 201, response.content
    assert response.json()["types"][0]["total"] == 5
    row = api(site.keeper, "get", f"movements?place={site.clean.pk}").json()["results"][0]
    assert (row["kind"], row["reversible"], row["created_by"]) == ("entree", False, "lino T")
    seen = api(site.head, "get", "movements?kind=entree").json()["results"][0]
    assert seen["reversible"] is True
    path = f"movements/{row['id']}/reverse"
    refused = api(site.keeper, "post", path, {"reason": "Erreur"})
    assert refused.json()["code"] == "ACCORD_NECESSAIRE"
    assert api(site.head, "post", path, {"reason": "Erreur"}).status_code == 200
    body["lines"][0]["quantity"] = 0
    assert api(site.keeper, "post", "movements", body).status_code == 400


def test_keeper_does_not_decide_or_configure(api, site):
    linen = site.linen()
    site.move(linen, 5, site.clean)
    asked = api(
        site.keeper,
        "post",
        "discards",
        {
            "gesture_id": str(uuid4()),
            "linen_type_id": str(linen.pk),
            "place_id": str(site.clean.pk),
            "quantity": 2,
            "cause": "vol",
            "reason": "Disparus",
        },
    ).json()
    assert (asked["status"], asked["mine"]) == ("a_approuver", True)
    path = f"discards/{asked['id']}/approve"
    assert api(site.keeper, "post", path, {}).status_code == 403
    assert api(site.head, "post", path, {}).json()["decided_by"] == "gina T"
    assert api(site.head, "get", "discards?status=a_approuver").json()["count"] == 0
    for path in ("linen-types", "places"):
        assert api(site.keeper, "post", path, {}).status_code == 403


def test_counting_is_blind(api, site):
    linen = site.linen(replacement_cost="8")
    site.move(linen, 5, site.clean)
    sheet = api(site.keeper, "post", "counts", {"place_id": str(site.clean.pk)}).json()
    line = {"linen_type_id": str(linen.pk), "counted": 3}
    found = api(site.keeper, "put", f"counts/{sheet['id']}/lines", {"lines": [line]}).json()
    assert found["lines"][0]["expected"] is found["lines"][0]["gap"] is None
    assert found["took_part"] is True
    done = api(site.keeper, "post", f"counts/{sheet['id']}/submit", {}).json()["lines"][0]
    assert (done["expected"], done["gap"], done["needs_reason"]) == (5, -2, True)
    assert done["value"] == "-16.00"
    path = f"counts/{sheet['id']}/approve"
    assert api(site.keeper, "post", path, {"version": 2}).status_code == 403
    assert api(site.head, "post", path, {"version": 1}).status_code == 409
    assert api(site.head, "post", path, {"version": 2}).json()["code"] == "MOTIF_OBLIGATOIRE"


def test_types_and_options(api, site):
    admin = site.tenant.membership
    body = {
        "name": "Nappe",
        "replacement_cost": "20",
        "allotments": [{"target": "table", "units": 10, "quantity": 1}],
    }
    row = api(admin, "post", "linen-types", body).json()
    assert (row["need"], row["replacement_cost"]) == (30, "20.00")
    body = {**body, "version": 1, "size": "2 m", "allotments": []}
    row = api(admin, "put", f"linen-types/{row['id']}", body).json()
    assert (row["label"], row["need"]) == ("Nappe 2 m", None)
    path = f"linen-types/{row['id']}/archive"
    assert api(admin, "post", path, {"version": 2, "archived": True}).json()["status"] == "archive"
    assert api(admin, "get", "linen-types").json() == []
    assert len(api(admin, "get", "linen-types?archived=1").json()) == 1
    options = api(admin, "get", "options").json()
    assert (options["sets"], options["approval_pieces"]) == (3, 0)


def test_counts_list(api, site):
    counts.open_count(site.pk, place_id=site.dirty.pk)
    row = api(site.keeper, "get", "counts").json()["results"][0]
    assert (row["number"], row["place"], row["status"]) == (1, "Local de linge sale", "ouvert")

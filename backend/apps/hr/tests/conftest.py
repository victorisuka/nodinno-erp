"""Deux établissements avec les ressources humaines : une responsable RH, un directeur, un chef."""

import datetime
from contextlib import contextmanager

import pytest

from apps.core.context import current, switch_context, tenant_context
from apps.core.models import Membership, Role, User
from apps.core.services import accounts, establishments, modules, rights, roles
from apps.hr.services import employees, lists

START = datetime.date(2026, 1, 1)


@contextmanager
def acting(member):
    """Au nom de cette personne, puis comme avant."""
    before = current()
    switch_context(organisation_id=before.organisation_id, user_id=member.user_id)
    yield
    switch_context(organisation_id=before.organisation_id, user_id=before.user_id)


class Site:
    """Raccourcis d'un établissement d'essai."""

    def __init__(self, tenant):
        self.tenant, self.pk = tenant, tenant.establishment.pk
        self.rights = rights.for_membership(tenant.membership.pk)
        self.floors = lists.create_department(self.pk, name="Étages")
        self.kitchen = lists.create_department(self.pk, name="Cuisine")
        self.maid = lists.create_position(name="Femme de chambre")
        self.cook = lists.create_position(name="Cuisinier")

    def person(self, name, code, places=()):
        member, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
        Membership.objects.filter(pk=member.pk).update(status="active")
        roles.assign(
            actor=None,
            membership_id=member.pk,
            role_id=Role.objects.get(code=code).pk,
            scope="etablissements" if places else "organisation",
            establishment_ids=list(places),
        )
        member.refresh_from_db()
        with acting(member):
            User.objects.filter(pk=member.user_id).update(must_change_password=False)
        return member

    def hire(self, first="Marie", last="Ilunga", department=None, position=None, **values):
        return employees.create(
            self.rights,
            first_name=first,
            last_name=last,
            assignment={
                "department_id": (department or self.floors).pk,
                "position_id": (position or self.maid).pk,
                "starts_on": values.pop("starts_on", START),
                "ends_on": values.pop("ends_on", None),
            },
            **values,
        )


def open_site(tenant) -> Site:
    modules.subscribe("hr", starts_on=datetime.date(2020, 1, 1))
    modules.activate(tenant.establishment.pk, "hr")
    return Site(tenant)


@pytest.fixture
def site(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        found = open_site(tenant)
        found.head = found.person("rita", "responsable_rh")
        found.boss = found.person("dora", "directeur")
        found.chief = found.person("chloe", "chef_de_service")
        yield found


@pytest.fixture
def elsewhere(site):
    """Deuxième hôtel de la même organisation."""
    row = establishments.create(
        code="DEUX",
        name="Deuxième hôtel",
        address="Rue 1",
        legal_entity_id=site.tenant.entity.pk,
    )
    modules.activate(row.pk, "hr")
    establishments.activate(row.pk)
    return lists.create_department(row.pk, name="Étages")


@pytest.fixture
def api(client, site):
    def call(member, method, path, body=None, status=200, **extra):
        client.force_login(User.objects.get(pk=member.user_id))
        if body is not None:
            extra = {"data": body, "content_type": "application/json"}
        response = getattr(client, method)(
            f"/api/v1/hr/{path}",
            headers={
                "X-Organisation-Id": str(site.tenant.organisation.pk),
                "X-Establishment-Id": str(site.pk),
            },
            **extra,
        )
        assert response.status_code == status, response.content
        return response.json() if "json" in response.get("Content-Type", "") else response

    return call

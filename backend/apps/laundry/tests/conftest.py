"""Un établissement avec la blanchisserie, une gouvernante, une directrice et deux lingers."""

import datetime
from contextlib import contextmanager
from uuid import uuid4

import pytest

from apps.core.context import current, switch_context, tenant_context
from apps.core.models import Membership, Role, User
from apps.core.services import accounts, modules, parameters, roles
from apps.laundry.models import Place
from apps.laundry.services import movements, types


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
        found = {row.state: row for row in Place.objects.filter(establishment_id=self.pk)}
        self.clean, self.rooms, self.dirty = (
            found["propre"],
            found["en_service"],
            found["sale"],
        )
        self.washing, self.repair = found["en_lavage"], found["en_reparation"]
        self.places = list(found.values())

    def person(self, name, code):
        member, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
        Membership.objects.filter(pk=member.pk).update(status="active")
        roles.assign(
            actor=None,
            membership_id=member.pk,
            role_id=Role.objects.get(code=code).pk,
            scope="organisation",
            establishment_ids=[],
        )
        member.refresh_from_db()
        with acting(member):
            User.objects.filter(pk=member.user_id).update(must_change_password=False)
        return member

    def set(self, key, value):
        parameters.update(
            "etablissement", values={key: value}, establishment=self.tenant.establishment
        )

    def linen(self, name="Drap double", allotments=(), **values):
        return types.create(self.pk, name=name, allotments=list(allotments), **values)

    def move(self, linen, quantity, to, source=None, **values):
        values.setdefault("gesture_id", uuid4())
        return movements.move(
            self.pk,
            from_place_id=source.pk if source else None,
            to_place_id=to.pk,
            lines=[{"linen_type_id": linen.pk, "quantity": quantity}],
            **values,
        )[0]


@pytest.fixture
def site(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        modules.subscribe("laundry", starts_on=datetime.date(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "laundry")
        found = Site(tenant)
        found.head = found.person("gina", "gouvernante")
        found.boss = found.person("dora", "directeur")
        found.keeper = found.person("lino", "linger")
        found.other = found.person("lena", "linger")
        yield found

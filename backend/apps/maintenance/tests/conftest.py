"""Un établissement avec la maintenance, une responsable, deux techniciens et une réceptionniste."""

import datetime
from contextlib import contextmanager

import pytest

from apps.core.context import current, switch_context, tenant_context
from apps.core.models import Membership, Role, User
from apps.core.services import accounts, modules, roles
from apps.maintenance.models import Family
from apps.maintenance.services import equipment, locations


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
        self.families = {f.name: f for f in Family.objects.filter(establishment_id=self.pk)}

    def person(self, name, *codes):
        member, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
        Membership.objects.filter(pk=member.pk).update(status="active")
        for code in codes:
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

    def act(self, member):
        """La suite se fait au nom de cette personne."""
        switch_context(organisation_id=current().organisation_id, user_id=member.user_id)

    def place(self, name="Chaufferie", kind="local", parent=None):
        return locations.create(
            self.pk, name=name, kind=kind, parent_id=parent.pk if parent else None
        )

    def machine(self, name="Chaudière", place=None, **values):
        values.setdefault("family_id", self.families["Plomberie"].pk)
        if "parent_id" not in values:
            values["location_id"] = (place or self.boiler_room).pk
        return equipment.create(self.pk, name=name, **values)


@pytest.fixture
def site(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        modules.subscribe("maintenance", starts_on=datetime.date(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "maintenance")
        found = Site(tenant)
        found.boiler_room = found.place()
        found.head = found.person("rita", "responsable_technique")
        found.tech = found.person("theo", "technicien")
        found.other = found.person("tina", "technicien")
        found.desk = found.person("rose", "receptionniste")
        yield found

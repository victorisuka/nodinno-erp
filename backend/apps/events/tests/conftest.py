"""Un établissement avec deux salles A et B, la grande salle A+B, et une commerciale."""

import datetime
from contextlib import contextmanager

import pytest

from apps.core.context import current, switch_context, tenant_context
from apps.core.models import Membership, Role, User
from apps.core.services import accounts, modules, roles
from apps.events.services import bookings, spaces
from apps.socle.services import customers

# Un mercredi lointain : aucune option de l'essai ne tombe dans le passé.
DAY = datetime.date(2090, 3, 8)


def at(hour, minute=0, day=DAY):
    """Heure du lieu, comme la saisit un écran."""
    return datetime.datetime.combine(day, datetime.time(hour, minute))


@contextmanager
def acting(member):
    before = current()
    switch_context(organisation_id=before.organisation_id, user_id=member.user_id)
    yield
    switch_context(organisation_id=before.organisation_id, user_id=before.user_id)


class House:
    """Raccourcis d'un établissement d'essai."""

    def __init__(self, tenant):
        self.tenant, self.pk = tenant, tenant.establishment.pk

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

    def room(self, code, capacity=100, setup=60, teardown=30, **values):
        layouts = [
            {
                "layout": "banquet",
                "capacity": capacity,
                "setup_minutes": setup,
                "teardown_minutes": teardown,
            }
        ]
        return spaces.create(self.pk, code=code, name=f"Salle {code}", layouts=layouts, **values)

    def slot(self, space, start=18, end=23, **values):
        return {
            "space_id": space.pk,
            "layout": "banquet",
            "guests": 80,
            "starts_at": at(start),
            "ends_at": at(end),
            **values,
        }

    def ask(self, *slots, title="Mariage", **values):
        """Une demande, avec ses créneaux."""
        from apps.events.services import slots as lines

        row = bookings.create(
            self.pk,
            title=title,
            type="mariage",
            customer_id=self.client.pk,
            starts_on=DAY,
            ends_on=DAY,
            expected=80,
            owner_id=values.pop("owner_id", self.seller.user_id),
            **values,
        )
        for slot in slots:
            lines.add(row.pk, **slot)
        row.refresh_from_db()
        return row


def prepare(tenant):
    modules.subscribe("events", starts_on=datetime.date(2020, 1, 1))
    modules.activate(tenant.establishment.pk, "events")
    found = House(tenant)
    found.seller = found.person("lise", "commercial_evenementiel")
    found.client = customers.create(kind="personne", first_name="Aline", last_name="Kabeya")
    found.a, found.b = found.room("A"), found.room("B")
    found.both = found.room("AB", 220, is_composite=True, part_ids=[found.a.pk, found.b.pk])
    return found


@pytest.fixture
def house(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield prepare(tenant)

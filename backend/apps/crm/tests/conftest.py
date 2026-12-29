"""Un hôtel avec le CRM : un responsable, un réceptionniste, un client et ses deux contacts."""

import datetime
from contextlib import contextmanager

import pytest

from apps.core.context import current, switch_context, tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Membership, Role, User
from apps.core.services import accounts, modules, rights, roles
from apps.crm.models import ConsentEvent, Purpose
from apps.crm.services import consents, contacts, texts
from apps.socle.services import customers

EMAIL, PHONE = "grace@example.test", "+243810000001"


@contextmanager
def refused(code):
    with pytest.raises(Refused) as error:
        yield error
    assert error.value.detail.code == code


@contextmanager
def acting(member):
    before = current()
    switch_context(organisation_id=before.organisation_id, user_id=member.user_id)
    try:
        yield
    finally:
        switch_context(organisation_id=before.organisation_id, user_id=before.user_id)


class House:
    def __init__(self, tenant):
        self.tenant, self.pk, self.entity = tenant, tenant.establishment.pk, tenant.entity.pk
        self.place = tenant.establishment
        self.rights = rights.for_membership(tenant.membership.pk)
        self.headers = {
            "X-Organisation-Id": str(tenant.organisation.id),
            "X-Establishment-Id": str(self.pk),
        }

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
        with acting(member):
            User.objects.filter(pk=member.user_id).update(must_change_password=False)
        return Membership.objects.select_related("user").get(pk=member.pk)

    def text(self, purpose="offres", body="Voulez-vous nos offres ?", language="fr", entities=()):
        text = texts.create(
            self.rights,
            purpose=purpose,
            language=language,
            body=body,
            legal_entity_ids=list(entities) or [self.entity],
        )
        return texts.publish(self.rights, text.pk, expected_revision=1, user_id=self.tenant.user.pk)

    def customer(self, name="Mbuyi", values=(EMAIL, PHONE), **more):
        rows = [{"channel": "email" if "@" in v else "telephone", "value": v} for v in values]
        return customers.create(
            kind="personne",
            first_name="Grâce",
            last_name=name,
            contacts=rows,
            force=True,
            **more,
        )

    def answer(self, customer, *choices, method="tablette", **more):
        """`choices` : (contact, canal, usage, décision)."""
        by_value = {row.value: row.pk for row in contacts.of(customer)}
        shown = texts.for_client(self.entity, "fr", "fr")
        return consents.record(
            customer.pk,
            establishment_id=self.pk,
            method=method,
            answers=[
                {
                    "contact_id": by_value[value],
                    "text_id": shown[purpose].pk,
                    "channel": channel,
                    "decision": decision,
                }
                for value, channel, purpose, decision in choices
            ],
            **more,
        )

    def yes(self, customer, value=EMAIL, channel="email", purpose="offres", **more):
        return self.answer(customer, (value, channel, purpose, "accord"), **more)

    def may(self, customer, value=EMAIL, channel="email", purpose="offres", entity=None):
        """Peut-on écrire ? Renvoie « accord », ou le code du refus."""
        try:
            found = consents.can_contact(
                customer.pk,
                value,
                channel=channel,
                purpose=purpose,
                legal_entity_id=entity or self.entity,
            )
        except Refused as error:
            return error.detail.code
        assert isinstance(found, ConsentEvent) and found.decision == "accord"
        return "accord"


@pytest.fixture
def house(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        modules.subscribe("crm", starts_on=datetime.date(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "crm")
        found = House(tenant)
        found.desk = found.person("rosa", "receptionniste")
        found.head = found.person("carla", "responsable_relation_client")
        yield found


@pytest.fixture
def ready(house):
    """Les trois usages ont un texte publié."""
    for purpose in Purpose.values:
        house.text(purpose, body=f"Texte {purpose}")
    house.grace = house.customer()
    return house

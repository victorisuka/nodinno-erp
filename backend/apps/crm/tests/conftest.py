"""Un hôtel avec le CRM : un responsable, un réceptionniste, un client et ses deux contacts."""

import datetime
from contextlib import contextmanager

import pytest
from django.utils import timezone

from apps.core.context import current, switch_context, tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Membership, Role, User
from apps.core.services import accounts, modules, parameters, rights, roles
from apps.crm.models import ConsentEvent, CustomerMetric, CustomerProfile, MailSender, Purpose
from apps.crm.services import campaigns, consents, contacts, segments, senders, sendings, texts
from apps.socle.services import customers

EMAIL, PHONE = "grace@example.test", "+243810000001"
DAY = datetime.timedelta(days=1)
RULE = {
    "match": "all",
    "groups": [
        {
            "match": "all",
            "exclude": False,
            "criteria": [{"criterion": "kind", "choices": ["personne"]}],
        }
    ],
}
FR = {
    "subject": "Bonjour {prenom}",
    "blocks": [
        {"kind": "titre", "text": "Un week-end au lac"},
        {"kind": "texte", "text": "Cher {prenom}, revenez <b>nous</b> voir."},
        {"kind": "bouton", "text": "Réserver", "url": "https://hotel.example.com/lac?a=1&b=2"},
    ],
    "fallbacks": {"prenom": "client"},
}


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


@pytest.fixture
def desk(ready, settings):
    """Un segment de toutes les personnes, un expéditeur vérifié, des envois à toute heure."""
    settings.CAMPAIGN_EMAIL = {**settings.CAMPAIGN_EMAIL, "host": "smtp.example.com"}
    settings.CAMPAIGN_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    parameters.update("organisation", values={segments.ASSESSED: True})
    here = {sendings.FROM_HOUR: 0, sendings.TO_HOUR: 24}
    parameters.update("etablissement", establishment=ready.place, values=here)
    ready.held = rights.for_membership(ready.tenant.membership.pk)
    row = segments.create(ready.held, name="Tous", rule=RULE, establishment_id=ready.pk)
    ready.segment = segments.activate(ready.held, row.pk)
    ready.sender = MailSender.objects.create(
        establishment_id=ready.pk,
        address="offres@hotel.example.com",
        dkim_selector="s1",
        checks=dict.fromkeys(senders.CHECKS, True),
        checked_at=timezone.now(),
        verified_at=timezone.now(),
    )
    ready.yes(ready.grace)

    def came(customer):
        """Un segment ne connaît que les clients venus ou attendus."""
        profile, _ = CustomerProfile.objects.get_or_create(customer=customer)
        CustomerMetric.objects.get_or_create(profile=profile, establishment_id=ready.pk)

    came(ready.grace)
    ready.came = came

    def guest(name, address, agree=True):
        customer = ready.customer(name, values=(address,))
        came(customer)
        if agree:
            ready.yes(customer, address)
        return customer

    def draft(**more):
        data = {
            "name": "Week-end",
            "purpose": "offres",
            "contents": {"fr": FR},
            "segment_id": ready.segment.pk,
            **more,
        }
        return campaigns.create(ready.held, ready.pk, data)

    def launched(**more):
        row = draft(**more)
        campaigns.submit(row.pk, version=1)
        campaigns.launch(row.pk)
        row.refresh_from_db()
        assert row.status == "en_cours", row.note
        return row

    ready.guest, ready.draft, ready.launched = guest, draft, launched
    return ready

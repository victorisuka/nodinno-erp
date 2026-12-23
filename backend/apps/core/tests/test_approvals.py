"""Approbations communes : circuits, réponses, délégations, rappels (Achats, section 6 ; A-L2)."""

import dataclasses
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import (
    Approval,
    ApprovalDecision,
    ApprovalPolicy,
    ApprovalStep,
    AuditLog,
    Establishment,
    Membership,
    Notification,
    Role,
    User,
)
from apps.core.services import accounts, approvals, establishments, modules, rights, roles
from apps.core.services.legal_entities import VersionConflict

pytestmark = pytest.mark.django_db
KIND = "purchase_order"
D = Decimal


@pytest.fixture
def alpha(tenants, monkeypatch):
    tenant = tenants[0]
    # Ces pièces n'existent pas dans leur module : la réponse n'a personne à prévenir.
    alone = dataclasses.replace(catalogue.APPROVALS[KIND], decided=None)
    monkeypatch.setitem(catalogue.APPROVALS, KIND, alone)
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        for code in ("inventory", "purchasing"):
            modules.subscribe(code, starts_on=date(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "purchasing", with_dependencies=True)
        tenant.boss = rights.for_membership(tenant.membership.pk)
        # Trois rôles d'essai : contrôle, direction (plafond 5 000), groupe (sans plafond).
        tenant.control = role("Contrôle", 0)
        tenant.direction = role("Direction", 5000)
        tenant.group = role("Groupe", None)
        yield tenant


def role(name, limit, *others):
    permissions = {"purchase_order.approve": limit, **dict.fromkeys(others)}
    return roles.create_role(actor=None, name=name, permissions=permissions)


def person(tenant, name, *held, place=None):
    member, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
    Membership.objects.filter(pk=member.pk).update(status="active")
    with tenant_context(user_id=member.user_id):
        User.objects.filter(pk=member.user_id).update(must_change_password=False)
    for one in held:
        roles.assign(
            actor=None,
            membership_id=member.pk,
            role_id=one.pk,
            scope="etablissements",
            establishment_ids=[place or tenant.establishment.pk],
        )
    member.refresh_from_db()
    return member


def tier(up_to, *steps):
    return {"up_to": None if up_to is None else D(up_to), "steps": [one.pk for one in steps]}


def circuit(tenant, *rows, place=None, version=0):
    return approvals.set_policy(KIND, place, list(rows), version=version, actor=tenant.boss)


def usual(tenant):
    """Exemple de la spécification 6.1."""
    return circuit(
        tenant,
        tier(500, tenant.direction),
        tier(5000, tenant.control, tenant.direction),
        tier(None, tenant.direction, tenant.group),
    )


def ask(tenant, amount=300, **options):
    options = {"object_id": uuid4(), "authors": [], "currency": "USD", **options}
    return approvals.submit(
        KIND,
        establishment_id=tenant.establishment.pk,
        reference="BC-1",
        title="Bralima",
        amount=D(str(amount)),
        **options,
    )


def answer(approval, member, outcome="approuve", comment=""):
    return approvals.decide(approval.pk, outcome, membership_id=member.pk, comment=comment)


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.get_codes() == expected
    return str(error.value.detail)


def notes(member, kind):
    return Notification.objects.filter(membership_id=member.pk, kind=kind).count()


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


# Circuits.


def test_the_amount_chooses_the_steps(alpha):
    usual(alpha)
    for amount, expected in (
        (500, ["Direction"]),
        ("500.01", ["Contrôle", "Direction"]),
        (5000, ["Contrôle", "Direction"]),
        (5001, ["Direction", "Groupe"]),
    ):
        steps = ask(alpha, amount).steps.all()
        assert [step.role_name for step in steps] == expected
        assert [bool(step.asked_at) for step in steps] == [True, *[False] * (len(steps) - 1)]


def test_a_circuit_must_make_sense(alpha):
    reader = roles.create_role(
        actor=None, name="Lecture", permissions={"purchase_order.view": None}
    )
    good = alpha.direction
    for rows in (
        [],
        [tier(500, good)],
        [tier(None, good), tier(500, good)],
        [tier(500, good), tier(500, good), tier(None, good)],
        [tier(900, good), tier(500, good), tier(None, good)],
        [tier(0, good), tier(None, good)],
        [tier(None)],
        [tier(None, *[good] * 6)],
    ):
        refused("CIRCUIT_INVALIDE", circuit, alpha, *rows)
    refused("ROLE_SANS_DROIT", circuit, alpha, tier(None, reader))
    with pytest.raises(Role.DoesNotExist):
        approvals.set_policy(
            KIND, None, [{"up_to": None, "steps": [uuid4()]}], version=0, actor=alpha.boss
        )


def test_an_establishment_circuit_comes_first(alpha):
    place = alpha.establishment.pk
    refused("CIRCUIT_ABSENT", ask, alpha)
    usual(alpha)
    own = circuit(alpha, tier(None, alpha.group), place=place)
    assert [s.role_name for s in ask(alpha).steps.all()] == ["Groupe"]
    with pytest.raises(VersionConflict):
        approvals.remove_policy(KIND, place, version=9, actor=alpha.boss)
    approvals.remove_policy(KIND, place, version=own.version, actor=alpha.boss)
    assert [s.role_name for s in ask(alpha).steps.all()] == ["Direction"]


def test_an_amount_in_another_currency_is_not_compared(alpha):
    usual(alpha)
    refused("CIRCUIT_AUTRE_DEVISE", ask, alpha, currency="CDF")


def test_a_change_only_counts_for_the_next_requests(alpha):
    policy = usual(alpha)
    approval = ask(alpha)
    circuit(alpha, tier(None, alpha.group), version=policy.version)
    assert [s.role_name for s in approval.steps.all()] == ["Direction"]
    assert [s.role_name for s in ask(alpha).steps.all()] == ["Groupe"]
    entry = AuditLog.objects.filter(action="approval_policy.edit").latest("created_at")
    assert len(entry.before["tiers"]) == 3
    assert entry.after["tiers"] == [{"up_to": None, "roles": ["Groupe"]}]
    with pytest.raises(VersionConflict):
        circuit(alpha, tier(None, alpha.group), version=policy.version)


def test_the_organisation_circuit_needs_the_right_everywhere(alpha):
    manager = role("Réglages", None, "purchase_config.manage")
    member = person(alpha, "regis", manager)
    held = rights.for_membership(member.pk)
    rows = [tier(None, alpha.group)]
    refused("DROIT_INSUFFISANT", approvals.set_policy, KIND, None, rows, version=0, actor=held)
    approvals.set_policy(KIND, alpha.establishment.pk, rows, version=0, actor=held)


def test_a_role_in_a_circuit_is_not_archived(alpha):
    usual(alpha)
    refused("ROLE_DANS_CIRCUIT", roles.archive_role, alpha.control.pk, actor=None)


def test_deleting_a_draft_establishment_takes_its_circuit(alpha):
    draft = Establishment.objects.create(
        code="NEUF",
        name="Neuf",
        legal_entity=alpha.entity,
        address="x",
        timezone="UTC",
        main_currency="USD",
    )
    circuit(alpha, tier(None, alpha.group), place=draft.pk)
    establishments.delete(draft.pk)
    assert not ApprovalPolicy.objects.exists()


# Réponses.


def test_two_people_approve_in_order(alpha):
    usual(alpha)
    paul, awa = person(alpha, "paul", alpha.control), person(alpha, "awa", alpha.direction)
    approval = ask(alpha, 1200)
    assert (notes(paul, "approval.asked"), notes(awa, "approval.asked")) == (1, 0)
    refused("ETAPE_AUTRE_ROLE", answer, approval, awa)
    # Le plafond (0) du contrôleur ne compte pas : il n'est pas à la dernière étape.
    assert answer(approval, paul).status == "en_attente"
    assert notes(awa, "approval.asked") == 1
    done = answer(approval, awa, comment="Vu")
    assert done.status == "approuvee" and done.closed_at
    assert [d.user_id for d in done.decisions.all()] == [paul.user_id, awa.user_id]
    assert notes(alpha.membership, "approval.approved") == 1
    refused("DEMANDE_CLOSE", answer, approval, awa)


@pytest.mark.parametrize(("outcome", "status"), [("refuse", "refusee"), ("renvoye", "renvoyee")])
def test_a_refusal_needs_a_reason_and_restarts_the_circuit(alpha, outcome, status):
    usual(alpha)
    paul = person(alpha, "paul", alpha.control)
    order = uuid4()
    approval = ask(alpha, 1200, object_id=order)
    refused("VERSION_EN_ATTENTE", ask, alpha, 1200, object_id=order)
    refused("MOTIF_REQUIS", answer, approval, paul, outcome, "  ")
    assert answer(approval, paul, outcome, "Trop cher").status == status
    again = ask(alpha, 1200, object_id=order, version=2)
    assert approvals.open_step(again).position == 1
    assert [a.object_version for a in approvals.for_object(KIND, order)] == [2, 1]


def test_an_author_never_approves(alpha):
    usual(alpha)
    paul, awa = person(alpha, "paul", alpha.direction), person(alpha, "awa", alpha.direction)
    approval = ask(alpha, authors=[paul.user_id])
    refused("AUTO_APPROBATION", answer, approval, paul)
    # Ni par une délégation donnée à quelqu'un d'autre, ni par une délégation reçue.
    lea = person(alpha, "lea", alpha.control)
    day = approvals.today()
    approvals.delegate(paul, lea.pk, starts_on=day, ends_on=day)
    refused("AUTO_APPROBATION", answer, approval, lea)
    approvals.delegate(awa, paul.pk, starts_on=day, ends_on=day)
    refused("AUTO_APPROBATION", answer, approval, paul)
    assert answer(approval, awa).status == "approuvee"


def test_the_requester_counts_as_an_author(alpha):
    circuit(alpha, tier(None, Role.objects.get(code="administrateur_organisation")))
    refused("AUTO_APPROBATION", answer, ask(alpha), alpha.membership)


def test_the_ceiling_is_read_at_the_time_of_the_answer(alpha):
    circuit(alpha, tier(None, alpha.direction))
    awa = person(alpha, "awa", alpha.direction)
    approval = ask(alpha, 6000)
    refused("PLAFOND_DEPASSE", answer, approval, awa)
    roles.update_role(
        alpha.direction.pk,
        actor=None,
        name="Direction",
        permissions={"purchase_order.approve": 6000},
    )
    small = ask(alpha, 6000)
    roles.update_role(
        alpha.direction.pk,
        actor=None,
        name="Direction",
        permissions={"purchase_order.approve": 5999},
    )
    refused("PLAFOND_DEPASSE", answer, small, awa)


def test_nobody_gives_two_approvals(alpha):
    circuit(alpha, tier(None, alpha.control, alpha.group))
    both = person(alpha, "both", alpha.control, alpha.group)
    approval = ask(alpha)
    answer(approval, both)
    refused("DEJA_APPROUVE", answer, approval, both)
    assert notes(alpha.membership, "approval.blocked_twice") == 1


def test_the_role_must_be_held_in_the_establishment(alpha):
    usual(alpha)
    other = Establishment.objects.create(
        code="AUTRE",
        name="Autre",
        legal_entity=alpha.entity,
        address="x",
        timezone="UTC",
        main_currency="USD",
        status="actif",
    )
    far = person(alpha, "far", alpha.direction, place=other.pk)
    refused("ETAPE_AUTRE_ROLE", answer, ask(alpha), far)


def test_a_module_hears_the_answer(alpha, monkeypatch):
    heard = []
    kind = dataclasses.replace(catalogue.APPROVALS[KIND], decided=lambda a: heard.append(a.status))
    monkeypatch.setitem(catalogue.APPROVALS, KIND, kind)
    usual(alpha)
    awa = person(alpha, "awa", alpha.direction)
    answer(ask(alpha), awa)
    answer(ask(alpha), awa, "refuse", "Non")
    assert heard == ["approuvee", "refusee"]


def test_a_withdrawn_order_closes_its_request(alpha):
    usual(alpha)
    order = uuid4()
    approval = ask(alpha, object_id=order)
    approvals.cancel(KIND, order)
    approval.refresh_from_db()
    assert approval.status == "annulee"
    approvals.cancel(KIND, order)  # Rien en attente : sans effet.


def test_an_answer_is_never_rewritten(alpha):
    usual(alpha)
    awa = person(alpha, "awa", alpha.direction)
    approval = ask(alpha)
    answer(approval, awa)
    for write in (
        lambda: ApprovalDecision.objects.update(comment="x"),
        lambda: ApprovalDecision.objects.all().delete(),
        lambda: Approval.objects.update(amount=1),
        lambda: ApprovalStep.objects.update(role=alpha.group),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            write()


# Blocage, rappel.


def test_the_administrator_knows_at_once_when_nobody_can_answer(alpha):
    usual(alpha)
    approval = ask(alpha, 1200)  # Personne n'a encore les deux rôles.
    assert approval.status == "en_attente"
    assert notes(alpha.membership, "approval.blocked_role") == 2
    awa = person(alpha, "awa", alpha.direction)
    ask(alpha, authors=[awa.user_id])
    assert notes(alpha.membership, "approval.blocked_author") == 1
    circuit(alpha, tier(None, alpha.direction), place=alpha.establishment.pk)
    ask(alpha, 9000)
    assert notes(alpha.membership, "approval.blocked_limit") == 1


def test_one_reminder_after_the_delay(alpha):
    usual(alpha)
    awa = person(alpha, "awa", alpha.direction)
    approval = ask(alpha)
    assert approvals.remind() == 0
    ApprovalStep.objects.update(asked_at=timezone.now() - timedelta(hours=25))
    assert approvals.remind() == 1
    assert approvals.remind() == 0
    assert notes(awa, "approval.reminder") == 1
    assert approvals.late(approvals.open_step(approvals.for_object(KIND, approval.object_id)[0]))


# Délégations.


def test_a_delegate_uses_the_power_and_the_trace_names_both(alpha):
    circuit(alpha, tier(None, alpha.direction))
    awa, lea = person(alpha, "awa", alpha.direction), person(alpha, "lea", alpha.control)
    approval, big = ask(alpha), ask(alpha, 6000)
    refused("ETAPE_AUTRE_ROLE", answer, approval, lea)
    day = approvals.today()
    row = approvals.delegate(awa, lea.pk, starts_on=day, ends_on=day, reason="Congés")
    assert notes(lea, "approval.delegated") == 1
    refused("PLAFOND_DEPASSE", answer, big, lea)  # Le plafond du délégant, pas davantage.
    decision = answer(approval, lea).decisions.get()
    assert (decision.user_id, decision.on_behalf_of_id) == (lea.user_id, awa.user_id)
    late = ask(alpha)
    refused("ETAPE_AUTRE_ROLE", _revoked, row, awa, late, lea)


def _revoked(row, owner, approval, member):
    approvals.revoke(row.pk, membership_id=owner.pk, is_admin=False)
    answer(approval, member)


def test_a_delegation_is_dated_and_does_not_chain(alpha):
    circuit(alpha, tier(None, alpha.direction))
    awa = person(alpha, "awa", alpha.direction)
    lea, max_ = person(alpha, "lea", alpha.control), person(alpha, "max", alpha.control)
    day = approvals.today()
    tomorrow = day + timedelta(days=1)
    approvals.delegate(awa, max_.pk, starts_on=tomorrow, ends_on=tomorrow)
    approvals.delegate(lea, max_.pk, starts_on=day, ends_on=day)
    approvals.delegate(awa, lea.pk, starts_on=day, ends_on=day)
    refused("ETAPE_AUTRE_ROLE", answer, ask(alpha), max_)
    yesterday = day - timedelta(days=1)
    for start, end in ((yesterday, yesterday), (tomorrow, day)):
        refused("PERIODE_INVALIDE", approvals.delegate, awa, lea.pk, starts_on=start, ends_on=end)


def test_a_delegate_must_already_be_an_approver(alpha):
    awa, nina = person(alpha, "awa", alpha.direction), person(alpha, "nina")
    day = {"starts_on": approvals.today(), "ends_on": approvals.today()}
    refused("DELEGUE_SANS_DROIT", approvals.delegate, awa, nina.pk, **day)
    refused("DELEGUE_SANS_DROIT", approvals.delegate, awa, awa.pk, **day)
    refused("DROIT_REQUIS", approvals.delegate, nina, awa.pk, **day)


def test_the_same_power_is_not_used_twice(alpha):
    circuit(alpha, tier(None, alpha.direction, alpha.direction))
    awa, lea = person(alpha, "awa", alpha.direction), person(alpha, "lea", alpha.control)
    day = approvals.today()
    approvals.delegate(awa, lea.pk, starts_on=day, ends_on=day)
    approval = ask(alpha)
    answer(approval, awa)
    refused("DEJA_APPROUVE", answer, approval, lea)


# Routes.


def test_the_inbox_shows_what_waits_for_me(alpha, client):
    usual(alpha)
    awa, nina = person(alpha, "awa", alpha.direction), person(alpha, "nina")
    approval, second = ask(alpha), ask(alpha, 1200)
    inbox = reverse("approval-list")
    options = {"headers": headers(alpha)}
    client.force_login(User.objects.get(pk=awa.user_id))
    assert [row["id"] for row in client.get(inbox, **options).json()] == [str(approval.pk)]
    waiting = client.get(inbox, {"view": "pending"}, **options).json()
    assert {row["id"]: row["can_decide"] for row in waiting} == {
        str(approval.pk): True,
        str(second.pk): False,
    }
    decide = reverse("approval-decide", args=[approval.pk])
    body = {"data": {"outcome": "approuve"}, "content_type": "application/json", **options}
    reply = client.post(decide, **body)
    assert reply.status_code == 200, reply.content
    assert reply.json()["decisions"][0]["user_name"] == "awa T"
    assert client.get(inbox, **options).json() == []
    assert len(client.get(inbox, {"view": "closed"}, **options).json()) == 1
    # Sans droit ni demande à soi : rien à voir, et la demande n'existe pas.
    client.force_login(User.objects.get(pk=nina.user_id))
    assert client.get(inbox, {"view": "pending"}, **options).json() == []
    assert client.post(decide, **body).status_code == 404


def test_a_denied_attempt_stays_in_the_journal(alpha, client):
    circuit(alpha, tier(None, alpha.direction))
    awa = person(alpha, "awa", alpha.direction)
    approval = ask(alpha, 9000)
    client.force_login(User.objects.get(pk=awa.user_id))
    reply = client.post(
        reverse("approval-decide", args=[approval.pk]),
        data={"outcome": "approuve"},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert reply.json()["code"] == "PLAFOND_DEPASSE"
    entry = AuditLog.objects.get(action="approval.denied")
    assert (entry.actor_id, entry.after) == (awa.user_id, {"reason": "PLAFOND_DEPASSE"})


def test_an_inactive_module_stops_the_answers(alpha, client):
    usual(alpha)
    awa = person(alpha, "awa", alpha.direction)
    ask(alpha)
    modules.read_only(alpha.establishment.pk, "purchasing")
    client.force_login(User.objects.get(pk=awa.user_id))
    options = {"headers": headers(alpha)}
    assert client.get(reverse("approval-list"), **options).json() == []


def test_circuits_are_read_and_written_by_the_api(alpha, client):
    client.force_login(alpha.user)
    options = {"content_type": "application/json", "headers": headers(alpha)}
    found = client.get(reverse("approval-policies"), headers=headers(alpha)).json()[0]
    assert [c["version"] for c in found["circuits"]] == [0, 0]
    assert {"id": str(alpha.direction.pk), "name": "Direction", "limit": "5000.0000"} in found[
        "roles"
    ]
    url = reverse("approval-policy", args=[KIND])
    body = {
        "establishment_id": None,
        "version": 0,
        "tiers": [
            {"up_to": "500", "steps": [str(alpha.direction.pk)]},
            {"up_to": None, "steps": [str(alpha.control.pk), str(alpha.group.pk)]},
        ],
    }
    reply = client.put(url, data=body, **options)
    assert reply.status_code == 200, reply.content
    assert reply.json()[0]["circuits"][0]["tiers"][1]["steps"] == body["tiers"][1]["steps"]
    assert client.put(url, data=body, **options).json()["code"] == "VERSION_DEPASSEE"
    unknown = reverse("approval-policy", args=["inconnu"])
    assert client.put(unknown, data=body, **options).status_code == 404


def test_delegations_by_the_api(alpha, client):
    awa, lea = person(alpha, "awa", alpha.direction), person(alpha, "lea", alpha.control)
    client.force_login(User.objects.get(pk=awa.user_id))
    options = {"headers": headers(alpha)}
    url = reverse("approval-delegations")
    found = client.get(url, **options).json()
    assert str(lea.pk) in [c["id"] for c in found["candidates"]]
    body = {"delegate_id": str(lea.pk), "starts_on": found["today"], "ends_on": found["today"]}
    made = client.post(url, data=body, content_type="application/json", **options)
    assert made.status_code == 201, made.content
    row = made.json()["delegations"][0]
    assert (row["delegator_name"], row["delegate_name"], row["mine"]) == ("awa T", "lea T", True)
    revoke = reverse("approval-delegation-revoke", args=[row["id"]])
    client.force_login(User.objects.get(pk=lea.user_id))
    assert client.post(revoke, **options).status_code == 404  # Pas la sienne.
    client.force_login(User.objects.get(pk=awa.user_id))
    assert client.post(revoke, **options).status_code == 204
    assert client.get(url, **options).json()["delegations"] == []

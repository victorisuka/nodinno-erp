"""Demandes d'achat, validation et reprise dans les commandes (Achats, section 4 ; A-L6)."""

import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.models import AuditLog, Membership, Notification, StoredFile
from apps.core.services import roles
from apps.inventory.services import items, warehouses
from apps.purchasing.models import (
    Department,
    PurchaseOrder,
    PurchaseRequest,
    PurchaseRequestLine,
    PurchaseRequestLink,
    SupplierItem,
)
from apps.purchasing.services import follow, lists, orders, receipts, requests

from .test_orders import act, alpha, answer, keyed, line, now, ordered  # noqa: F401
from .test_receipts import setting
from .test_suppliers import article, colleague, headers, refused, sold, supplier

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
ALL = "purchase_request.create purchase_request.cancel purchase_request.approve"


@pytest.fixture
def kitchen(alpha):  # noqa: F811
    """Un chef de cuisine qui demande, et l'utilisateur principal qui valide et commande."""
    roles.create_role(actor=None, name="Chef", permissions=dict.fromkeys(ALL.split()))
    from apps.core.models import Role

    alpha.chef = colleague(alpha, Role.objects.get(name="Chef").code, name="chef")
    alpha.kitchen = Department.objects.get(name="Cuisine")
    alpha.bar = Department.objects.get(name="Bar")
    return alpha


def chef(tenant):
    return tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.chef.user_id)


def want(item, quantity=10, **options):
    return {"stock_item_id": item.pk, "quantity": D(str(quantity)), **options}


def drafted(tenant, *lines, department=None, **options):
    options.setdefault("needed_on", tenant.today + 3 * DAY)
    with chef(tenant):
        return requests.create(
            establishment_id=tenant.establishment.pk,
            department_id=(department or tenant.kitchen).pk,
            lines=lines or [want(tenant.rice)],
            **options,
        )


def fresh(request):
    return PurchaseRequest.objects.get(pk=request.pk)


def do(action, request, **options):
    return action(request.pk, expected_version=fresh(request).version, **options)


def submitted(tenant, *lines, **options):
    request = drafted(tenant, *lines, **options)
    with chef(tenant):
        do(requests.submit, request)
    return fresh(request)


def validated(tenant, *lines, **options):
    request = submitted(tenant, *lines, **options)
    do(requests.approve, request)
    return fresh(request)


def picks(*rows, **options):
    return [{"line_id": row.pk, **options} for request in rows for row in request.lines.all()]


def converted(tenant, *rows, **options):
    options.setdefault("supplier_id", tenant.seller.pk)
    return requests.convert(tenant.establishment.pk, picks(*rows, **options))


def left(tenant):
    return {row.label: row.left for row in requests.to_order(tenant.establishment.pk)}


def told(tenant, kind):
    return Notification.objects.filter(membership=tenant.chef, kind=kind)


def receive(order, *quantities):
    receipt = receipts.create(
        establishment_id=order.establishment_id, order_id=order.pk, operation_id=uuid4()
    )
    rows = [
        {"line_key": row.line_key, "delivered": D(str(quantity))}
        for row, quantity in zip(receipt.lines.order_by("position"), quantities, strict=False)
    ]
    receipt = receipts.update(receipt.pk, expected_version=receipt.version, lines=rows)
    return receipts.validate(receipt.pk, expected_version=receipt.version)


def granted(tenant, order):
    """La commande préparée depuis une demande, soumise puis approuvée."""
    opened = orders.open_of(order)
    rows = [{**row, "unit_price": D(10)} for row in keyed(opened)]
    act(orders.update, order, lines=rows)
    act(orders.submit, order)
    answer(tenant, order)
    return now(order)


# Saisie.


def test_a_draft_belongs_to_its_author(kitchen):
    request = drafted(kitchen)
    place = kitchen.establishment.pk
    assert request.warehouse == warehouses.serving(place)
    assert not requests.of_place(place, kitchen.user.pk).exists()
    assert requests.of_place(place, kitchen.chef.user_id).get() == request
    with pytest.raises(PurchaseRequest.DoesNotExist):
        do(requests.update, request, note="x")
    with chef(kitchen):
        do(requests.update, request, note=" Pour samedi ", lines=[want(kitchen.rice, 4)])
        assert fresh(request).note == "Pour samedi"
        assert request.lines.get().quantity == 4
        requests.delete(request.pk)
    assert not PurchaseRequest.objects.exists()


def test_the_warehouse_comes_from_the_department(kitchen):
    cold = warehouses.create(establishment_id=kitchen.establishment.pk, name="Chambre froide")
    lists.update(Department, kitchen.kitchen.pk, expected_version=1, warehouse_id=cold.pk)
    assert drafted(kitchen).warehouse == cold
    warehouses.set_archived(cold.pk, True)
    assert drafted(kitchen).warehouse != cold


def test_a_purchase_unit_is_kept_with_its_conversion(kitchen):
    request = drafted(kitchen, want(kitchen.rice, 2, by_purchase_unit=True))
    row = request.lines.get()
    assert (row.unit, row.factor) == ("Sac", 25)


def test_the_estimate_comes_from_the_last_purchase(kitchen):
    order = ordered(kitchen, line(kitchen.rice, 2, 50))
    act(orders.submit, order)
    answer(kitchen, order)
    rows = [want(kitchen.rice, 1), want(kitchen.rice, 1, by_purchase_unit=True)]
    prices = drafted(kitchen, *rows).lines.order_by("position")
    assert [row.estimated_price for row in prices] == [2, 50]


def test_submitting_says_everything_that_is_missing(kitchen):
    request = drafted(kitchen, needed_on=None, urgent=True)
    items.set_archived(kitchen.rice.pk, True)
    with chef(kitchen):
        said = refused("DEMANDE_INCOMPLETE", do, requests.submit, request)
    for part in ("date de besoin", "urgent", "archivé"):
        assert part in said
    assert fresh(request).number == ""


def test_submitting_needs_someone_else_to_answer(kitchen):
    request = drafted(kitchen)
    Membership.objects.exclude(pk=kitchen.chef.pk).update(status="suspendue")
    with chef(kitchen):
        refused("AUCUN_RESPONSABLE", do, requests.submit, request)


def test_a_duplicate_is_a_new_draft(kitchen):
    request = validated(kitchen, want(kitchen.rice, 2, by_purchase_unit=True))
    with chef(kitchen):
        copy = requests.duplicate(request.pk)
    row = copy.lines.get()
    assert (copy.status, copy.number, copy.needed_on) == ("brouillon", "", None)
    assert (row.quantity, row.unit, row.approved_quantity) == (2, "Sac", None)


def test_attachments_leave_with_the_draft(kitchen):
    before, request = set(StoredFile.objects.all()), drafted(kitchen)
    with chef(kitchen):
        requests.attach(request.pk, name="Devis", content=b"%PDF-1.4")
        kept = requests.attach(request.pk, name="Photo", content=b"%PDF-1.4")
        requests.detach(kept.pk)
        assert [row.name for row in request.files.all()] == ["Devis"]
        requests.delete(request.pk)
    assert set(StoredFile.objects.all()) == before


# Réponse.


def test_nobody_answers_their_own_request(kitchen):
    request = submitted(kitchen)
    with chef(kitchen):
        refused("AUTO_APPROBATION", do, requests.approve, request)
        refused("AUTO_APPROBATION", do, requests.reject, request, reason="x")
    with pytest.raises(IntegrityError), transaction.atomic():
        PurchaseRequest.objects.filter(pk=request.pk).update(decided_by=request.requested_by)


def test_the_manager_reduces_and_removes_but_never_adds(kitchen):
    oil = article(kitchen, "HUILE", "l")
    request = submitted(kitchen, want(kitchen.rice, 10), want(oil, 5))
    rice, other = request.lines.order_by("position")
    grant = [{"id": rice.pk, "quantity": D(11)}]
    refused("QUANTITE_INVALIDE", do, requests.approve, request, lines=grant)
    refused(
        "LIGNE_INCONNUE", do, requests.approve, request, lines=[{"id": uuid4(), "quantity": D(1)}]
    )
    none = [{"id": row.pk, "quantity": D(0)} for row in (rice, other)]
    refused("DEMANDE_VIDE", do, requests.approve, request, lines=none)
    grant = [{"id": rice.pk, "quantity": D(6)}, {"id": other.pk, "quantity": D(0)}]
    do(requests.approve, request, lines=grant)
    assert left(kitchen) == {"Riz": 6}
    assert told(kitchen, "request.reduced").get().params["items"] == "Riz, Huile"
    assert AuditLog.objects.filter(action="purchase_request.approve").exists()


def test_a_refusal_and_a_return_carry_a_reason(kitchen):
    request = submitted(kitchen)
    refused("MOTIF_REQUIS", do, requests.reject, request, reason=" ")
    do(requests.send_back, request, reason="Précisez")
    assert fresh(request).status == "brouillon"
    number = request.number
    with chef(kitchen):
        refused("DEMANDE_FIGEE", requests.delete, request.pk)
        do(requests.submit, request)
    assert fresh(request).number == number
    do(requests.reject, request, reason="Pas ce mois-ci")
    assert fresh(request).status == "refusee"
    refused("DEMANDE_CLOSE", do, requests.approve, request)
    assert told(kitchen, "request.returned").exists()
    assert told(kitchen, "request.refused").exists()


# Transformer en commandes.


def test_lines_are_grouped_by_preferred_supplier(kitchen):
    """Scénario de recette : deux commandes chez deux fournisseurs."""
    other = supplier(kitchen, "Marsavco")
    oil = article(kitchen, "HUILE", "l")
    sold(kitchen, kitchen.seller, kitchen.rice, purchase_unit="Sac", factor=D(25))
    sold(kitchen, other, oil)
    SupplierItem.objects.update(is_preferred=True)
    first = validated(kitchen, want(kitchen.rice, 30), want(oil, 5))
    second = validated(kitchen, want(kitchen.rice, 10), department=kitchen.bar)
    made = requests.convert(kitchen.establishment.pk, picks(first, second))
    assert [order.supplier.name for order in made] == ["Bralima", "Marsavco"]
    row = orders.open_of(made[0]).lines.get()
    # 40 kg demandés : deux sacs de 25 kg, arrondi permis.
    assert (row.quantity, row.unit) == (2, "Sac")
    assert {row["department"] for row in requests.origins(made[0])} == {"Cuisine", "Bar"}
    assert all(order.status == "brouillon" for order in made)
    assert (fresh(first).status, fresh(second).status) == ("en_commande", "en_commande")
    assert not left(kitchen)
    refused("LIGNE_INDISPONIBLE", requests.convert, kitchen.establishment.pk, picks(first))


def test_a_plan_writes_nothing_and_shows_the_rounding(kitchen):
    sold(kitchen, kitchen.seller, kitchen.rice, purchase_unit="Sac", factor=D(25), multiple=D(4))
    request = validated(kitchen, want(kitchen.rice, 30))
    rows = picks(request, supplier_id=kitchen.seller.pk)
    (basket,) = requests.plan(kitchen.establishment.pk, rows)
    assert (basket.lines[0].quantity, basket.lines[0].rounded) == (4, True)
    assert not PurchaseOrder.objects.exists()
    refused("FOURNISSEUR_REQUIS", requests.plan, kitchen.establishment.pk, picks(request))


def test_a_part_may_wait(kitchen):
    kitchen.rice = article(kitchen, "SUCRE")
    request = validated(kitchen, want(kitchen.rice, 10))
    refused("QUANTITE_NON_VALIDEE", converted, kitchen, request, quantity=D(11))
    converted(kitchen, request, quantity=D(4))
    assert left(kitchen) == {"Sucre": 6}
    converted(kitchen, request)
    assert not left(kitchen)


def test_a_free_line_keeps_its_department(kitchen):
    request = validated(kitchen, {"label": "Réparer le four", "quantity": D(1)})
    (order,) = converted(kitchen, request)
    row = orders.open_of(order).lines.get()
    assert (row.label, row.department) == ("Réparer le four", kitchen.kitchen)


def test_a_blocked_supplier_is_refused(kitchen):
    from apps.purchasing.models import Supplier

    request = validated(kitchen)
    Supplier.objects.filter(pk=kitchen.seller.pk).update(status="bloque")
    refused("FOURNISSEUR_INDISPONIBLE", converted, kitchen, request)


# La demande suit la commande.


def test_the_lines_come_back_when_the_order_disappears(kitchen):
    sugar = article(kitchen, "SUCRE")
    request = validated(kitchen, want(sugar, 10))
    (order,) = converted(kitchen, request)
    orders.delete(order.pk)
    assert (fresh(request).status, left(kitchen)) == ("validee", {"Sucre": 10})
    (order,) = converted(kitchen, request)
    order = granted(kitchen, order)
    act(orders.cancel, order, reason="Rupture")
    assert (fresh(request).status, left(kitchen)) == ("validee", {"Sucre": 10})


def test_a_reduced_or_removed_order_line_frees_the_request(kitchen):
    sugar, salt = article(kitchen, "SUCRE"), article(kitchen, "SEL")
    request = validated(kitchen, want(sugar, 10), want(salt, 2))
    (order,) = converted(kitchen, request)
    rows = keyed(orders.open_of(order))
    act(orders.update, order, lines=[{**rows[0], "quantity": D(7)}])
    assert left(kitchen) == {"Sucre": 3, "Sel": 2}
    act(orders.update, order, lines=[])
    assert fresh(request).status == "validee"


def test_an_order_never_exceeds_what_was_granted(kitchen):
    sold(kitchen, kitchen.seller, kitchen.rice, purchase_unit="Sac", factor=D(25))
    request = validated(kitchen, want(kitchen.rice, 30))
    (order,) = converted(kitchen, request)
    rows = [{**row, "unit_price": D(1)} for row in keyed(orders.open_of(order))]
    act(orders.update, order, lines=[{**rows[0], "quantity": D(3)}])
    assert "Riz" in refused("QUANTITE_NON_VALIDEE", act, orders.submit, order)
    act(orders.update, order, lines=rows)  # Deux sacs : l'arrondi passe.
    act(orders.submit, order)


def test_two_orders_never_share_the_same_need(kitchen):
    sugar = article(kitchen, "SUCRE")
    request = validated(kitchen, want(sugar, 10))
    (first,) = converted(kitchen, request)
    rows = [{**row, "unit_price": D(1)} for row in keyed(orders.open_of(first))]
    act(orders.update, first, lines=[{**rows[0], "quantity": D(6)}])
    converted(kitchen, request)  # Les 4 libérés.
    act(orders.update, first, lines=rows)
    refused("QUANTITE_NON_VALIDEE", act, orders.submit, first)


def test_the_requester_follows_until_the_delivery(kitchen):
    sugar = article(kitchen, "SUCRE")
    request = validated(kitchen, want(sugar, 10))
    (order,) = converted(kitchen, request)
    order = granted(kitchen, order)
    receipt = receive(order, 4)
    assert fresh(request).status == "en_commande"
    receive(order, 6)
    assert fresh(request).status == "satisfaite"
    assert told(kitchen, "request.arrived").count() == 2
    receipts.reverse(receipt.pk, expected_version=receipt.version, reason="Erreur")
    assert fresh(request).status == "en_commande"


def test_a_closed_order_satisfies_the_request(kitchen):
    sugar = article(kitchen, "SUCRE")
    request = validated(kitchen, want(sugar, 10))
    (order,) = converted(kitchen, request)
    order = granted(kitchen, order)
    receive(order, 4)
    act(orders.close, order, reason="Le reste ne viendra pas")
    assert (fresh(request).status, left(kitchen)) == ("satisfaite", {})


def test_a_partial_delivery_serves_the_nearest_need_first(kitchen):
    sugar = article(kitchen, "SUCRE")
    later = validated(kitchen, want(sugar, 10), needed_on=kitchen.today + 9 * DAY)
    sooner = validated(kitchen, want(sugar, 5), needed_on=kitchen.today + DAY)
    (order,) = converted(kitchen, later, sooner)
    order = granted(kitchen, order)
    receive(order, 5)
    assert (fresh(sooner).status, fresh(later).status) == ("satisfaite", "en_commande")
    assert told(kitchen, "request.arrived").get().params["number"] == sooner.number


def test_cancelling_the_rest_lets_the_order_go_on(kitchen):
    sugar = article(kitchen, "SUCRE")
    request = validated(kitchen, want(sugar, 10))
    (order,) = converted(kitchen, request, quantity=D(4))
    do(requests.cancel, request, reason="Fête annulée")
    assert (fresh(request).status, left(kitchen)) == ("en_commande", {})
    refused("DEMANDE_EN_COMMANDE", do, requests.cancel, request, reason="x")
    # La commande tombe : seul ce qu'elle portait redevient disponible.
    orders.delete(order.pk)
    assert left(kitchen) == {"Sucre": 4}
    do(requests.cancel, request, reason="Fête annulée")
    assert fresh(request).status == "annulee"
    assert told(kitchen, "request.cancelled").count() == 2


def test_an_establishment_may_require_a_request(kitchen):
    order = ordered(kitchen)
    setting(kitchen, "request_required", True)
    refused("DEMANDE_OBLIGATOIRE", act, orders.submit, order)
    request = validated(kitchen, want(article(kitchen, "SUCRE"), 10))
    (made,) = converted(kitchen, request)
    assert granted(kitchen, made).status == "approuvee"


# Repères et suivi.


def test_the_form_shows_what_avoids_a_double_order(kitchen):
    sold(kitchen, kitchen.seller, kitchen.rice, lead_time_days=5)
    SupplierItem.objects.update(is_preferred=True)
    items.update(kitchen.rice.pk, expected_version=kitchen.rice.version, alert_threshold=D(3))
    order = ordered(kitchen, line(kitchen.rice, 2, 1))
    act(orders.submit, order)
    answer(kitchen, order)
    (row,) = requests.choices(kitchen.establishment.pk)
    assert (row.low, row.incoming, row.lead_time_days) == (True, 50, 5)
    request = drafted(kitchen)
    assert requests.soon(request, 5) and not requests.soon(request, 3)


def test_the_board_counts_lines_waiting_for_an_order(kitchen):
    validated(kitchen, urgent=True, urgency_reason="Banquet")
    found = follow.board(kitchen.establishment.pk)
    assert (found["to_order"], found["to_order_urgent"]) == (1, 1)
    assert Notification.objects.filter(kind="request.to_order_urgent").exists()


# API et droits.


def logged(client, tenant, member):
    from apps.core.models import User

    with tenant_context(user_id=member.user_id):
        client.force_login(User.objects.get(pk=member.user_id))
    return headers(tenant)


def test_prices_stay_hidden_from_a_department(client, kitchen):
    request = drafted(kitchen, want(kitchen.rice, 2, estimated_price=D(3)))
    url = reverse("purchasing-request", args=[request.pk])
    head = logged(client, kitchen, kitchen.chef)
    body = client.get(url, headers=head).json()
    assert (body["priced"], body["estimate"], body["lines"][0]["estimated_price"]) == (
        False,
        None,
        None,
    )
    row = {"stock_item_id": str(kitchen.rice.pk), "quantity": "2", "estimated_price": "99"}
    sent = {"version": body["version"], "lines": [row]}
    done = client.patch(url, sent, content_type="application/json", headers=head)
    assert done.status_code == 200
    assert PurchaseRequestLine.objects.get().estimated_price is None


def test_the_api_goes_from_the_need_to_the_order(client, kitchen):
    request = submitted(kitchen, want(kitchen.rice, 50))
    client.force_login(kitchen.user)
    head = headers(kitchen)

    def post(name, data, *args):
        return client.post(
            reverse(f"purchasing-request-{name}", args=args),
            data,
            content_type="application/json",
            headers=head,
        )

    detail = client.get(reverse("purchasing-request", args=[request.pk]), headers=head).json()
    assert detail["can_answer"] and not detail["mine"]
    grant = [{"id": detail["lines"][0]["id"], "quantity": "25"}]
    done = post("approve", {"version": detail["version"], "lines": grant}, request.pk)
    assert done.json()["lines"][0]["approved_quantity"] == "25.000000"
    (row,) = client.get(reverse("purchasing-request-to-order"), headers=head).json()
    assert (row["left"], row["department"]) == ("25.000000", "Cuisine")
    sent = {"lines": [{"line_id": row["line_id"], "supplier_id": str(kitchen.seller.pk)}]}
    (planned,) = post("plan", sent).json()
    assert (planned["lines"][0]["quantity"], planned["lines"][0]["unit"]) == ("1.000000", "Sac")
    (made,) = post("convert", sent).json()
    order = client.get(reverse("purchasing-order", args=[made["id"]]), headers=head).json()
    assert order["requests"][0]["number"] == request.number
    body = client.get(reverse("purchasing-request", args=[request.pk]), headers=head).json()
    assert (body["status"], body["lines"][0]["ordered"]) == ("en_commande", "25.000000")
    listed = client.get(reverse("purchasing-request-list"), {"q": "riz"}, headers=head).json()
    assert listed["count"] == 1
    assert PurchaseRequestLink.objects.count() == 1


def test_a_draft_of_someone_else_is_not_found(client, kitchen):
    request = drafted(kitchen)
    client.force_login(kitchen.user)
    url = reverse("purchasing-request", args=[request.pk])
    assert client.get(url, headers=headers(kitchen)).status_code == 404


def test_roles_and_catalogue():
    templates = catalogue.TEMPLATES
    for role in ("magasinier", "acheteur", "technicien", "gouvernante", "chef_de_salle"):
        assert "purchase_request.create" in templates[role][1]
        assert "purchase_request.approve" not in templates[role][1]
    assert "purchase_request.create" in templates["cuisine"][1]
    assert "purchase_request.approve" in templates["directeur"][1]

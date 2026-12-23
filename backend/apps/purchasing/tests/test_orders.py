"""Commandes, versions, bon de commande et envoi (Achats, section 5 ; A-L3)."""

import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from django.core import mail
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Approval, AuditLog, DomainEvent, Notification
from apps.core.services import approvals, modules, parameters, rights, roles
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import StockItem
from apps.inventory.services import items, movements, warehouses
from apps.purchasing.models import (
    Department,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderSending,
    PurchaseOrderVersion,
    PurchaseTax,
)
from apps.purchasing.services import lists, order_documents, order_facts, orders, suppliers
from apps.socle.services import money

from .test_suppliers import article, colleague, headers, price, refused, second, sold, supplier

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
KIND = "purchase_order"


@pytest.fixture
def alpha(tenants, settings, tmp_path):
    settings.FILE_STORAGE_ROOT = tmp_path
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        for code in ("inventory", "purchasing"):
            modules.subscribe(code, starts_on=datetime.date(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "purchasing", with_dependencies=True)
        tenant.today = movements.day_of(tenant.establishment.pk)
        tenant.main = tenant.establishment.main_currency
        roles.create_role(
            actor=None, name="Direction", permissions={"purchase_order.approve": None}
        )
        tenant.direction = _role("Direction")
        approvals.set_policy(
            KIND,
            None,
            [{"up_to": None, "steps": [tenant.direction.pk]}],
            version=0,
            actor=rights.for_membership(tenant.membership.pk),
        )
        tenant.boss = colleague(tenant, tenant.direction.code, name="marie")
        tenant.seller = supplier(
            tenant, contacts=[{"name": "Awa", "email": "awa@fournisseur.test", "is_primary": True}]
        )
        tenant.rice = article(tenant, purchase_unit="Sac", purchase_factor=D(25))
        yield tenant


def _role(name):
    from apps.core.models import Role

    return Role.objects.get(name=name)


def line(item, quantity=2, amount=10, **options):
    return {
        "stock_item_id": item.pk,
        "quantity": D(str(quantity)),
        "unit_price": None if amount is None else D(str(amount)),
        **options,
    }


def ordered(tenant, *lines, **options):
    return orders.create(
        establishment_id=tenant.establishment.pk,
        supplier_id=options.pop("supplier_id", tenant.seller.pk),
        lines=lines or [line(tenant.rice)],
        **options,
    )


def now(order):
    return PurchaseOrder.objects.get(pk=order.pk)


def act(action, order, **options):
    return action(order.pk, expected_version=now(order).version, **options)


def answer(tenant, order, outcome="approuve", comment="", member=None):
    member = member or tenant.boss
    waiting = Approval.objects.get(object_id=order.pk, status="en_attente")
    with tenant_context(organisation_id=tenant.organisation.id, user_id=member.user_id):
        return approvals.decide(waiting.pk, outcome, membership_id=member.pk, comment=comment)


def approved(tenant, *lines, **options):
    order = ordered(tenant, *lines, **options)
    act(orders.submit, order)
    answer(tenant, order)
    return now(order)


def sent(tenant, *lines, **options):
    order = approved(tenant, *lines, **options)
    act(order_documents.send, order, channel="telephone")
    return now(order)


def keyed(version):
    """Les lignes d'une version, prêtes à être renvoyées par l'écran."""
    return orders._contents(version)[0]


# Préparer.


def test_a_draft_takes_what_the_supplier_card_says(alpha):
    term = lists.rows(lists.PaymentTerm).get(name="À 30 jours")
    suppliers.update(
        alpha.seller.pk,
        expected_version=alpha.seller.version,
        payment_term_id=term.pk,
        lead_time_days=3,
    )
    order = ordered(alpha)
    version = orders.open_of(order)
    assert (order.status, order.number, order.currency) == ("brouillon", "", alpha.main)
    assert order.contact_email == "awa@fournisseur.test"
    assert version.payment_term == term and version.expected_on == alpha.today + 3 * DAY
    assert version.warehouse.is_default
    row = version.lines.get()
    assert (row.label, row.unit, row.factor) == ("Riz", "Sac", D(25))
    assert version.total == D(20)


def test_the_agreed_price_then_the_last_one_is_proposed(alpha):
    supply = sold(alpha, alpha.seller, alpha.rice, reference="R25")
    assert (
        orders.open_of(ordered(alpha, line(alpha.rice, amount=None))).lines.get().unit_price is None
    )
    approved(alpha, line(alpha.rice, amount=12))
    assert (
        orders.open_of(ordered(alpha, line(alpha.rice, amount=None))).lines.get().unit_price == 12
    )
    supplies_price = price(alpha, supply, 11)
    price(alpha, supply, 9, from_quantity=D(10))
    few = orders.open_of(ordered(alpha, line(alpha.rice, amount=None))).lines.get()
    many = orders.open_of(ordered(alpha, line(alpha.rice, 10, None))).lines.get()
    assert (few.unit_price, many.unit_price, few.reference) == (11, 9, "R25")
    assert supplies_price.pk == supply.pk
    # Un prix saisi garde l'écart visible avec le prix convenu.
    typed = orders.open_of(ordered(alpha, line(alpha.rice, amount=15))).lines.get()
    assert (typed.unit_price, typed.agreed_price) == (15, 11)


def test_no_tax_is_given_and_a_rate_is_copied(alpha):
    assert not PurchaseTax.objects.exists()
    tax = lists.create(PurchaseTax, name="Taxe A", rate=D(10), recoverable=False)
    order = ordered(
        alpha,
        line(alpha.rice, 3, "33.335", discount_percent=D(10), tax_id=tax.pk),
        fees=[{"kind": "transport", "amount": D(5), "tax_id": tax.pk}],
    )
    version = orders.open_of(order)
    # 3 × 33,335 = 100,005, moins 10 % = 90,0045 ; taxe 9,00 ; frais 5 + 0,50.
    assert (version.total_ht, version.total_tax, version.total) == (D(95), D("9.5"), D("104.5"))
    act(orders.submit, order)
    lists.update(PurchaseTax, tax.pk, expected_version=1, rate=D(20))
    assert orders.open_of(order).lines.get().tax_rate == 10


def test_submission_says_all_that_is_missing(alpha):
    order = orders.create(establishment_id=alpha.establishment.pk, supplier_id=alpha.seller.pk)
    assert "au moins une ligne" in refused("COMMANDE_INCOMPLETE", act, orders.submit, order)
    act(
        orders.update,
        order,
        warehouse_id=None,
        lines=[line(alpha.rice, amount=None), {"label": "Plomberie", "quantity": D(1)}],
    )
    said = refused("COMMANDE_INCOMPLETE", act, orders.submit, order)
    assert "dépôt" in said and "Riz, Plomberie" in said and "service pour : Plomberie" in said
    assert now(order).number == "" and not Approval.objects.exists()


def test_a_free_line_names_a_department_of_the_place(alpha):
    names = [row.name for row in lists.departments(alpha.establishment.pk)]
    assert "Cuisine" in names
    kitchen = Department.objects.get(name="Cuisine")
    free = {"label": "Affûtage", "quantity": D(1), "unit_price": D(30), "department_id": kitchen.pk}
    order = ordered(alpha, free, warehouse_id=None)
    act(orders.submit, order)
    assert now(order).status == "en_approbation"
    elsewhere = lists.departments(second(alpha).establishment.pk)[0]
    refused("CHOIX_INCONNU", ordered, alpha, {**free, "department_id": elsewhere.pk})


def test_only_an_available_supplier_receives_an_order(alpha):
    order = ordered(alpha)
    suppliers.block(alpha.seller.pk, reason="Litige")
    refused("FOURNISSEUR_INDISPONIBLE", act, orders.submit, order)
    refused("FOURNISSEUR_INDISPONIBLE", ordered, alpha)
    suppliers.unblock(alpha.seller.pk)
    done = approved(alpha)
    suppliers.block(alpha.seller.pk, reason="Litige")
    refused("FOURNISSEUR_INDISPONIBLE", act, order_documents.send, done, channel="email")


def test_a_draft_can_change_supplier_and_disappear(alpha):
    other = supplier(alpha, "Marsavco", contacts=[{"email": "ventes@marsavco.test"}])
    order = ordered(alpha)
    act(orders.update, order, supplier_id=other.pk)
    assert now(order).supplier == other and now(order).contact_email == "ventes@marsavco.test"
    orders.delete(order.pk)
    assert not PurchaseOrder.objects.exists() and not PurchaseOrderLine.objects.exists()


# Soumettre et approuver.


def test_submission_numbers_freezes_and_asks(alpha):
    order = ordered(alpha)
    act(orders.submit, order)
    order, version = now(order), orders.open_of(order)
    assert order.number.startswith(f"BC-{alpha.establishment.code}-") and order.number.endswith("1")
    assert (order.status, version.status) == ("en_approbation", "en_approbation")
    waiting = Approval.objects.get()
    assert (waiting.object_id, waiting.amount, waiting.title) == (order.pk, 20, "Bralima")
    assert waiting.authors == [str(alpha.user.id)]
    refused("COMMANDE_FIGEE", act, orders.update, order, note="x")
    refused("COMMANDE_FIGEE", orders.delete, order.pk)
    refused("COMMANDE_NON_APPROUVEE", act, order_documents.send, order, channel="telephone")


def test_without_a_circuit_nothing_is_numbered(alpha):
    policy = approvals.ApprovalPolicy.objects.get()
    approvals.remove_policy(
        KIND, None, version=policy.version, actor=rights.for_membership(alpha.membership.pk)
    )
    order = ordered(alpha)
    refused("CIRCUIT_ABSENT", act, orders.submit, order)
    assert now(order).number == "" and orders.open_of(order).status == "brouillon"


def test_the_exchange_rate_is_copied(alpha):
    other = "CDF" if alpha.main != "CDF" else "USD"
    if not money.Currency.objects.filter(code=other).exists():
        money.add_currency(code=other, name=other)
    order = ordered(alpha, line(alpha.rice, 1, 2000), currency=other)
    refused("TAUX_CHANGE_ABSENT", act, orders.submit, order)
    assert now(order).number == ""
    money.add_rate(source=alpha.main, target=other, rate=D(2000))
    act(orders.submit, order)
    money.add_rate(source=alpha.main, target=other, rate=D(1000))
    version = orders.open_of(order)
    assert (version.base_currency, version.base_total) == (alpha.main, 1)
    assert Approval.objects.get().amount == 1


def test_the_author_never_approves(alpha):
    roles.assign(
        actor=None,
        membership_id=alpha.membership.pk,
        role_id=alpha.direction.pk,
        scope="etablissements",
        establishment_ids=[alpha.establishment.pk],
    )
    order = ordered(alpha)
    act(orders.submit, order)
    refused("AUTO_APPROBATION", answer, alpha, order, member=alpha.membership)
    # Qui a corrigé la commande devient aussi son auteur.
    answer(alpha, order, "renvoye", "Prix ?")
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.boss.user_id):
        act(orders.update, order, note="Corrigée")
    act(orders.submit, order)
    refused("AUTO_APPROBATION", answer, alpha, order)


@pytest.mark.parametrize("outcome", ["refuse", "renvoye"])
def test_a_refusal_reopens_the_draft_with_its_number(alpha, outcome):
    order = ordered(alpha)
    act(orders.submit, order)
    number = now(order).number
    answer(alpha, order, outcome, "Trop cher")
    order = now(order)
    assert (order.status, order.number) == ("brouillon", number)
    refused("COMMANDE_FIGEE", orders.delete, order.pk)  # Déjà soumise : elle s'annule.
    act(orders.update, order, lines=[line(alpha.rice, 1)])
    act(orders.submit, order)
    answer(alpha, order)
    order = now(order)
    assert (order.status, order.number) == ("approuvee", number)
    assert orders.current_of(order).number == 1 and Approval.objects.count() == 2


def test_an_approved_version_is_frozen_in_the_database(alpha):
    order = approved(alpha)
    version = orders.current_of(order)
    row = version.lines.get()
    attempts = (
        lambda: PurchaseOrderLine.objects.filter(pk=row.pk).update(quantity=99),
        lambda: PurchaseOrderLine.objects.filter(pk=row.pk).delete(),
        lambda: PurchaseOrderVersion.objects.filter(pk=version.pk).update(total=1),
        lambda: PurchaseOrderVersion.objects.filter(pk=version.pk).update(document=None),
        lambda: PurchaseOrderVersion.objects.filter(pk=version.pk).update(status="brouillon"),
        lambda: PurchaseOrderVersion.objects.filter(pk=version.pk).delete(),
        lambda: PurchaseOrder.objects.filter(pk=order.pk).update(currency="XAF"),
    )
    for attempt in attempts:
        with pytest.raises(DatabaseError), transaction.atomic():
            attempt()


# Modifier une commande approuvée.


def test_the_old_version_stays_valid_until_the_new_one_is_approved(alpha):
    order = sent(alpha)
    first = orders.current_of(order)
    act(orders.revise, order)
    refused("VERSION_EN_ATTENTE", act, orders.revise, order)
    refused("VERSION_EN_ATTENTE", act, orders.close, order, reason="x")
    refused("VERSION_IDENTIQUE", act, orders.submit, order)
    rows = keyed(orders.open_of(order))
    oil = article(alpha, "HUILE", "l")
    act(orders.update, order, lines=[{**rows[0], "quantity": D(5)}, line(oil, 1, 4)])
    act(orders.submit, order)
    assert now(order).status == "envoyee" and orders.current_of(order) == first
    assert Approval.objects.get(status="en_attente").object_version == 2
    answer(alpha, order)
    order, second_one = now(order), orders.current_of(order)
    first.refresh_from_db()
    # À renvoyer au fournisseur ; l'ancienne et son bon restent lisibles.
    assert (order.status, second_one.number, first.status) == ("approuvee", 2, "remplacee")
    assert first.document_id and second_one.document_id != first.document_id
    kept = second_one.lines.get(stock_item=alpha.rice)
    assert kept.line_key == first.lines.get().line_key and kept.quantity == 5


def test_a_revision_keeps_the_packing_and_the_tax_already_approved(alpha):
    tax = lists.create(PurchaseTax, name="Taxe A", rate=D(10), recoverable=True)
    order = approved(alpha, line(alpha.rice, tax_id=tax.pk))
    items.update(
        alpha.rice.pk,
        expected_version=StockItem.objects.get(pk=alpha.rice.pk).version,
        purchase_unit="Sac",
        purchase_factor=D(50),
    )
    lists.update(PurchaseTax, tax.pk, expected_version=1, rate=D(20), status="archive")
    items.set_archived(alpha.rice.pk, True)
    act(orders.revise, order)
    act(orders.update, order, lines=[{**keyed(orders.open_of(order))[0], "quantity": D(3)}])
    row = orders.open_of(order).lines.get()
    assert (row.factor, row.tax_rate, row.quantity) == (25, 10, 3)
    act(orders.submit, order)
    refused("ARTICLE_INCONNU", ordered, alpha)


def test_a_revision_changes_neither_supplier_nor_currency(alpha):
    order = approved(alpha)
    act(orders.revise, order)
    refused("COMMANDE_FIGEE", act, orders.update, order, supplier_id=supplier(alpha, "Autre").pk)
    refused("COMMANDE_FIGEE", act, orders.update, order, currency="EUR")


def test_differences_are_listed_for_the_approver(alpha):
    oil, salt = article(alpha, "HUILE", "l"), article(alpha, "SEL")
    order = approved(alpha, line(alpha.rice), line(oil, 1, 4))
    act(orders.revise, order)
    rows = {row["stock_item_id"]: row for row in keyed(orders.open_of(order))}
    act(
        orders.update,
        order,
        lines=[{**rows[alpha.rice.pk], "unit_price": D(12)}, line(salt, 1, 1)],
        note="Livrer le matin",
    )
    found = orders.differences(orders.current_of(order), orders.open_of(order))
    kinds = {(row["kind"], row["label"]) for row in found}
    assert kinds == {("modifiee", "Riz"), ("ajoutee", "Sel"), ("retiree", "Huile"), ("entete", "")}
    kept = {**rows[alpha.rice.pk], "discount_percent": D(5)}
    act(orders.update, order, lines=[kept, rows[oil.pk]], note="")
    (change,) = orders.differences(orders.current_of(order), orders.open_of(order))
    assert (change["details"], change["before"]) == (["remise"], None)


def test_a_revision_is_dropped_without_touching_the_order(alpha):
    order = sent(alpha)
    act(orders.revise, order)
    orders.drop_revision(order.pk)
    assert order.versions.count() == 1  # Jamais soumise : rien à garder.
    act(orders.revise, order)
    act(orders.update, order, note="Autre")
    act(orders.submit, order)
    orders.drop_revision(order.pk)
    assert order.versions.get(number=2).status == "abandonnee"
    assert Approval.objects.get(object_version=2).status == "annulee"
    assert now(order).status == "envoyee"
    assert "v1" in order_documents.document(now(order))["name"]
    act(orders.revise, order)
    assert orders.open_of(order).number == 3
    refused("COMMANDE_FIGEE", orders.drop_revision, ordered(alpha).pk)


def test_contact_note_and_promised_date_need_no_version(alpha):
    order = sent(alpha)
    act(orders.set_details, order, contact_name="Paul", internal_note="Rappeler lundi")
    act(orders.confirm, order, promised_on=alpha.today + DAY, supplier_reference="F-12")
    act(orders.confirm, order, promised_on=alpha.today + 3 * DAY)
    order = now(order)
    assert (order.contact_name, order.promised_on) == ("Paul", alpha.today + 3 * DAY)
    assert order.first_promised_on == alpha.today + DAY and order.versions.count() == 1
    assert "Rappeler" not in str(AuditLog.objects.filter(action="purchase_order.details").values())


def test_a_stale_screen_is_refused(alpha):
    order = ordered(alpha)
    stale = order.version
    act(orders.update, order, note="x")
    with pytest.raises(VersionConflict):
        orders.submit(order.pk, expected_version=stale)


# Envoyer.


def test_the_email_carries_the_kept_document(alpha):
    order = approved(alpha)
    act(order_documents.send, order, channel="email", message="Merci")
    assert now(order).status == "approuvee"  # Pas encore partie.
    assert order_documents.deliver() == 1 and order_documents.deliver() == 0
    assert now(order).status == "envoyee"
    message = mail.outbox[-1]
    name, content, kind = message.attachments[0]
    assert message.to == ["awa@fournisseur.test"] and order.number in message.subject
    assert "Merci" in message.body and kind == "application/pdf"
    assert content == order_documents.document(order)["pdf"]
    assert DomainEvent.objects.filter(kind="purchasing.order_sent").count() == 1
    trace = AuditLog.objects.get(action="purchase_order.send")
    assert trace.after["other_address"] is False and "awa@" not in str(trace.after)


def test_a_replaced_order_does_not_leave_late(alpha):
    order = approved(alpha)
    act(order_documents.send, order, channel="email", email="autre@fournisseur.test")
    act(orders.cancel, order, reason="Plus besoin")
    assert order_documents.deliver() == 0 and not mail.outbox
    assert PurchaseOrderSending.objects.get().status == "echec"
    # Rien n'est arrivé chez le fournisseur : aucun avis à envoyer.
    assert not orders.notice_due(now(order))


def test_another_channel_is_declared_with_its_day(alpha):
    order = approved(alpha)
    tomorrow = alpha.today + DAY
    refused(
        "DATE_INVALIDE", act, order_documents.send, order, channel="messagerie", sent_on=tomorrow
    )
    act(order_documents.send, order, channel="messagerie")
    row = PurchaseOrderSending.objects.get()
    assert (row.status, row.sent_on, now(order).status) == ("envoye", alpha.today, "envoyee")
    act(orders.set_details, order, contact_email="")
    refused("EMAIL_OBLIGATOIRE", act, order_documents.send, order, channel="email")


def test_the_document_says_project_until_approved(alpha, monkeypatch):
    seen = []
    real = order_documents.pdf.render_order

    def spy(content, letterhead, *, mention=""):
        seen.append((content["number"], content["version"], mention))
        return real(content, letterhead, mention=mention)

    monkeypatch.setattr(order_documents.pdf, "render_order", spy)
    order = ordered(alpha, line(alpha.rice, amount="0.0125"), note="<b>Livrer</b> & attendre")
    assert order_documents.document(order)["pdf"].startswith(b"%PDF")
    act(orders.submit, order)
    order_documents.document(now(order))
    answer(alpha, order)
    first = order_documents.document(now(order))["pdf"]
    assert order_documents.document(now(order))["pdf"] == first
    number = now(order).number
    assert seen == [("", 1, "projet"), (number, 1, "projet"), (number, 1, "")]


# Solder et annuler.


def test_a_cancelled_order_warns_the_supplier_once(alpha):
    order = sent(alpha)
    refused("MOTIF_REQUIS", act, orders.cancel, order, reason=" ")
    act(orders.cancel, order, reason="Chambre fermée")
    order = now(order)
    assert (order.status, order.closing_reason) == ("annulee", "Chambre fermée")
    assert orders.notice_due(order)
    act(order_documents.send, order, channel="email")
    order_documents.deliver()
    assert "annulation" in mail.outbox[-1].subject and mail.outbox[-1].attachments
    assert not orders.notice_due(order)
    refused("AVIS_INUTILE", act, order_documents.send, order, channel="email")
    refused("COMMANDE_FIGEE", act, orders.cancel, order, reason="x")


def test_a_waiting_order_is_cancelled_with_its_request(alpha):
    order = ordered(alpha)
    refused("COMMANDE_NON_SOUMISE", act, orders.cancel, order, reason="x")
    act(orders.submit, order)
    act(orders.cancel, order, reason="Doublon")
    assert Approval.objects.get().status == "annulee"
    assert order.versions.get().status == "abandonnee"


def test_closing_and_what_stays_open(alpha):
    order = approved(alpha)
    place = alpha.establishment.pk
    refused("COMMANDE_NON_ENVOYEE", act, orders.close, order, reason="x")
    assert orders.pending(place) and catalogue.MODULES["purchasing"].blockers(place)
    act(order_documents.send, order, channel="main_propre")
    act(orders.close, order, reason="Livrée")
    assert orders.pending(place) == []
    kinds = set(DomainEvent.objects.values_list("kind", flat=True))
    assert {"purchasing.order_submitted", "purchasing.order_approved"} <= kinds
    assert "purchasing.order_closed" in kinds


def test_late_follows_the_promised_day(alpha):
    order = sent(alpha, expected_on=alpha.today - DAY)
    mine = orders.of_place(alpha.establishment.pk)
    assert list(orders.late(mine, alpha.today)) == [order]
    act(orders.confirm, order, promised_on=alpha.today)
    assert not orders.late(mine, alpha.today).exists()


def test_links_with_the_stock_and_the_supplier_merge(alpha):
    cellar = warehouses.create(establishment_id=alpha.establishment.pk, name="Cave")
    order = approved(alpha, warehouse_id=cellar.pk)
    refused("ELEMENT_UTILISE", warehouses.set_archived, cellar.pk, True)
    with pytest.raises(Refused):
        items.update(alpha.rice.pk, expected_version=alpha.rice.version, unit="l")
    keep = supplier(alpha, "Marsavco")
    suppliers.merge(keep.pk, alpha.seller.pk)
    assert now(order).supplier == keep


# Repères de l'approbateur.


def facts(order):
    order = now(order)
    found = order_facts.of(order, orders.open_of(order))
    return found, {alert["code"]: alert for alert in found["alerts"]}


def test_the_approver_sees_stock_orders_and_price_gaps(alpha):
    supply = sold(alpha, alpha.seller, alpha.rice, minimum=D(3), multiple=D(2))
    price(alpha, supply, 10)
    place = alpha.establishment.pk
    movements.record(
        establishment_id=place,
        operation_id=uuid4(),
        warehouse_id=now(ordered(alpha)).versions.get().warehouse_id,
        kind="entree",
        lines=[{"item_id": alpha.rice.pk, "quantity": D(7), "unit_price": D(1)}],
    )
    approved(alpha, line(alpha.rice, 4, 10))
    order = ordered(alpha, line(alpha.rice, 1, 11))
    found, alerts = facts(order)
    mark = found["marks"][orders.open_of(order).lines.get().line_key]
    assert (mark["stock"], mark["incoming"], mark["increase"]) == (7, 100, D("10.0"))
    assert set(alerts) == {"prix_convenu", "minimum", "multiple"}  # 10 % : pas au-dessus du seuil.
    act(orders.update, order, lines=[line(alpha.rice, 4, "11.10")])
    assert facts(order)[1]["hausse"]["value"] == "11"
    parameters.update(
        "etablissement",
        values={"purchasing.price_alert_percent": 20},
        establishment=alpha.establishment,
    )
    assert "hausse" not in facts(order)[1]


def test_split_orders_are_reported_not_blocked(alpha):
    roles.create_role(actor=None, name="Groupe", permissions={"purchase_order.approve": None})
    approvals.set_policy(
        KIND,
        None,
        [
            {"up_to": D(100), "steps": [alpha.direction.pk]},
            {"up_to": None, "steps": [alpha.direction.pk, _role("Groupe").pk]},
        ],
        version=1,
        actor=rights.for_membership(alpha.membership.pk),
    )
    approved(alpha, line(alpha.rice, 6))
    order = ordered(alpha, line(alpha.rice, 6))
    alert = facts(order)[1]["fractionnement"]
    assert (D(alert["value"]), alert["count"]) == (120, 2)
    act(orders.submit, order)
    assert "fractionnement" in facts(order)[1]
    parameters.update(
        "etablissement",
        values={"purchasing.split_window_days": 0},
        establishment=alpha.establishment,
    )
    assert "fractionnement" not in facts(order)[1]


# API.


def test_prices_are_hidden_from_who_may_not_see_them(alpha, client):
    order = ordered(alpha)
    act(orders.submit, order)
    client.force_login(alpha.boss.user)
    url = reverse("purchasing-order", args=[order.pk])
    body = client.get(url, headers=headers(alpha)).json()
    row = body["versions"][0]["lines"][0]
    assert body["priced"] is False and body["versions"][0]["total"] is None
    assert row["unit_price"] is None and row["quantity"] == "2.000000"
    listed = client.get(reverse("purchasing-order-list"), headers=headers(alpha)).json()
    assert listed["results"][0]["total"] is None
    pdf = client.get(reverse("purchasing-order-pdf", args=[order.pk]), headers=headers(alpha))
    assert pdf.json()["code"] == "DROIT_INSUFFISANT"


def test_the_whole_path_by_the_api(alpha, client):
    client.force_login(alpha.user)
    head = headers(alpha)

    def post(name, order_id, **body):
        response = client.post(
            reverse(f"purchasing-order-{name}", args=[order_id]),
            body,
            content_type="application/json",
            headers=head,
        )
        assert response.status_code == 200, response.content
        return response.json()

    made = client.post(
        reverse("purchasing-order-list"),
        {
            "supplier_id": str(alpha.seller.pk),
            "lines": [
                {"stock_item_id": str(alpha.rice.pk), "quantity": "2", "unit_price": "10.50"}
            ],
        },
        content_type="application/json",
        headers=head,
    ).json()
    assert made["versions"][0]["total"] == "21.00" and made["number"] == ""
    body = post("submit", made["id"], version=made["version"])
    assert body["status"] == "en_approbation" and body["answers"][0]["outcome"] == "en_attente"
    waiting = approvals.for_object(KIND, made["id"]).get()
    assert body["can_answer"] is False  # L'auteur ne répond pas à sa propre demande.
    assert approvals.answerable(waiting, alpha.boss.pk)
    answer(alpha, PurchaseOrder.objects.get())
    body = client.get(reverse("purchasing-order", args=[made["id"]]), headers=head).json()
    assert body["answers"][0]["person"] and body["alerts"] == []
    body = post("send", made["id"], version=body["version"], channel="telephone")
    assert body["versions"][0]["sendings"][0]["sent_by"]
    body = post("revise", made["id"], version=body["version"])
    assert [v["status"] for v in body["versions"]] == ["brouillon", "en_vigueur"]
    listed = client.get(
        reverse("purchasing-order-list"), {"q": "brali", "status": "envoyee"}, headers=head
    ).json()
    assert listed["count"] == 1 and listed["results"][0]["revising"] is True
    pdf = client.get(
        reverse("purchasing-order-pdf", args=[made["id"]]), {"number": 1}, headers=head
    )
    assert pdf.content.startswith(b"%PDF")
    missing = client.get(reverse("purchasing-order", args=[uuid4()]), headers=head)
    assert missing.status_code == 404
    assert Notification.objects.filter(membership=alpha.boss).exists()


def test_an_order_belongs_to_its_establishment(alpha, client):
    order = ordered(alpha)
    other = second(alpha)
    client.force_login(alpha.user)
    url = reverse("purchasing-order", args=[order.pk])
    assert client.get(url, headers=headers(other)).status_code == 404

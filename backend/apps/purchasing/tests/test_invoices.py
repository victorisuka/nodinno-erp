"""Factures fournisseurs : rapprochement, écarts, accord et échéancier (Achats, section 8)."""
# ruff: noqa: F811 — la fixture `alpha` vient des tests des commandes.

import datetime
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.models import AuditLog, DomainEvent, Establishment, Notification, StoredFile
from apps.core.services import parameters, roles
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import StockItem
from apps.purchasing.models import PurchaseInvoice, PurchaseOrder, PurchaseTax
from apps.purchasing.services import (
    follow,
    invoice_facts,
    invoices,
    lists,
    order_documents,
    orders,
    reports,
    suppliers,
)
from apps.socle.models import ExchangeRate
from apps.socle.services import money

from .test_orders import (  # noqa: F401
    _role,
    act,
    alpha,
    answer,
    approved,
    keyed,
    line,
    now,
    ordered,
    sent,
)
from .test_receipts import received, setting, undo
from .test_suppliers import article, colleague, headers, refused, second, supplier

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
PDF = b"%PDF-1.4"


def on(order, quantity, amount, position=0, **options):
    """Une ligne facturée sur la ligne de commande de ce rang."""
    source = list(orders.current_of(order).lines.order_by("position"))[position]
    return {
        "order_id": order.pk,
        "line_key": source.line_key,
        "quantity": D(str(quantity)),
        "unit_price": D(str(amount)),
        **options,
    }


def billed(tenant, *lines, total=None, number="F-1", total_tax=0, file=True, **options):
    if total is None:
        total = sum(row.get("quantity", 1) * row["unit_price"] for row in lines) + total_tax
    options.setdefault("invoiced_on", tenant.today)
    made = invoices.create(
        establishment_id=tenant.establishment.pk,
        supplier_id=options.pop("supplier_id", tenant.seller.pk),
        supplier_number=number,
        currency=options.pop("currency", tenant.main),
        total=D(str(total)),
        total_tax=D(str(total_tax)),
        lines=lines,
        **options,
    )
    if file:
        invoices.attach(made.pk, PDF)
    return fresh(made)


def fresh(invoice):
    return PurchaseInvoice.objects.get(pk=invoice.pk)


def step(action, invoice, **options):
    action(invoice.pk, expected_version=fresh(invoice).version, **options)
    return fresh(invoice)


def matched(tenant, *lines, **options):
    return step(invoices.match, billed(tenant, *lines, **options))


def gaps(invoice):
    return {
        (row.position, kind): (D(gap["net"]), gap["over"])
        for row in invoice.lines.all()
        for kind, gap in row.gaps.items()
    }


def asked(invoice, *kinds, position=1):
    return [{"line_id": invoice.lines.get(position=position).pk, "kinds": list(kinds)}]


def manager(tenant, limit=None, name="lea"):
    role = roles.create_role(
        actor=None,
        name=f"Accord {name}",
        permissions={"supplier_invoice.view": None, "supplier_invoice.accept_variance": limit},
    )
    return colleague(tenant, (role or _role(f"Accord {name}")).code, name=name)


def accept(tenant, invoice, member=None, limit=None, **options):
    user_id = member.user_id if member else tenant.boss.user_id
    with tenant_context(organisation_id=tenant.organisation.id, user_id=user_id):
        return step(
            invoices.accept_variance,
            invoice,
            limit=limit,
            reason=options.pop("reason", "Prix du marché"),
            **options,
        )


# Saisie.


def test_what_is_received_and_not_invoiced_is_proposed(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40, discount_percent=D(10)))
    place = {"supplier_id": alpha.seller.pk, "currency": alpha.main}
    found = invoice_facts.offered(alpha.establishment.pk, **place)
    assert found["receipts"] == [] and found["orders"][0]["lines"][0]["left"] == 0
    receipt = received(alpha, order, 8)
    found = invoice_facts.offered(alpha.establishment.pk, **place)
    assert [row["receipt"].pk for row in found["receipts"]] == [receipt.pk]
    row = found["orders"][0]["lines"][0]
    assert (row["ordered"], row["left"], row["price"]) == (10, 8, 36)
    invoice = billed(alpha, on(order, 5, 36))
    assert invoice_facts.offered(alpha.establishment.pk, **place)["receipts"][0]["lines"][0][
        "quantity"
    ] == D(3)
    # La facture en modification garde ce qu'elle porte déjà.
    found = invoice_facts.offered(alpha.establishment.pk, **place, but=invoice)
    assert found["orders"][0]["lines"][0]["left"] == 8
    assert invoice_facts.offered(alpha.establishment.pk, **{**place, "currency": "XXX"}) == {
        "receipts": [],
        "orders": [],
    }


def test_the_due_date_follows_the_terms_and_may_be_changed(alpha):
    term = lists.rows(lists.PaymentTerm).get(name="À 30 jours fin de mois")
    assert invoices.due_date(term, datetime.date(2030, 1, 15)) == datetime.date(2030, 2, 28)
    assert invoices.due_date(term, datetime.date(2030, 1, 1)) == datetime.date(2030, 1, 31)
    suppliers.update(
        alpha.seller.pk, expected_version=alpha.seller.version, payment_term_id=term.pk
    )
    order = sent(alpha, line(alpha.rice))
    day = alpha.today - 20 * DAY
    invoice = billed(alpha, on(order, 2, 10), invoiced_on=day)
    assert invoice.due_on == invoices.due_date(term, day)
    moved = step(invoices.update, invoice, invoiced_on=day + DAY)
    assert moved.due_on == invoices.due_date(term, day + DAY)
    assert step(invoices.update, invoice, due_on=alpha.today).due_on == alpha.today
    refused("DATE_INVALIDE", step, invoices.update, invoice, due_on=day - DAY)
    refused("DATE_INVALIDE", step, invoices.update, invoice, invoiced_on=alpha.today + DAY)


def test_a_supplier_number_is_entered_once(alpha):
    order = sent(alpha, line(alpha.rice))
    first = billed(alpha, on(order, 1, 10), number=" fa  12 ")
    assert first.supplier_number == "FA 12"
    refused("FACTURE_EN_DOUBLE", billed, alpha, on(order, 1, 10), number="Fa 12")
    refused("NUMERO_OBLIGATOIRE", billed, alpha, on(order, 1, 10), number="  ")
    other = supplier(alpha, "Regideso")
    assert billed(alpha, supplier_id=other.pk, number="FA 12", total=5)
    step(invoices.reject, first, reason="Mauvais client")
    # Rejetée, elle libère son numéro ; elle ne change plus.
    assert billed(alpha, on(order, 1, 10), number="FA 12")
    refused("FACTURE_FIGEE", step, invoices.update, first, note="x")


def test_lines_belong_to_the_supplier_and_to_the_currency(alpha):
    order = sent(alpha, line(alpha.rice))
    other = supplier(alpha, "Regideso")
    refused("CHOIX_INCONNU", billed, alpha, on(order, 1, 10), supplier_id=other.pk)
    refused("DEVISE_DIFFERENTE", billed, alpha, on(order, 1, 10), currency="CDF")
    wrong = {**on(order, 1, 10), "line_key": other.pk}
    refused("LIGNE_INCONNUE", billed, alpha, wrong)
    refused("LIBELLE_OBLIGATOIRE", billed, alpha, {"unit_price": D(3)})
    draft = {**wrong, "order_id": ordered(alpha).pk}
    refused("CHOIX_INCONNU", billed, alpha, draft)
    refused("MONTANT_INVALIDE", billed, alpha, on(order, 1, 10), total=0)
    refused("MONTANT_INVALIDE", billed, alpha, on(order, 1, 10), total=5, total_tax=6)
    refused("QUANTITE_INVALIDE", billed, alpha, on(order, 1, 10) | {"quantity": D(-1)}, total=1)
    place = second(alpha)
    refused(
        "FOURNISSEUR_INDISPONIBLE",
        invoices.create,
        establishment_id=place.establishment.pk,
        supplier_id=alpha.seller.pk,
        supplier_number="F",
        currency="USD",
        invoiced_on=alpha.today,
        total=D(1),
        total_tax=D(0),
    )


def test_an_entry_never_matched_is_deleted_with_its_file(alpha):
    order = sent(alpha, line(alpha.rice))
    invoice = billed(alpha, on(order, 1, 10))
    invoices.attach(invoice.pk, PDF)
    assert StoredFile.objects.filter(name__startswith="facture-fournisseur").count() == 1
    invoices.delete(invoice.pk)
    assert not PurchaseInvoice.objects.exists()
    assert not StoredFile.objects.filter(name__startswith="facture-fournisseur").exists()
    kept = matched(alpha, on(order, 1, 10))
    refused("FACTURE_FIGEE", invoices.delete, kept.pk)


# Rapprochement.


def test_a_conforming_invoice_becomes_payable_and_frozen(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 40))
    assert (invoice.status, gaps(invoice)) == ("saisie", {})
    row = invoice.lines.get()
    assert (row.expected_quantity, row.expected_price, row.matched) == (10, 40, 250)
    invoice = step(invoices.approve, invoice)
    assert (invoice.status, invoice.disputed, invoice.exchange_rate) == ("bonne_a_payer", 0, 1)
    assert invoice.approved_by_id == alpha.user.id
    event = DomainEvent.objects.get(kind="purchasing.supplier_invoice_approved")
    assert event.payload["accepted_variance"] == "0.00" and event.payload["total"] == "400.00"
    assert AuditLog.objects.filter(action="supplier_invoice.approve").exists()
    for action, options in (
        (invoices.update, {"note": "x"}),
        (invoices.match, {}),
        (invoices.reject, {"reason": "x"}),
    ):
        refused("FACTURE_FIGEE", step, action, invoice, **options)
    refused("FACTURE_FIGEE", invoices.attach, invoice.pk, PDF)
    # La base refuse aussi (RG-FFO-04).
    rows = PurchaseInvoice.objects.filter(pk=invoice.pk)
    for change in (
        lambda: rows.update(total=1),
        lambda: rows.update(status="saisie"),
        lambda: rows.update(status="rejetee"),
        lambda: invoice.lines.update(quantity=1),
        lambda: invoice.lines.all().delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_the_example_of_the_specification(alpha):
    """10 commandés à 40, 8 reçus, 10 facturés à 42 : 84 de quantité, 16 de prix."""
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 8)
    invoice = matched(alpha, on(order, 10, 42))
    assert invoice.status == "en_ecart"
    assert gaps(invoice) == {(1, "quantite"): (84, True), (1, "prix"): (16, True)}
    refused("ECART_NON_ACCEPTE", step, invoices.approve, invoice)
    # Personne n'accepte de payer ce qui n'est pas reçu.
    refused("ECART_NON_ACCEPTE", accept, alpha, invoice)
    invoice = accept(alpha, invoice, credits=asked(invoice, "quantite"))
    assert (invoice.status, invoice.disputed) == ("bonne_a_payer", 84)
    assert (invoice.variance_by_id, invoice.variance_reason) == (
        alpha.boss.user_id,
        "Prix du marché",
    )
    payload = DomainEvent.objects.get(kind="purchasing.supplier_invoice_approved").payload
    assert (payload["disputed"], payload["accepted_variance"]) == ("84.00", "16.00")
    # Le stock garde le prix de la commande.
    assert StockItem.objects.get(pk=alpha.rice.pk).average_cost == D("1.6")


def test_every_gap_may_wait_for_a_credit(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 8)
    invoice = matched(alpha, on(order, 10, 42))
    refused("CHOIX_INCONNU", step, invoices.approve, invoice, credits=asked(invoice, "taxe"))
    invoice = step(invoices.approve, invoice, credits=asked(invoice, "quantite", "prix"))
    assert (invoice.status, invoice.disputed, invoice.variance_by) == ("bonne_a_payer", 100, None)
    # Les deux sacs jamais reçus restent à facturer s'ils arrivent.
    received(alpha, now(order), 2)
    again = matched(alpha, on(order, 2, 40), number="F-2")
    assert again.status == "saisie"


def test_what_is_received_is_invoiced_once(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    step(invoices.approve, matched(alpha, on(order, 6, 40)))
    invoice = matched(alpha, on(order, 6, 40), number="F-2")
    assert gaps(invoice) == {(1, "quantite"): (80, True)}
    assert invoice.lines.get().expected_quantity == 4
    # Deux lignes sur le même article se partagent ce qui est reçu.
    step(invoices.reject, invoice, reason="Erreur")
    invoice = matched(alpha, on(order, 3, 40), on(order, 3, 40), number="F-3")
    assert gaps(invoice) == {(2, "quantite"): (80, True)}


def test_the_first_invoice_entered_comes_first(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    first = matched(alpha, on(order, 10, 40))
    late = matched(alpha, on(order, 10, 40), number="F-2")
    assert (first.status, late.status) == ("saisie", "en_ecart")
    # La première rejetée, la seconde se recalcule seule.
    step(invoices.reject, first, reason="Doublon")
    assert fresh(late).status == "saisie"


def test_an_invoice_before_the_goods_waits_for_them(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    invoice = matched(alpha, on(order, 10, 40))
    assert gaps(invoice) == {(1, "quantite"): (400, True)}
    refused("RIEN_A_PAYER", step, invoices.approve, invoice, credits=asked(invoice, "quantite"))
    received(alpha, order, 4)
    assert fresh(invoice).status == "en_ecart"
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.boss.user_id):
        received(alpha, now(order), 6)
    assert (fresh(invoice).status, gaps(fresh(invoice))) == ("saisie", {})
    assert Notification.objects.filter(kind="supplier_invoice.ready").count() == 1


def test_a_receipt_covered_by_a_payable_invoice_stays(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    first = received(alpha, order, 6)
    last = received(alpha, now(order), 4)
    invoice = matched(alpha, on(order, 6, 40))
    undo(last)
    assert fresh(invoice).status == "saisie"
    undo(first)
    assert fresh(invoice).status == "en_ecart"
    received(alpha, now(order), 6)
    step(invoices.approve, invoice)
    receipt = order.receipts.get(status="validee")
    refused("RECEPTION_DEJA_FACTUREE", undo, receipt)


def test_a_lower_price_needs_nobody(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 38))
    assert (invoice.status, gaps(invoice)) == ("saisie", {(1, "prix"): (-20, False)})
    assert step(invoices.approve, invoice).status == "bonne_a_payer"


def test_two_errors_do_not_cancel_out(alpha):
    oil = article(alpha, "HUILE", "l")
    order = sent(alpha, line(alpha.rice, 10, 40), line(oil, 10, 40))
    received(alpha, order, 10, 10)
    invoice = matched(alpha, on(order, 10, 38), on(order, 10, 42, 1))
    assert invoice.status == "en_ecart"
    assert gaps(invoice) == {(1, "prix"): (-20, False), (2, "prix"): (20, True)}


def test_a_small_gap_respects_the_percentage_and_the_amount(alpha):
    order = sent(alpha, line(alpha.rice, 10, 100))
    received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 102))
    # Montant maximal à zéro : tout écart demande un accord.
    assert invoice.status == "en_ecart"
    setting(alpha, "invoice_tolerance_amount", 20)
    assert step(invoices.match, invoice).status == "saisie"
    setting(alpha, "invoice_tolerance_amount", 19)
    assert step(invoices.match, invoice).status == "en_ecart"
    setting(alpha, "invoice_tolerance_amount", 1000)
    setting(alpha, "invoice_tolerance_percent", 1)
    assert step(invoices.match, invoice).status == "en_ecart"


def test_taxes_and_fees_are_compared(alpha):
    tax = lists.create(PurchaseTax, name="Taxe A", rate=D(10), recoverable=True)
    high = lists.create(PurchaseTax, name="Taxe B", rate=D(16), recoverable=True)
    order = sent(
        alpha,
        line(alpha.rice, 10, 40, tax_id=tax.pk),
        fees=[{"kind": "transport", "amount": D(20), "tax_id": None}],
    )
    received(alpha, order, 10)
    charge = {"order_id": order.pk, "fee_kind": "transport", "unit_price": D(20)}
    good = matched(alpha, on(order, 10, 40, tax_id=tax.pk), charge, total=460, total_tax=40)
    assert (good.status, gaps(good)) == ("saisie", {})
    step(invoices.reject, good, reason="Essai")
    invoice = matched(
        alpha,
        on(order, 10, 40, tax_id=high.pk),
        {**charge, "unit_price": D(25)},
        total=489,
        total_tax=64,
    )
    assert gaps(invoice) == {(1, "taxe"): (24, True), (2, "frais"): (5, True)}
    invoice = step(
        invoices.approve,
        invoice,
        credits=[*asked(invoice, "taxe"), *asked(invoice, "frais", position=2)],
    )
    assert invoice.disputed == 29
    # Les frais ne se facturent qu'une fois.
    again = matched(alpha, charge, number="F-2")
    assert gaps(again) == {(1, "frais"): (20, True)}


def test_a_line_nobody_ordered_only_waits_for_a_credit(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 40), {"label": "Palette", "unit_price": D(15)})
    assert gaps(invoice) == {(2, "sans_commande"): (15, True)}
    refused("ECART_NON_ACCEPTE", accept, alpha, invoice)
    credits = asked(invoice, "sans_commande", position=2)
    assert step(invoices.approve, invoice, credits=credits).disputed == 15


def test_the_lines_must_add_up_to_the_document(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = billed(alpha, on(order, 10, 40), total="400.02")
    refused("TOTAL_DIFFERENT", step, invoices.match, invoice)
    step(invoices.update, invoice, total=D("400.01"))
    step(invoices.match, invoice)
    bare = billed(alpha, on(order, 1, 40), number="F-2", file=False)
    refused("DOCUMENT_OBLIGATOIRE", step, invoices.match, bare)
    empty = billed(alpha, number="F-3", total=5)
    refused("TOTAL_DIFFERENT", step, invoices.match, empty)


def test_two_versions_of_an_order_keep_their_prices(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 5)
    act(orders.revise, order)
    rows = keyed(orders.open_of(now(order)))
    rows[0]["unit_price"] = D(50)
    act(orders.update, order, lines=rows)
    act(orders.submit, order)
    answer(alpha, order)
    act(order_documents.send, order, channel="telephone")
    received(alpha, now(order), 5)
    invoice = matched(alpha, on(now(order), 10, 45))
    assert (invoice.lines.get().expected_price, gaps(invoice)) == (45, {})


# Accord et blocage.


def test_the_person_who_entered_it_accepts_nothing(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 42))
    refused(
        "AUTO_APPROBATION",
        step,
        invoices.accept_variance,
        invoice,
        reason="Oui",
        limit=None,
    )
    refused("AUCUN_RESPONSABLE", step, invoices.ask, invoice)
    manager(alpha, limit=19, name="noe")
    assert "20.00" in refused("AUCUN_RESPONSABLE", step, invoices.ask, invoice)
    member = manager(alpha)
    assert step(invoices.ask, invoice).asked_at
    assert Notification.objects.filter(
        membership=member, kind="supplier_invoice.variance_asked"
    ).exists()
    refused("PLAFOND_DEPASSE", accept, alpha, invoice, member, limit=D(19))
    refused("MOTIF_REQUIS", accept, alpha, invoice, member, reason=" ")
    # Qui modifie la facture en devient l'auteur aussi.
    with tenant_context(organisation_id=alpha.organisation.id, user_id=member.user_id):
        step(invoices.update, invoice, note="Vue")
        step(invoices.match, invoice)
    refused("AUTO_APPROBATION", accept, alpha, invoice, member)
    assert accept(alpha, invoice, limit=D(20)).status == "bonne_a_payer"
    assert Notification.objects.filter(kind="supplier_invoice.accepted").count() == 1


def test_nothing_to_accept_and_nothing_unmatched(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = billed(alpha, on(order, 10, 40))
    refused("RAPPROCHEMENT_REQUIS", step, invoices.approve, invoice)
    step(invoices.match, invoice)
    refused("ACCORD_INUTILE", accept, alpha, invoice)
    with pytest.raises(VersionConflict):
        invoices.approve(invoice.pk, expected_version=0)


def test_a_blocked_supplier_makes_its_invoices_wait(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    suppliers.block(alpha.seller.pk, reason="Litige", invoices=True)
    invoice = matched(alpha, on(order, 10, 40))
    assert "Litige" in refused("FOURNISSEUR_BLOQUE", step, invoices.approve, invoice)


def test_a_conforming_invoice_may_pass_alone(alpha):
    parameters.update("organisation", values={"purchasing.invoice_auto_approve": True})
    order = sent(alpha, line(alpha.rice, 10, 40))
    invoice = matched(alpha, on(order, 10, 40))
    assert invoice.status == "en_ecart"
    received(alpha, order, 10)
    invoice = fresh(invoice)
    assert (invoice.status, invoice.approved_by) == ("bonne_a_payer", None)


def test_the_rate_is_the_one_of_the_invoice(alpha):
    other = "CDF" if alpha.main != "CDF" else "USD"
    ExchangeRate.objects.all().delete()
    money.add_rate(source=other, target=alpha.main, rate=D("0.5"))
    order = sent(alpha, line(alpha.rice, 10, 40), currency=other)
    received(alpha, order, 10)
    money.add_rate(source=other, target=alpha.main, rate=D("0.6"))
    invoice = step(invoices.approve, matched(alpha, on(order, 10, 40), currency=other))
    assert (invoice.exchange_rate, invoice.base_currency) == (D("0.6"), alpha.main)
    # 400 reçus à 0,5 et facturés à 0,6 : la différence va à la comptabilité.
    payload = DomainEvent.objects.get(kind="purchasing.supplier_invoice_approved").payload
    assert D(payload["exchange_gap"]) == 40


# Règlement, commande, fusion.


def test_a_payment_is_only_written_down(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 40))
    paid = {"paid_on": alpha.today, "method": "virement"}
    refused("FACTURE_FIGEE", step, invoices.record_payment, invoice, **paid)
    step(invoices.approve, invoice)
    late = {**paid, "paid_on": alpha.today + DAY}
    refused("DATE_INVALIDE", step, invoices.record_payment, invoice, **late)
    done = step(invoices.record_payment, invoice, **paid, reference=" V-9 ")
    assert (done.status, done.payment_reference) == ("payee", "V-9")
    assert invoice_facts.schedule(alpha.establishment)["rows"] == []
    done = step(invoices.cancel_payment, invoice, reason="Erreur")
    assert (done.status, done.paid_on, done.payment_method) == ("bonne_a_payer", None, "")
    assert len(invoice_facts.schedule(alpha.establishment)["rows"]) == 1


def test_an_order_shows_how_far_it_is_invoiced(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    assert invoice_facts.progress_of(order) == "aucune"
    received(alpha, order, 10)
    first = billed(alpha, on(order, 4, 40))
    assert invoice_facts.progress_of(order) == "partielle"
    billed(alpha, on(order, 6, 40), number="F-2")
    assert invoice_facts.progress_of(order) == "complete"
    step(invoices.reject, first, reason="Erreur")
    assert invoice_facts.progress_of(order) == "partielle"


def test_open_invoices_hold_the_module(alpha):
    order = sent(alpha, line(alpha.rice))
    received(alpha, order, 2)
    PurchaseOrder.objects.filter(pk=order.pk).update(status="soldee")
    place = alpha.establishment.pk
    assert catalogue.MODULES["purchasing"].blockers(place) == []
    billed(alpha, on(order, 2, 10))
    assert catalogue.MODULES["purchasing"].blockers(place) == [
        "1 facture(s) fournisseur à contrôler"
    ]


def test_invoices_follow_a_merged_supplier(alpha):
    order = sent(alpha, line(alpha.rice))
    received(alpha, order, 2)
    invoice = step(invoices.approve, matched(alpha, on(order, 2, 10)))
    keep = supplier(alpha, "Regideso")
    twin = billed(alpha, supplier_id=keep.pk, total=5)
    refused("FACTURE_EN_DOUBLE", suppliers.merge, keep.pk, alpha.seller.pk)
    invoices.delete(twin.pk)
    suppliers.merge(keep.pk, alpha.seller.pk)
    assert fresh(invoice).supplier_id == keep.pk


def test_a_direct_purchase_is_never_invoiced(alpha):
    order = sent(alpha, line(alpha.rice))
    received(alpha, order, 2)
    PurchaseOrder.objects.filter(pk=order.pk).update(direct=True)
    place = {"supplier_id": alpha.seller.pk, "currency": alpha.main}
    assert invoice_facts.offered(alpha.establishment.pk, **place)["orders"] == []
    refused("CHOIX_INCONNU", billed, alpha, on(order, 2, 10))


# Tableau de bord et rapports.


def test_the_board_and_the_reports_tell_what_is_left(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 8)
    place = Establishment.objects.get(pk=alpha.establishment.pk)
    found = reports.of_period(place.pk, start=alpha.today, end=alpha.today)
    assert [(row["quantity"], row["value"]) for row in found["not_invoiced"]] == [(8, 320)]
    invoice = matched(alpha, on(order, 10, 42), invoiced_on=alpha.today - 3 * DAY)
    row = follow.board(place.pk)["invoices"][0]
    assert (row["number"], row["days"], row["amount"]) == ("F-1", 3, 100)
    found = reports.of_period(place.pk, start=alpha.today - 5 * DAY, end=alpha.today)
    assert found["not_invoiced"][0]["checking"]
    assert {row["outcome"] for row in found["variances"]} == {"en_litige"}
    accept(alpha, invoice, credits=asked(invoice, "quantite"))
    found = reports.of_period(place.pk, start=alpha.today - 5 * DAY, end=alpha.today)
    assert found["not_invoiced"] == []
    assert {row["kind"]: row["outcome"] for row in found["variances"]} == {
        "quantite": "avoir",
        "prix": "accepte",
    }
    assert any(row["accepted_by"] and row["reason"] for row in found["variances"])
    schedule = found["schedule"]
    assert (schedule["rows"][0]["amount"], schedule["rows"][0]["days"]) == (336, 3)
    assert schedule["totals"] == [{"currency": alpha.main, "amount": 336, "late": 336}]
    # À la veille, rien n'était reçu.
    assert invoice_facts.not_invoiced(place, alpha.today - DAY) == []


def test_not_invoiced_ignores_what_was_reversed(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    undo(received(alpha, order, 8))
    assert invoice_facts.not_invoiced(alpha.establishment, alpha.today) == []


# Par l'API.


def test_the_whole_way_through_the_api(client, alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 8)
    client.force_login(alpha.user)
    head = headers(alpha)
    base = reverse("purchasing-invoice-list")

    def post(path, data):
        return client.post(base + path, data, content_type="application/json", headers=head)

    assert client.get(f"{base}/setup", headers=head).json()["main_currency"] == alpha.main
    found = client.get(
        f"{base}/billable",
        {"supplier": str(alpha.seller.pk), "currency": alpha.main},
        headers=head,
    ).json()
    source = found["orders"][0]["lines"][0]
    assert (source["left"], source["stock_unit"]) == ("8.000000", "kg")
    made = post(
        "",
        {
            "supplier_id": str(alpha.seller.pk),
            "supplier_number": "F-9",
            "currency": alpha.main,
            "invoiced_on": alpha.today.isoformat(),
            "total": "420.00",
            "total_tax": "0",
            "lines": [
                {
                    "order_id": str(order.pk),
                    "line_key": source["line_key"],
                    "quantity": "10",
                    "unit_price": "42",
                }
            ],
        },
    )
    assert made.status_code == 201, made.content
    one = f"/{made.json()['id']}"
    file = SimpleUploadedFile("f.pdf", PDF, "application/pdf")
    done = client.post(f"{base}{one}/file", {"file": file}, headers=head).json()
    assert done["file_type"] == "application/pdf" and done["written"]["balanced"]
    paper = client.get(f"{base}{one}/file", headers=head)
    assert paper.content == PDF and "attachment" in paper["Content-Disposition"]
    body = post(f"{one}/match", {"version": done["version"]}).json()
    assert body["status"] == "en_ecart" and not body["can_accept"]
    assert {gap["kind"]: gap["net"] for gap in body["lines"][0]["gaps"]} == {
        "quantite": "84.00",
        "prix": "16.00",
    }
    credits = [{"line_id": body["lines"][0]["id"], "kinds": ["quantite", "prix"]}]
    body = post(f"{one}/approve", {"version": body["version"], "credits": credits}).json()
    assert (body["status"], body["disputed"], body["payable"]) == (
        "bonne_a_payer",
        "100.00",
        "320.00",
    )
    listed = client.get(base, {"status": "bonne_a_payer"}, headers=head).json()
    assert listed["count"] == 1 and listed["results"][0]["payable"] == "320.00"
    assert client.get(base, {"q": "zzz"}, headers=head).json()["count"] == 0
    shown = client.get(reverse("purchasing-order", args=[order.pk]), headers=head).json()
    assert shown["invoiced"] == "partielle" and shown["invoices"][0]["number"] == "F-9"


def test_the_ceiling_comes_from_the_role(client, alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 42))
    client.force_login(manager(alpha, limit=10).user)
    path = reverse("purchasing-invoice-accept", args=[invoice.pk])
    body = {"version": invoice.version, "reason": "Marché"}
    options = {"content_type": "application/json", "headers": headers(alpha)}
    answered = client.post(path, body, **options)
    assert answered.json()["code"] == "PLAFOND_DEPASSE", answered.content
    client.force_login(manager(alpha, limit=20, name="noe").user)
    assert client.post(path, body, **options).json()["status"] == "bonne_a_payer"


def test_orders_still_commit_what_no_invoice_covers(alpha):
    """Pour la prévision de trésorerie : la commande, moins ses factures contrôlées."""
    from apps.inventory.services import movements
    from apps.purchasing.services import commitments

    place, today = alpha.establishment.pk, movements.day_of(alpha.establishment.pk)
    assert commitments.open_orders(place, today) == []
    order = sent(alpha, line(alpha.rice, 10, 40))
    assert [row.amount for row in commitments.open_orders(place, today)] == [400]
    received(alpha, order, 6)
    invoice = matched(alpha, on(order, 6, 40))  # Saisie, pas encore bonne à payer.
    assert [row.amount for row in commitments.open_orders(place, today)] == [400]
    step(invoices.approve, invoice)
    left = commitments.open_orders(place, today)
    assert [(row.amount, row.currency) for row in left] == [(160, order.currency)]
    assert left[0].due_on >= today

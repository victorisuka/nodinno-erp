"""Caisses, espèces, rendu de monnaie et bons cadeaux (Socle, sections 6.6 et 7, lot L6)."""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Membership, Role, User
from apps.core.services import accounts, roles
from apps.socle import pdf
from apps.socle.models import CashMovement, GiftCardUse
from apps.socle.services import cash, cash_reports, gift_cards, money, payments

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


def register(tenant, code="C1", currencies=("USD", "CDF")):
    return cash.add_register(
        establishment_id=tenant.establishment.pk,
        code=code,
        name=code,
        currency=currencies[0],
        currencies=list(currencies),
    )


def opened(tenant, floats=None, code="C1"):
    return cash.open(
        register(tenant, code).pk, user_id=tenant.user.pk, floats=floats or {"USD": 50}
    )


def method(tenant, code, kind, currency="USD"):
    return payments.add_method(
        establishment_id=tenant.establishment.pk,
        code=code,
        name=code,
        kind=kind,
        currency=currency,
    )


def pay(tenant, amount, via, invoice=None, **options):
    payment, _ = payments.record(
        establishment_id=tenant.establishment.pk,
        customer_id=tenant.customer.pk,
        method_id=via.pk,
        amount=amount,
        idempotency_key=str(uuid.uuid4()),
        allocations=[{"invoice_id": invoice.pk}] if invoice else None,
        **options,
    )
    return payment


def colleague(name="dir"):
    membership, _ = accounts.create_local_account(username=name, first_name=name, last_name="X")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="directeur").pk,
        scope="organisation",
    )
    return membership.user_id


def counts(session):
    return {c.currency: c for c in session.counts.all()}


# Ouverture (7.4, RG-CAI-01, 02, 04).


def test_one_session_per_register_and_per_cashier(alpha):
    session = opened(alpha)
    assert counts(session)["USD"].opening_float == D(50)
    other = colleague()
    with pytest.raises(Refused) as error:
        cash.open(session.register_id, user_id=other)
    assert error.value.detail.code == "CAISSE_DEJA_OUVERTE"
    assert "Test" in str(error.value.detail)  # Le nom du caissier qui la tient.
    refused("SESSION_DEJA_OUVERTE", cash.open, register(alpha, "C2").pk, user_id=alpha.user.pk)
    refused(
        "MONTANT_INVALIDE",
        cash.open,
        register(alpha, "C3").pk,
        user_id=other,
        floats={"USD": -1},
    )


# Espèces et rendu de monnaie (RG-PAI-03, RG-PAI-04, RG-DEV-04).


def test_cash_needs_the_cashier_s_open_session(alpha):
    especes = method(alpha, "ESP", "especes")
    refused("CAISSE_FERMEE", pay, alpha, 10, especes)
    session = opened(alpha)
    payment = pay(alpha, 116, especes, alpha.invoice, tendered=120)
    assert payment.cash_session_id == session.pk
    assert payment.details == {"tendered": "120.00", "change": "4.00", "change_currency": "USD"}
    assert cash.expected(session) == {"USD": D(50) + D(120) - D(4), "CDF": D(0)}


def test_change_in_another_currency(alpha):
    money.add_rate(source="USD", target="CDF", rate=D(2850))
    session = opened(alpha, {"USD": 50, "CDF": 20000})
    especes = method(alpha, "ESP", "especes")
    pay(alpha, 116, especes, alpha.invoice, tendered=120, change_currency="CDF")
    assert cash.expected(session) == {"USD": D(170), "CDF": D(20000) - D(11400)}
    refused("MONTANT_REMIS_INSUFFISANT", pay, alpha, 50, especes, tendered=40)
    refused("RENDU_IMPOSSIBLE", pay, alpha, 50, alpha.payment_method, tendered=60)


def test_cash_refund_leaves_the_drawer(alpha):
    session = opened(alpha)
    especes = method(alpha, "ESP", "especes")
    payment = pay(alpha, 30, especes)
    payments.refund(
        payment.pk, amount=10, reason="Annulation", idempotency_key="r1", user_id=alpha.user.pk
    )
    assert cash.expected(session)["USD"] == D(50) + D(30) - D(10)


def test_cash_reversal_needs_the_session_still_open(alpha):
    session = opened(alpha)
    especes = method(alpha, "ESP", "especes")
    payment = pay(alpha, 116, especes, alpha.invoice, tendered=120)
    payments.reverse(payment.pk, reason="Erreur de saisie", idempotency_key="rv1")
    assert cash.expected(session)["USD"] == D(50)
    other = pay(alpha, 10, especes)
    cash.start_closing(session.pk, user_id=alpha.user.pk)
    refused(
        "CONTREPASSATION_IMPOSSIBLE",
        payments.reverse,
        other.pk,
        reason="Trop tard",
        idempotency_key="rv2",
    )


# Mouvements (RG-CAI-03, RG-CAI-08).


def movement(tenant, session, kind, amount, **options):
    return cash.add_movement(
        session.pk,
        user_id=tenant.user.pk,
        kind=kind,
        amount=amount,
        currency="USD",
        key=str(uuid.uuid4()),
        **options,
    )


def test_petty_cash_rules(alpha):
    session = opened(alpha)
    movement(alpha, session, "depot", 20)
    refused("MOTIF_OBLIGATOIRE", movement, alpha, session, "retrait", 10)
    refused("JUSTIFICATIF_OBLIGATOIRE", movement, alpha, session, "depense", 60, reason="Gaz")
    movement(alpha, session, "depense", 60, reason="Gaz", reference="Facture 77")
    assert cash.expected(session)["USD"] == D(50) + D(20) - D(60)
    refused(
        "SESSION_D_UN_AUTRE",
        cash.add_movement,
        session.pk,
        user_id=colleague(),
        kind="depot",
        amount=1,
        currency="USD",
        key="k1",
    )


def test_no_movement_once_closing(alpha):
    session = opened(alpha)
    cash.start_closing(session.pk, user_id=alpha.user.pk)
    refused("CAISSE_FERMEE", movement, alpha, session, "depot", 5)
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        CashMovement.objects.create(session=session, kind="depot", amount=5, currency="USD")
    assert "CAISSE_FERMEE" in str(error.value)


def test_a_movement_never_changes(alpha):
    session = opened(alpha)
    movement(alpha, session, "depot", 5)
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE socle_cashmovement SET amount = 1 WHERE session_id = %s", [session.pk]
            )
    assert "CAISSE_IMMUABLE" in str(error.value)


# Clôture, écart et validation (9.5, RG-CAI-05, 06, 09).


def test_close_with_a_discrepancy_then_validate(alpha):
    session = opened(alpha)
    especes = method(alpha, "ESP", "especes")
    pay(alpha, 30, especes)
    refused(
        "COMPTAGE_INCOMPLET", cash.close, session.pk, user_id=alpha.user.pk, counted={"USD": 80}
    )
    refused(
        "ECART_MOTIF_OBLIGATOIRE",
        cash.close,
        session.pk,
        user_id=alpha.user.pk,
        counted={"USD": 70, "CDF": 0},
    )
    session = cash.close(
        session.pk, user_id=alpha.user.pk, counted={"USD": 70, "CDF": 0}, reason="Erreur de rendu"
    )
    usd = counts(session)["USD"]
    assert (session.status, usd.expected, usd.counted, usd.difference) == (
        "fermee",
        D(80),
        D(70),
        D(-10),
    )
    refused("SEPARATION_DES_TACHES", cash.validate, session.pk, user_id=alpha.user.pk)
    session = cash.validate(session.pk, user_id=colleague(), note="Vu")
    assert session.status == "validee"
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE socle_cashsession SET discrepancy_reason = 'x' WHERE id = %s",
                [session.pk],
            )
    assert "CAISSE_IMMUABLE" in str(error.value)


def test_small_discrepancy_needs_no_reason(alpha):
    session = opened(alpha)
    session = cash.close(session.pk, user_id=alpha.user.pk, counted={"USD": 48, "CDF": 0})
    assert counts(session)["USD"].difference == D(-2)


def test_handover_takes_the_previous_count(alpha):
    session = opened(alpha)
    cash.close(session.pk, user_id=alpha.user.pk, counted={"USD": 50, "CDF": 0})
    next_one = cash.open(session.register_id, user_id=colleague(), from_previous=True)
    assert (next_one.previous_id, counts(next_one)["USD"].opening_float) == (session.pk, D(50))


def test_forgotten_session_is_forced_into_closing(alpha, monkeypatch):
    session = opened(alpha)
    manager = colleague()
    refused("SESSION_NON_OUBLIEE", cash.start_closing, session.pk, user_id=manager, forced=True)
    moved = timezone.now() + datetime.timedelta(hours=25)
    monkeypatch.setattr(timezone, "now", lambda: moved)
    assert cash.is_forgotten(session)
    session = cash.start_closing(session.pk, user_id=manager, forced=True)
    assert (session.status, session.forced_by_id) == ("en_cloture", manager)
    assert list(cash.open_sessions(alpha.establishment.pk)) == [session]


# Bons cadeaux (6.6, RG-PAI-09).


def sell(tenant, amount=100, **options):
    card, _ = gift_cards.sell(
        establishment_id=tenant.establishment.pk,
        method_id=tenant.payment_method.pk,
        amount=amount,
        idempotency_key=str(uuid.uuid4()),
        customer_id=tenant.customer.pk,
        **options,
    )
    return card


def test_gift_card_sale_is_a_liability_not_a_credit(alpha):
    card = sell(alpha)
    assert (gift_cards.state(card), gift_cards.balance(card)) == ("actif", D(100))
    assert card.sale_payment.status == "affecte"
    assert payments.available(card.sale_payment) == 0
    credits = payments.account(alpha.customer.pk, alpha.establishment.pk)["credits"]
    assert card.sale_payment not in [p for p, _ in credits]


def test_gift_card_pays_part_of_an_invoice(alpha):
    card = sell(alpha)
    bon = method(alpha, "BON", "bon_cadeau")
    refused("BON_INCONNU", pay, alpha, 50, bon, alpha.invoice)
    pay(alpha, 80, bon, alpha.invoice, details={"code": card.code.lower()})
    assert gift_cards.balance(card) == D(20)
    refused("BON_INSUFFISANT", pay, alpha, 36, bon, alpha.invoice, details={"code": card.code})
    refused(
        "BON_POUR_BON",
        gift_cards.sell,
        establishment_id=alpha.establishment.pk,
        method_id=bon.pk,
        amount=10,
        idempotency_key="x",
        customer_id=alpha.customer.pk,
    )
    refused(
        "REMBOURSEMENT_IMPOSSIBLE",
        payments.refund,
        card.uses.get().payment.pk,
        amount=1,
        reason="x",
        idempotency_key="rb",
        user_id=alpha.user.pk,
    )


def test_expired_gift_card_is_refused(alpha, monkeypatch):
    card = sell(alpha, valid_until=timezone.localdate() + datetime.timedelta(days=1))
    bon = method(alpha, "BON", "bon_cadeau")
    moved = timezone.now() + datetime.timedelta(days=3)
    monkeypatch.setattr(timezone, "now", lambda: moved)
    refused("BON_EXPIRE", pay, alpha, 10, bon, details={"code": card.code})
    assert gift_cards.state(card) == "expire"


def test_reversals_restore_or_cancel_gift_cards(alpha):
    card = sell(alpha)
    bon = method(alpha, "BON", "bon_cadeau")
    use = pay(alpha, 30, bon, details={"code": card.code})
    refused(
        "CONTREPASSATION_IMPOSSIBLE",
        payments.reverse,
        card.sale_payment_id,
        reason="x",
        idempotency_key="rv1",
    )
    payments.reverse(use.pk, reason="Erreur", idempotency_key="rv2")
    assert gift_cards.balance(card) == D(100)
    payments.reverse(card.sale_payment_id, reason="Vente annulée", idempotency_key="rv3")
    card.refresh_from_db()
    assert gift_cards.state(card) == "annule"


def test_the_voucher_shows_what_the_card_is_still_worth(alpha):
    """Décision 0042."""
    card = sell(alpha)
    made = gift_cards.document(card, to=" Hélène ", sender="A < B", message="Bonne fête\n<img/>")
    assert made["pdf"].startswith(b"%PDF") and made["name"] == f"bon-cadeau-{card.code}.pdf"
    content = made["content"]
    assert (content["value"], content["to"]) == ("100,00 USD", "Hélène")
    trail = AuditLog.objects.get(action="gift_card.print")
    assert trail.after == {"language": "fr"}  # Ni les noms ni le message.
    bon = method(alpha, "BON", "bon_cadeau")
    pay(alpha, 30, bon, details={"code": card.code})
    type(alpha.customer).objects.filter(pk=alpha.customer.pk).update(language="en")
    card = type(card).objects.get(pk=card.pk)
    english = gift_cards.document(card)
    assert english["name"].startswith("gift-voucher-")
    assert english["content"]["value"] == "70.00 USD"
    assert gift_cards.document(card, language="fr")["name"].startswith("bon-cadeau-")
    pay(alpha, 70, bon, details={"code": card.code})
    refused("BON_INVALIDE", gift_cards.document, card)


def test_a_cancelled_or_expired_card_is_not_printed(alpha, monkeypatch):
    cancelled = sell(alpha)
    payments.reverse(cancelled.sale_payment_id, reason="x", idempotency_key="an")
    cancelled.refresh_from_db()
    refused("BON_INVALIDE", gift_cards.document, cancelled)
    card = sell(alpha, valid_until=timezone.localdate() + datetime.timedelta(days=1))
    moved = timezone.now() + datetime.timedelta(days=3)
    monkeypatch.setattr(timezone, "now", lambda: moved)
    refused("BON_INVALIDE", gift_cards.document, card)


@pytest.mark.parametrize("colour", [None, "#fde68a", "#0b7299"])
def test_long_texts_still_fit_on_one_page(colour):
    hotel = {"name": "H" * 150, "address": "A" * 300, "phone": "1", "email": "e@h.test"}
    content = {
        "language": "fr", "code": "K7QM-4XWP-9TRB", "value": "12 500 000 CDF",
        "valid_until": "22/12/2027", "to": "W" * 80, "from": "W" * 80, "message": "x\n" * 150,
        "hotel": hotel,
    }  # fmt: skip
    template = {"color": colour, "conditions": "Texte long. " * 150}
    made = pdf.render_gift_card(content, {"template": template})
    assert made.count(b"/Type /Page\n") == 1


def test_the_database_refuses_overspending_a_gift_card(alpha):
    card = sell(alpha, amount=10)
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        GiftCardUse.objects.create(card=card, payment=alpha.payment, amount=11)
    assert "BON_INSUFFISANT" in str(error.value)


# Par l'API.


def headers(tenant, key=None):
    values = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    if key:
        values["Idempotency-Key"] = key
    return values


def test_api_session_flow_with_blind_count(client, alpha):
    client.force_login(alpha.user)
    base = "/api/v1/socle"
    created = client.post(
        f"{base}/cash-registers",
        {"code": "R1", "name": "Réception", "currency": "USD", "currencies": ["USD", "CDF"]},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert created.status_code == 201, created.content
    session = client.post(
        f"{base}/cash-registers/{created.json()['id']}/sessions",
        {"floats": {"USD": "50"}},
        content_type="application/json",
        headers=headers(alpha),
    ).json()
    current = client.get(f"{base}/cash-sessions/current", headers=headers(alpha)).json()
    assert current["id"] == session["id"]
    assert current["counts"][-1]["expected"] is None  # Comptage à l'aveugle.
    especes = method(alpha, "ESP", "especes")
    paid = client.post(
        f"{base}/payments",
        {
            "customer_id": str(alpha.customer.pk),
            "method_id": str(especes.pk),
            "amount": "116",
            "tendered": "120",
            "allocations": [{"invoice_id": str(alpha.invoice.pk)}],
        },
        content_type="application/json",
        headers=headers(alpha, "esp-1"),
    )
    assert paid.status_code == 201, paid.content
    preview = client.get(
        f"{base}/payments/change?amount=116&tendered=120&currency=USD", headers=headers(alpha)
    ).json()
    assert preview["change"] == "4.00"
    closed = client.post(
        f"{base}/cash-sessions/{session['id']}/close",
        {"counted": {"USD": "166", "CDF": "0"}},
        content_type="application/json",
        headers=headers(alpha),
    ).json()
    usd = next(c for c in closed["counts"] if c["currency"] == "USD")
    assert (closed["status"], usd["expected"], usd["difference"]) == ("fermee", "166.00", "0.00")


def test_the_count_can_be_detailed_by_face(alpha):
    session = opened(alpha)  # 50 USD de fonds.
    cash.start_closing(session.pk, user_id=alpha.user.pk)

    def count(usd, faces, code="USD"):
        return cash.close(
            session.pk,
            user_id=alpha.user.pk,
            counted={"USD": usd, "CDF": 0},
            denominations={code: faces},
            reason="x",
        )

    refused("COMPTAGE_INCOHERENT", count, 50, {"50": 1, "1": 1})
    refused("DEVISE_NON_ACCEPTEE", count, 50, {"50": 1}, "EUR")
    for wrong in ("0", "-5", "abc", "NaN", "Infinity", "0.001"):
        refused("MONTANT_INVALIDE", count, 50, {wrong: 1})
    closed = count(50, {"5": 1, "20": 2, "100": 0})
    assert counts(closed)["USD"].denominations == [
        {"face": "20", "quantity": 2},
        {"face": "5", "quantity": 1},
    ]
    assert counts(closed)["CDF"].denominations == []


def test_report_of_a_closed_session(alpha):
    session = opened(alpha)
    refused("SESSION_NON_FERMEE", cash_reports.report, session)  # L'attendu reste caché.
    pay(alpha, 116, method(alpha, "ESP", "especes"), alpha.invoice, tendered=120)
    pay(alpha, 30, method(alpha, "TPE", "carte"))
    cash.add_movement(
        session.pk,
        user_id=alpha.user.pk,
        kind="depense",
        amount=6,
        currency="USD",
        reason="Eau < 5 & <img src='x'/>",
        key="d1",
    )
    closed = cash.close(
        session.pk,
        user_id=alpha.user.pk,
        counted={"USD": 150, "CDF": 0},
        denominations={"USD": {"100": 1, "20": 2}},
        reason="Billet manquant",
    )
    made = cash_reports.report(closed)
    assert made["pdf"].startswith(b"%PDF") and made["name"].startswith("caisse-C1-")
    usd = next(c for c in made["content"]["counts"] if c["currency"] == "USD")
    assert (usd["expected"], usd["counted"], usd["difference"]) == ("160.00", "150.00", "-10.00")
    assert D(usd["opening"]) + sum(map(D, usd["moves"].values())) == D(usd["expected"])
    assert [f["amount"] for f in usd["faces"]] == ["100.00", "40.00"] and usd["other"] == "10.00"
    assert [m["method"] for m in made["content"]["other_methods"]] == ["TPE"]
    assert made["content"]["validated_by"] == ""
    validated = cash.validate(closed.pk, user_id=colleague(), note="Vu")
    content = cash_reports.report(validated)["content"]
    assert content["validated_by"] == "dir X" and content["note"] == "Vu"


def test_an_accountant_reads_every_session_but_a_cashier_only_theirs(client, alpha):
    session = opened(alpha)
    cash.close(session.pk, user_id=alpha.user.pk, counted={"USD": 50, "CDF": 0})
    base = "/api/v1/socle/cash-sessions"
    # Le comptable a cash.validate sans cash.use.
    for role, listed, status in (("comptable", 1, 200), ("receptionniste", 0, 404)):
        membership, _ = accounts.create_local_account(username=role, first_name=role, last_name="X")
        Membership.objects.filter(pk=membership.pk).update(status="active")
        User.objects.filter(pk=membership.user_id).update(must_change_password=False)
        roles.assign(
            actor=None,
            membership_id=membership.pk,
            role_id=Role.objects.get(code=role).pk,
            scope="organisation",
        )
        client.force_login(User.objects.get(pk=membership.user_id))
        assert len(client.get(base, headers=headers(alpha)).json()) == listed
        for path in ("", "/report"):
            response = client.get(f"{base}/{session.pk}{path}", headers=headers(alpha))
            assert response.status_code == status, response.content


def test_a_small_shortage_keeps_its_sign(alpha):
    assert pdf._amount("-0.84", "USD") == "-0,84 USD"
    assert pdf._amount("-1234.5", "USD") == "-1 234,50 USD"
    assert pdf._amount("-0.84", "USD", "en") == "-0.84 USD"
    assert pdf._amount("0", "USD") == "0,00 USD"

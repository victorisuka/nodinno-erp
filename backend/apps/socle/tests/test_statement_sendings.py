"""Envoi du relevé de compte par e-mail (décision 0041)."""

import datetime
import uuid
from pathlib import Path

import pytest
from django.conf import settings
from django.core import mail as outbox
from django.utils import timezone

from apps.core.models import AuditLog
from apps.core.services import files, mail
from apps.socle.models import StatementSending
from apps.socle.services import customers, invoices, statement_sendings
from apps.socle.tasks import redispatch_statements

from .test_payments import alpha, invoice, pay, refused  # noqa: F401

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)
TO = "compta@client.test"


def send(tenant, customer=None, **options):
    options.setdefault("email", TO)
    return statement_sendings.create(
        (customer or tenant.customer).pk, tenant.establishment.pk, **options
    )


def test_the_client_receives_the_statement_that_is_kept(alpha):  # noqa: F811
    sending = send(alpha, message="Merci de votre fidélité.")
    assert (sending.status, sending.email) == ("en_attente", TO)
    assert statement_sendings.deliver() == 1 and statement_sendings.deliver() == 0
    (message,) = outbox.outbox
    today = f"{timezone.localdate():%d/%m/%Y}"
    assert message.to == [TO] and f"relevé de compte au {today}" in message.subject
    assert "Merci de votre fidélité." in message.body
    assert "Solde à régler : 66,00" in message.body
    ((name, content, kind),) = message.attachments
    assert name.startswith("releve-") and kind == "application/pdf"
    sending.refresh_from_db()
    assert sending.status == "envoye" and sending.sent_at
    assert content == files.read(sending.document)
    trail = AuditLog.objects.get(action="statement.send")
    assert trail.after["customer"] == alpha.customer.number and TO not in str(trail.after)


def test_an_english_client_gets_an_english_message(alpha):  # noqa: F811
    type(alpha.customer).objects.filter(pk=alpha.customer.pk).update(language="en")
    invoices.credit(alpha.invoice.pk, reason="Erreur")
    send(alpha)
    statement_sendings.deliver()
    (message,) = outbox.outbox
    assert "statement of account" in message.subject and "Bonjour" not in message.body
    assert "Balance in your favour: " in message.body and "50.00" in message.body
    assert message.attachments[0][0].startswith("statement-")


def test_the_same_statement_does_not_leave_twice_by_mistake(alpha):  # noqa: F811
    first = send(alpha)
    refused("DEJA_ENVOYE", send, alpha, email=TO.upper())
    send(alpha, email="autre@client.test")
    send(alpha, start=timezone.localdate())
    send(alpha, again=True)
    StatementSending.objects.exclude(pk=first.pk).delete()
    StatementSending.objects.update(status="echec")
    send(alpha)  # Un envoi en échec se refait sans confirmation.


def test_what_cannot_be_sent(alpha):  # noqa: F811
    empty = customers.create(kind="personne", last_name="Sans pièce")
    refused("RELEVE_VIDE", send, alpha, empty)
    refused("EMAIL_OBLIGATOIRE", send, alpha, empty, email="")
    refused("RELEVE_IMPOSSIBLE", send, alpha, customers.walk_in(alpha.establishment.pk))
    today = timezone.localdate()
    refused("PERIODE_INVALIDE", send, alpha, start=today, end=today - DAY)
    assert not StatementSending.objects.exists()


def test_a_network_failure_is_retried_by_the_minute_task(alpha, monkeypatch):  # noqa: F811
    sending = send(alpha)

    def down(*args, **kwargs):
        raise OSError

    with monkeypatch.context() as patch:
        patch.setattr(mail, "deliver", down)
        assert redispatch_statements() == 0
    sending.refresh_from_db()
    assert (sending.status, sending.attempts) == ("en_attente", 1)
    StatementSending.objects.update(next_attempt_at=timezone.now())
    assert redispatch_statements() == 1


def test_a_merge_keeps_and_an_anonymisation_erases(  # noqa: F811
    alpha,  # noqa: F811
    django_capture_on_commit_callbacks,
):
    keep = customers.create(kind="societe", company_name="Mines SARL")
    drop = customers.create(kind="societe", company_name="Mines")
    bill = invoice(alpha, customer=drop)
    sending = send(alpha, drop)
    path = Path(settings.FILE_STORAGE_ROOT) / sending.document.path
    customers.merge(keep.pk, drop.pk)
    assert StatementSending.objects.get().customer_id == keep.pk
    pay(alpha, 116, customer=keep, allocations=[{"invoice_id": bill.pk}])
    with django_capture_on_commit_callbacks(execute=True):
        customers.anonymise(keep.pk)
    assert not StatementSending.objects.exists() and not path.exists()
    refused("CLIENT_ANONYMISE", send, alpha, keep)


def owing(tenant, **options):
    return statement_sendings.owing(tenant.establishment.pk, **options)


def test_only_customers_who_still_owe_are_listed(alpha):  # noqa: F811
    paid = customers.create(kind="societe", company_name="Payé SA")
    bill = invoice(alpha, customer=paid)
    pay(alpha, 116, customer=paid, allocations=[{"invoice_id": bill.pk}])
    covered = customers.create(kind="societe", company_name="Couvert SA")
    invoice(alpha, customer=covered)
    pay(alpha, 200, customer=covered)  # Pas encore affecté, mais il ne doit plus rien.
    (row,) = owing(alpha)
    assert (row["customer"], row["sent"], row["last"]) == (alpha.customer, False, None)
    assert [(b["currency"], b["amount"]) for b in row["balances"]] == [("USD", 66)]
    # À une date où il ne devait encore rien.
    assert owing(alpha, end=timezone.localdate() - 400 * DAY) == []
    today = timezone.localdate()
    refused("PERIODE_INVALIDE", owing, alpha, start=today, end=today - DAY)


def test_a_customer_already_served_for_the_period_is_marked(alpha):  # noqa: F811
    today = timezone.localdate()
    send(alpha)
    StatementSending.objects.update(end=today - DAY)
    (row,) = owing(alpha, start=today - 30 * DAY)
    assert row["sent"] and row["last"].email == TO
    assert not owing(alpha, start=today)[0]["sent"]  # Une autre période.
    StatementSending.objects.update(status="echec")
    (row,) = owing(alpha, start=today - 30 * DAY)
    assert not row["sent"] and row["last"].status == "echec"


def test_a_refusal_does_not_stop_the_others(  # noqa: F811
    alpha,  # noqa: F811
    monkeypatch,
    django_capture_on_commit_callbacks,
):
    started = []
    monkeypatch.setattr(
        "apps.socle.tasks.deliver_statements.delay", lambda **options: started.append(options)
    )
    empty = customers.create(kind="personne", last_name="Sans pièce")
    second = customers.create(kind="societe", company_name="Mines SARL")
    invoice(alpha, customer=second)
    items = [
        {"customer_id": empty.pk, "email": TO},
        {"customer_id": alpha.customer.pk, "email": TO},
        {"customer_id": uuid.uuid4(), "email": TO},
        {"customer_id": second.pk},
        {"customer_id": second.pk, "email": "b@client.test"},
    ]
    with django_capture_on_commit_callbacks(execute=True):
        results = statement_sendings.create_many(
            alpha.establishment.pk, items, message="Bonne année"
        )
    codes = [r["code"] for r in results]
    assert codes == ["RELEVE_VIDE", "", "INTROUVABLE", "EMAIL_OBLIGATOIRE", ""]
    assert len(started) == 1  # Une seule tâche pour tout le lot.
    assert statement_sendings.deliver() == 2
    assert all("Bonne année" in message.body for message in outbox.outbox)


def test_api_batch(client, alpha):  # noqa: F811
    client.force_login(alpha.user)
    options = {
        "content_type": "application/json",
        "headers": {
            "X-Organisation-Id": str(alpha.organisation.id),
            "X-Establishment-Id": str(alpha.establishment.pk),
        },
    }
    url = "/api/v1/socle/statement-sendings"
    (row,) = client.get(f"{url}/owing?from=2026-01-01", **options).json()
    assert row["balances"] == [{"currency": "USD", "amount": "66.00"}]
    item = {"customer_id": row["customer_id"], "email": TO}
    made = client.post(url, {"items": [item]}, **options)
    assert made.status_code == 200 and made.json()[0]["done"], made.content
    assert client.post(url, {"items": [item]}, **options).json()[0]["code"] == "DEJA_ENVOYE"
    assert client.post(url, {"items": [{**item, "again": True}]}, **options).json()[0]["done"]
    assert client.post(url, {"items": [item] * 51}, **options).status_code == 400
    assert len(client.get(url, **options).json()) == 2
    assert client.get(f"{url}?status=echec", **options).json() == []


def test_api(client, alpha):  # noqa: F811
    client.force_login(alpha.user)
    options = {
        "content_type": "application/json",
        "headers": {
            "X-Organisation-Id": str(alpha.organisation.id),
            "X-Establishment-Id": str(alpha.establishment.pk),
        },
    }
    url = f"/api/v1/socle/customers/{alpha.customer.pk}/statement/sendings"
    made = client.post(url, {"start": "2026-01-01", "end": None, "email": TO}, **options)
    assert made.status_code == 201, made.content
    again = client.post(url, {"start": "2026-01-01", "email": TO}, **options)
    assert again.status_code == 409 and again.json()["code"] == "DEJA_ENVOYE"
    assert client.post(url, {"email": "pas une adresse"}, **options).status_code == 400
    (row,) = client.get(url, **options).json()
    assert row["email"] == TO and row["start"] == "2026-01-01"
    served = client.get(f"/api/v1/socle/statement-sendings/{row['id']}/pdf", **options)
    assert served.content.startswith(b"%PDF")

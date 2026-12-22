"""Envoi du relevé de compte par e-mail (décision 0041)."""

import datetime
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

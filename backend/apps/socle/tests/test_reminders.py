"""Relances des factures échues (EF-SOC-14 ; PMS, 9.2)."""

import datetime
from pathlib import Path

import pytest
from django.conf import settings
from django.core import mail as outbox
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import AuditLog, Notification
from apps.core.services import files
from apps.socle.models import Reminder
from apps.socle.services import customers, reminders
from apps.socle.tasks import notify_due_reminders, redispatch_reminders

from .test_l7 import issue, pay, refused

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


@pytest.fixture
def travel(monkeypatch):
    start = timezone.now()

    def go(days):
        now = start + datetime.timedelta(days=days)
        monkeypatch.setattr(timezone, "now", lambda: now)

    return go


def overdue(tenant, price=100, late=5, customer=None):
    """Émise dans le passé : une facture émise ne change plus, la base le refuse."""
    past = timezone.now() - datetime.timedelta(days=30 + late)  # Payable à 30 jours.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(timezone, "now", lambda: past)
        return issue(tenant, price, customer)


def send(tenant, **options):
    return reminders.create(tenant.establishment.pk, tenant.customer.pk, **options)


def test_only_unpaid_overdue_invoices_are_listed(alpha, travel):
    eid = alpha.establishment.pk
    invoice = overdue(alpha, late=2)
    issue(alpha)  # Pas encore échue.
    (row,) = reminders.overview(eid)
    assert not row["ready"] and row["level"] == 1  # Délai de trois jours non passé.
    travel(1)
    (row,) = reminders.overview(eid)
    assert row["ready"] and row["totals"][0]["amount"] == invoice.total


def test_an_unallocated_payment_is_shown_before_reminding(alpha):
    guest = customers.create(kind="societe", company_name="Mines SARL")
    overdue(alpha, customer=guest)
    pay(alpha, 40, customer=guest)
    (row,) = reminders.overview(alpha.establishment.pk)
    assert [c["amount"] for c in row["credits"]] == [40]


def test_the_letter_states_what_is_due_and_goes_with_the_invoices(alpha):
    first, second = overdue(alpha, 100, 10), overdue(alpha, 50, 5)
    reminder = send(alpha)
    assert reminder.level == 1 and reminder.status == "en_attente"
    assert [line["number"] for line in reminder.content["lines"]] == [first.number, second.number]
    assert reminder.content["totals"][0]["amount"] == f"{first.total + second.total:.2f}"
    assert files.read(reminder.document).startswith(b"%PDF")
    assert reminders.deliver() == 1 and reminders.deliver() == 0
    (message,) = outbox.outbox
    assert message.to == [customers.email_of(alpha.customer)]
    assert message.attachments[0][0].startswith("relance-")
    reminder.refresh_from_db()
    assert reminder.status == "envoye" and reminder.sent_at


def test_a_client_is_not_reminded_twice_the_same_day_by_mistake(alpha):
    overdue(alpha)
    send(alpha)
    refused("DEJA_RELANCE", send, alpha)
    assert send(alpha, again=True).level == 2


def test_the_levels_follow_the_schedule_then_stop(alpha, travel):
    company = customers.create(kind="societe", company_name="Mines SARL")
    overdue(alpha, customer=company)
    eid = alpha.establishment.pk

    # Le client du jeu de test a sa propre facture, qui échoit pendant ce temps.
    def state():
        return next(r for r in reminders.overview(eid) if r["customer"] == company)

    for level, day in ((1, 0), (2, 15), (3, 30)):
        travel(day)
        assert state()["ready"] and state()["level"] == level
        assert reminders.create(eid, company.pk, email="c@mines.test").level == level
        travel(day + 14)
        assert not state()["ready"]
    travel(90)
    assert state()["exhausted"] and not state()["ready"]


def test_a_disputed_invoice_is_left_alone(alpha):
    kept, disputed = overdue(alpha, 100), overdue(alpha, 50)
    refused("MOTIF_OBLIGATOIRE", reminders.pause, disputed.pk, reason=" ")
    reminders.pause(disputed.pk, reason="Montant contesté")
    refused("DEJA_SUSPENDUE", reminders.pause, disputed.pk, reason="x")
    assert [line["number"] for line in send(alpha).content["lines"]] == [kept.number]
    reminders.pause(kept.pk, reason="En discussion")
    refused("RIEN_A_RELANCER", send, alpha, again=True)
    reminders.resume(disputed.pk)
    refused("NON_SUSPENDUE", reminders.resume, disputed.pk)
    assert [line["number"] for line in send(alpha, again=True).content["lines"]] == [
        disputed.number
    ]


def test_a_reminder_made_otherwise_is_recorded_and_sends_nothing(alpha):
    overdue(alpha)
    reminder = send(alpha, handed=True, note="Appel au comptable")
    assert reminder.status == "remise" and reminder.sent_at
    assert reminders.deliver() == 0 and outbox.outbox == []


def test_a_failed_letter_is_not_replayed_once_the_client_has_paid(alpha):
    invoice = overdue(alpha)
    reminder = send(alpha)
    refused("ENVOI_NON_ECHOUE", reminders.retry, reminder.pk)
    Reminder.objects.filter(pk=reminder.pk).update(status="echec")
    assert reminders.overview(alpha.establishment.pk)[0]["level"] == 1  # Jamais reçue.
    assert reminders.retry(reminder.pk).status == "en_attente"
    Reminder.objects.filter(pk=reminder.pk).update(status="echec")
    pay(alpha, 10, allocations=[{"invoice_id": invoice.pk, "amount": 10}])
    refused("RELANCE_DEPASSEE", reminders.retry, reminder.pk)


def test_a_letter_queued_before_the_payment_is_not_sent_after_it(alpha):
    invoice = overdue(alpha)
    reminder = send(alpha)
    pay(alpha, invoice.total, allocations=[{"invoice_id": invoice.pk, "amount": invoice.total}])
    assert reminders.deliver() == 0 and outbox.outbox == []
    reminder.refresh_from_db()
    assert reminder.status == "echec"


def test_a_client_without_address_needs_one(alpha):
    guest = customers.create(kind="personne", first_name="Awa", last_name="<b>Diallo & 3 < 5")
    overdue(alpha, customer=guest)
    eid = alpha.establishment.pk
    refused("EMAIL_OBLIGATOIRE", reminders.create, eid, guest.pk)
    assert reminders.create(eid, guest.pk, email="awa@example.test").email == "awa@example.test"


def test_staff_are_told_once_and_the_client_is_never_written_to(alpha, travel):
    overdue(alpha)

    def alerts():
        return Notification.objects.filter(kind="reminder.due").count()

    assert notify_due_reminders() >= 1
    before = alerts()
    notify_due_reminders()
    assert alerts() == before  # Rien de nouveau.
    assert Reminder.objects.count() == 0 and outbox.outbox == []
    travel(1)
    send(alpha)
    travel(17)
    notify_due_reminders()
    assert alerts() > before  # De nouveau en retard après une relance.


def test_the_minute_task_picks_up_what_a_worker_left(alpha):
    overdue(alpha)
    send(alpha)
    assert redispatch_reminders() == 1


def test_api(client, alpha):
    client.force_login(alpha.user)
    invoice = overdue(alpha)
    options = {
        "content_type": "application/json",
        "headers": {
            "X-Organisation-Id": str(alpha.organisation.id),
            "X-Establishment-Id": str(alpha.establishment.pk),
        },
    }
    base = "/api/v1/socle"
    listed = client.get(f"{base}/reminders/overdue", **options).json()
    assert listed["customers"][0]["invoices"][0]["number"] == invoice.number
    body = {"customer_id": str(alpha.customer.pk), "message": "Bonjour"}
    shown = client.post(f"{base}/reminders/preview", body, **options)
    assert shown.content.startswith(b"%PDF") and Reminder.objects.count() == 0
    pause = f"{base}/invoices/{invoice.pk}/reminder-pause"
    assert client.post(pause, {"reason": "Litige"}, **options).status_code == 204
    assert client.delete(pause, **options).status_code == 204
    made = client.post(f"{base}/reminders", body, **options)
    assert made.status_code == 201, made.content
    served = client.get(f"{base}/reminders/{made.json()['id']}/pdf", **options)
    assert served.content.startswith(b"%PDF")
    (row,) = client.get(f"{base}/reminders?customer={alpha.customer.pk}", **options).json()
    assert row["invoices"] == [invoice.number]


def test_anonymising_erases_the_letters_and_keeps_the_trail(
    alpha, django_capture_on_commit_callbacks
):
    company = customers.create(kind="societe", company_name="Mines SARL")
    invoice = overdue(alpha, customer=company)
    letter = reminders.create(alpha.establishment.pk, company.pk, email="compta@mines.test")
    path = Path(settings.FILE_STORAGE_ROOT) / letter.document.path
    refused("ANONYMISATION_BLOQUEE", customers.anonymise, company.pk)  # Encore due.
    assert path.exists()
    pay(
        alpha,
        invoice.total,
        customer=company,
        allocations=[{"invoice_id": invoice.pk, "amount": invoice.total}],
    )
    with django_capture_on_commit_callbacks(execute=True):
        customers.anonymise(company.pk)
    assert not Reminder.objects.exists() and not path.exists()
    trail = AuditLog.objects.get(action="reminder.create")
    assert trail.after["invoices"] == [invoice.number] and "mines" not in str(trail.after).lower()
    invoice.refresh_from_db()
    assert "Mines SARL" in str(invoice.customer_snapshot)  # Pièce fiscale (RG-CLI-09).


def test_an_english_client_gets_an_english_letter(alpha):
    """Décision 0037."""
    type(alpha.customer).objects.filter(pk=alpha.customer.pk).update(language="en")
    overdue(alpha)
    assert reminders.overview(alpha.establishment.pk)[0]["language"] == "en"
    reminder = send(alpha)
    assert reminder.content["language"] == "en"
    assert reminder.content["title"] == "Reminder of overdue invoices"
    assert reminders.deliver() == 1
    (message,) = outbox.outbox
    assert "Amount outstanding" in message.body and "Bonjour" not in message.body
    assert message.attachments[0][0].startswith("reminder-")
    french = send(alpha, again=True, language="fr")
    assert "language" not in french.content and french.content["title"] == "Relance"

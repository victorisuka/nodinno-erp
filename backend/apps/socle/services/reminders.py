"""Relances des factures échues (compte client, EF-SOC-14 ; spécifications du PMS, 9.2).

Le logiciel calcule qui relancer et quand, prépare la lettre et prévient ; une personne
l'envoie : les relances automatiques sont hors du périmètre du Socle. Trois niveaux, puis
l'affaire revient à un responsable. Rien n'est ajouté au montant dû : ni frais, ni intérêts.

La lettre est en français ou en anglais (décision 0037) ; sans `language`, elle est en français.
"""

import datetime
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Notification
from apps.core.services import audit, events, files, notifications, outgoing, parameters

from .. import pdf
from ..models import Customer, Invoice, Reminder, ReminderLine, ReminderPause
from . import customers, documents, languages, money, payments

Status = Reminder.Status
LEVELS = 3
TITLES = {1: "Rappel de factures échues", 2: "Relance", 3: "Dernière relance"}
MESSAGES = {
    1: "Sauf erreur de notre part, les factures ci-dessous sont arrivées à échéance et restent à "
    "régler. Il s'agit peut-être d'un oubli : nous vous remercions de procéder à leur règlement.",
    2: "Malgré notre rappel, les factures ci-dessous restent à régler. Nous vous remercions de "
    "les régler dès que possible, ou de nous dire ce qui l'empêche.",
    3: "Nos relances sont restées sans suite. Nous vous demandons de régler sans délai les "
    "factures ci-dessous, ou de prendre contact avec nous.",
}
ENGLISH_TITLES = {1: "Reminder of overdue invoices", 2: "Second reminder", 3: "Final reminder"}
ENGLISH_MESSAGES = {
    1: "Unless we are mistaken, the invoices below are past their due date and remain unpaid. "
    "This may be an oversight: we would be grateful if you could arrange payment.",
    2: "Despite our reminder, the invoices below remain unpaid. Please pay them as soon as "
    "possible, or let us know what is preventing payment.",
    3: "Our reminders have gone unanswered. Please pay the invoices below without delay, or "
    "contact us.",
}


def messages(language) -> dict:
    return languages.say(language, MESSAGES, ENGLISH_MESSAGES)


def today(establishment_id) -> datetime.date:
    zone = Establishment.objects.values_list("timezone", flat=True).get(pk=establishment_id)
    return timezone.localtime(timezone.now(), ZoneInfo(zone or "UTC")).date()


def _schedule(establishment_id) -> tuple[int, int]:
    return tuple(
        int(parameters.get(f"socle.reminder_{key}_days", establishment_id=establishment_id))
        for key in ("first", "interval")
    )


def _overdue(establishment_id, day, customer_id=None) -> list[dict]:
    """Factures échues avec ce qui reste dû, leurs relances passées et leur prochaine étape."""
    first, interval = _schedule(establishment_id)
    rows = Invoice.objects.filter(
        establishment_id=establishment_id,
        kind=Invoice.Kind.INVOICE,
        status__in=payments.DUE,
        due_date__lt=day,
        customer__walk_in_establishment__isnull=True,
    ).select_related("customer")
    if customer_id is not None:
        rows = rows.filter(customer_id=customer_id)
    rows = list(rows.order_by("due_date", "number_value"))
    ids = [invoice.pk for invoice in rows]
    pauses = {
        p.invoice_id: p.reason for p in ReminderPause.objects.filter(invoice__in=ids, active=True)
    }
    past = defaultdict(list)
    for line in (
        ReminderLine.objects.filter(invoice__in=ids)
        .exclude(reminder__status=Status.FAILED)
        .values_list("invoice_id", "reminder__day")
    ):
        past[line[0]].append(line[1])
    found = []
    for invoice in rows:
        balance = payments.balance_due(invoice)
        if balance <= 0:
            continue
        days, late = past[invoice.pk], (day - invoice.due_date).days
        count, last = len(days), max(days, default=None)
        ready = (
            invoice.pk not in pauses
            and count < LEVELS
            and late >= first + count * interval
            # Une relance partie en retard laisse au client le même délai pour répondre.
            and (last is None or (day - last).days >= interval)
        )
        found.append(
            {
                "invoice": invoice,
                "balance": balance,
                "late": late,
                "reminders": count,
                "last": last,
                "pause": pauses.get(invoice.pk, ""),
                "ready": ready,
            }
        )
    return found


def _sum(rows) -> list[dict]:
    totals = defaultdict(Decimal)
    for row in rows:
        totals[row["invoice"].currency] += row["balance"]
    return [{"currency": code, "amount": total} for code, total in sorted(totals.items())]


def overview(establishment_id) -> list[dict]:
    """Clients qui ont des factures échues : ceux à relancer d'abord, puis les plus en retard."""
    grouped = defaultdict(list)
    hotel = Establishment.objects.get(pk=establishment_id)
    day = today(establishment_id)
    for row in _overdue(establishment_id, day):
        grouped[row["invoice"].customer].append(row)
    result = []
    for customer, rows in grouped.items():
        open_rows = [r for r in rows if not r["pause"]]
        credit = {
            t["currency"]: t["credit"]
            for t in payments.account(customer.pk, establishment_id)["totals"]
            if t["credit"] > 0
        }
        result.append(
            {
                "customer": customer,
                "email": customers.email_of(customer),
                "language": languages.of(customer, hotel),
                "invoices": rows,
                "totals": _sum(rows),
                # Un encaissement non affecté règle peut-être déjà tout : à vérifier d'abord.
                "credits": [{"currency": c, "amount": a} for c, a in sorted(credit.items())],
                "level": next_level(open_rows),
                "ready": any(r["ready"] for r in rows),
                "exhausted": any(r["reminders"] >= LEVELS for r in open_rows),
                "late": max(r["late"] for r in rows),
                "reminded_today": any(r["last"] == day for r in rows),
            }
        )
    return sorted(result, key=lambda r: (not r["ready"], -r["late"]))


def next_level(rows) -> int:
    return min(max((r["reminders"] for r in rows), default=0) + 1, LEVELS)


def prepare(establishment_id, customer_id, *, message="", language="") -> dict:
    """Lettre : toutes les factures échues du client, sauf celles qui sont suspendues."""
    day = today(establishment_id)
    rows = [r for r in _overdue(establishment_id, day, customer_id) if not r["pause"]]
    if not rows:
        raise Refused("Ce client n'a aucune facture à relancer.", code="RIEN_A_RELANCER")
    customer = rows[0]["invoice"].customer
    hotel = Establishment.objects.get(pk=establishment_id)
    level = next_level(rows)
    language = languages.code(language) if language else languages.of(customer, hotel)

    def text(value, code):
        return str(money.quantize(value, code))

    content = {
        "level": level,
        "title": languages.say(language, TITLES, ENGLISH_TITLES)[level],
        "day": day.isoformat(),
        "message": (message or "").strip() or messages(language)[level],
        "customer": {"number": customer.number, "name": customer.display_name},
        "hotel": {
            "name": hotel.name,
            "address": hotel.address,
            "phone": hotel.phone,
            "email": hotel.email,
        },
        "lines": [
            {
                "number": r["invoice"].number,
                "issued": r["invoice"].issue_date.isoformat(),
                "due": r["invoice"].due_date.isoformat(),
                "late": r["late"],
                "total": text(r["invoice"].total, r["invoice"].currency),
                "balance": text(r["balance"], r["invoice"].currency),
                "currency": r["invoice"].currency,
            }
            for r in rows
        ],
        "totals": [
            {"currency": t["currency"], "amount": text(t["amount"], t["currency"])}
            for t in _sum(rows)
        ],
    }
    if language != languages.FRENCH:
        content["language"] = language
    letterhead = documents.letterhead(
        hotel, documents.REMINDER, language, fallback=("header", "color", "bank_details")
    )
    return {
        "customer": customer,
        "rows": rows,
        "content": content,
        "pdf": pdf.render_reminder(content, letterhead),
    }


def create(
    establishment_id,
    customer_id,
    *,
    email="",
    message="",
    language="",
    handed=False,
    note="",
    again=False,
) -> Reminder:
    """Envoie la relance par e-mail, ou note qu'elle a été remise autrement."""
    with transaction.atomic():
        customer = Customer.objects.select_for_update().get(pk=customer_id)
        day = today(establishment_id)
        same_day = Reminder.objects.filter(
            establishment_id=establishment_id, customer=customer, day=day
        ).exclude(status=Status.FAILED)
        if same_day.exists() and not again:
            raise Refused("Ce client a déjà été relancé aujourd'hui.", code="DEJA_RELANCE")
        recipient = (email or "").strip() or customers.email_of(customer)
        if not handed and not recipient:
            raise Refused("Ce client n'a pas d'e-mail : saisissez-en un.", code="EMAIL_OBLIGATOIRE")
        letter = prepare(establishment_id, customer_id, message=message, language=language)
        prefix = languages.say(letter["content"].get("language"), "relance", "reminder")
        reminder = Reminder(
            establishment_id=establishment_id,
            customer=customer,
            level=letter["content"]["level"],
            day=day,
            content=letter["content"],
            document=files.store(
                letter["pdf"],
                name=f"{prefix}-{customer.number}-{day.isoformat()}.pdf",
                content_type="application/pdf",
            ),
            note=(note or "").strip()[:200],
            status=Status.HANDED,
        )
        if handed:
            reminder.sent_at = timezone.now()
        else:
            outgoing.queue(reminder, recipient)
        reminder.save()
        for row in letter["rows"]:
            ReminderLine.objects.create(
                reminder=reminder, invoice=row["invoice"], balance=row["balance"]
            )
        audit.record(
            "reminder.create",
            reminder,
            after={
                "customer": customer.number,
                "level": reminder.level,
                "by": "autre" if handed else "e-mail",
                "invoices": [r["invoice"].number for r in letter["rows"]],
            },
        )
        _announce(reminder)
        if not handed:
            _deliver_soon()
    return reminder


def _changed(reminder) -> list[str]:
    """Factures réglées, même en partie, ou suspendues depuis la lettre."""
    return [
        line.invoice.number
        for line in reminder.lines.select_related("invoice")
        if payments.balance_due(line.invoice) != line.balance
        or line.invoice.pauses.filter(active=True).exists()
    ]


def retry(reminder_id) -> Reminder:
    with transaction.atomic():
        reminder = Reminder.objects.select_for_update().get(pk=reminder_id)
        if reminder.status != Status.FAILED:
            raise Refused("Cet envoi n'est pas en échec.", code="ENVOI_NON_ECHOUE")
        changed = _changed(reminder)
        if changed:
            raise Refused(
                f"La lettre n'est plus à jour ({', '.join(changed)}) : préparez une relance.",
                code="RELANCE_DEPASSEE",
            )
        outgoing.queue(reminder, reminder.email)
        reminder.save()
        audit.record("reminder.retry", reminder, after={"status": reminder.status})
        _deliver_soon()
    return reminder


def pause(invoice_id, *, reason) -> ReminderPause:
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
        if invoice.pauses.filter(active=True).exists():
            raise Refused("Les relances sont déjà suspendues.", code="DEJA_SUSPENDUE")
        row = ReminderPause.objects.create(invoice=invoice, reason=reason[:200])
        audit.record("reminder.pause", invoice, after={"reason": row.reason})
        _announce(invoice)
    return row


def resume(invoice_id) -> None:
    with transaction.atomic():
        row = (
            ReminderPause.objects.select_for_update()
            .filter(invoice_id=invoice_id, active=True)
            .first()
        )
        if row is None:
            raise Refused("Les relances ne sont pas suspendues.", code="NON_SUSPENDUE")
        row.active, row.ended_at = False, timezone.now()
        row.save()
        audit.record("reminder.resume", row.invoice, after={"active": False})
        _announce(row.invoice)


def _announce(instance) -> None:
    events.emit("reminder.changed", payload={"id": str(instance.pk)})


def _deliver_soon() -> None:
    organisation_id = str(current().organisation_id)

    def later():
        from ..tasks import deliver_reminders

        deliver_reminders.delay(organisation_id=organisation_id)

    transaction.on_commit(later)


def _compose(reminder):
    if _changed(reminder):
        return None  # Réclamer une facture payée entre-temps serait une faute.
    content = reminder.content
    hotel = content["hotel"]
    totals = ", ".join(f"{t['amount']} {t['currency']}" for t in content["totals"])
    signature = "\n".join(v for v in (hotel["name"], hotel["phone"], hotel["email"]) if v)
    attachments = [(reminder.document.name, files.read(reminder.document), "application/pdf")]
    # Les factures elles-mêmes, si elles ont le droit de partir (RG-FAC-13).
    allowed = (Invoice.Certification.NOT_REQUIRED, Invoice.Certification.CERTIFIED)
    for line in reminder.lines.select_related("invoice__pdf").order_by("invoice__due_date")[:10]:
        invoice = line.invoice
        if invoice.pdf_id and invoice.certification_status in allowed:
            attachments.append(
                (f"{invoice.number}.pdf", files.read(invoice.pdf), "application/pdf")
            )
    if content.get("language") == languages.ENGLISH:
        return (
            f"{hotel['name']}: {content['title'].lower()} ({content['customer']['number']})",
            f"Dear customer,\n\n{content['message']}\n\nAmount outstanding: {totals}.\n"
            "The details are in the attached document.\n\n"
            "If your payment has crossed this message, please disregard it.\n\n"
            f"{signature}\n",
            attachments,
        )
    return (
        f"{hotel['name']} : {content['title'].lower()} ({content['customer']['number']})",
        f"Bonjour,\n\n{content['message']}\n\nMontant restant dû : {totals}.\n"
        "Le détail est dans le document joint.\n\n"
        "Si votre règlement a croisé ce message, merci de ne pas en tenir compte.\n\n"
        f"{signature}\n",
        attachments,
    )


def _finished(reminder) -> None:
    audit.record("reminder.result", reminder, after={"status": reminder.status})
    _announce(reminder)


def deliver() -> int:
    return outgoing.deliver(Reminder, _compose, _finished)


def remind_staff(establishment_id) -> int:
    """Prévient les personnes qui relancent quand de nouveaux clients sont à relancer."""
    ready = sorted(str(row["customer"].pk) for row in overview(establishment_id) if row["ready"])
    if not ready:
        return 0
    name = Establishment.objects.values_list("name", flat=True).get(pk=establishment_id)
    sent = 0
    for membership in notifications.holders("reminder.send", establishment_id):
        last = (
            Notification.objects.filter(
                membership=membership, kind="reminder.due", params__establishment=name
            )
            .order_by("-created_at")
            .first()
        )
        if last is not None:
            # Un client relancé depuis l'alerte, puis de nouveau en retard, est à signaler.
            handled = Reminder.objects.filter(
                establishment_id=establishment_id, created_at__gt=last.created_at
            ).values_list("customer_id", flat=True)
            known = set(last.params["customers"]) - set(map(str, handled))
            if set(ready) <= known:
                continue
        notifications.notify(
            membership.pk,
            "reminder.due",
            establishment=name,
            count=len(ready),
            customers=ready,
        )
        sent += 1
    return sent


def establishments_with_overdue() -> list:
    """Établissements qui ont au moins une facture échue."""
    return list(
        Invoice.objects.filter(status__in=payments.DUE, due_date__lt=timezone.localdate())
        .values("establishment_id")
        .annotate(last=Max("due_date"))
        .values_list("establishment_id", flat=True)
    )


def forget(customer) -> None:
    """Efface les lettres d'un client anonymisé : ses factures sont soldées, et le journal garde
    la date, le niveau et les factures de chaque relance."""
    rows = Reminder.objects.filter(customer=customer)
    stored = {row.document for row in rows.select_related("document")}
    ReminderLine.objects.filter(reminder__in=rows).delete()
    rows.delete()
    for document in stored:
        files.remove(document)

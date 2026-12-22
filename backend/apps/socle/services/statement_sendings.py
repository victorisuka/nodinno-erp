"""Envoi du relevé de compte par e-mail, avec suivi (décision 0041).

Une personne l'envoie ; rien ne part seul. Le relevé envoyé est conservé tel quel : c'est ce que
le client a reçu, alors que le relevé à l'écran suit les pièces. Un envoi en échec ne se rejoue
pas à la main : on en refait un, à jour.
"""

import datetime
from decimal import Decimal

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, events, files, outgoing

from .. import pdf
from ..models import Customer, StatementSending
from . import customers, languages, statements


def create(
    customer_id,
    establishment_id,
    *,
    start=None,
    end=None,
    email="",
    message="",
    language="",
    again=False,
) -> StatementSending:
    with transaction.atomic():
        customer = Customer.objects.select_for_update().get(pk=customers.resolve(customer_id).pk)
        if customer.status == Customer.Status.ANONYMISED:
            raise Refused("Ce client est anonymisé.", code="CLIENT_ANONYMISE")
        recipient = (email or "").strip() or customers.email_of(customer)
        if not recipient:
            raise Refused("Ce client n'a pas d'e-mail : saisissez-en un.", code="EMAIL_OBLIGATOIRE")
        made = statements.document(customer.pk, establishment_id, start, end, language=language)
        content = made["content"]
        if not content["accounts"]:
            raise Refused("Aucun mouvement ni solde sur cette période.", code="RELEVE_VIDE")
        sending = StatementSending(
            establishment_id=establishment_id,
            customer=customer,
            day=datetime.date.fromisoformat(content["day"]),
            start=start,
            end=datetime.date.fromisoformat(content["end"]),
            language=content["language"],
            message=(message or "").strip(),
            content={
                "hotel": content["hotel"],
                "number": customer.number,
                "balances": [
                    {"currency": a["currency"], "amount": a["closing"]} for a in content["accounts"]
                ],
            },
        )
        same = StatementSending.objects.filter(
            establishment_id=establishment_id,
            customer=customer,
            day=sending.day,
            start=sending.start,
            end=sending.end,
            email__iexact=recipient,
        ).exclude(status=outgoing.FAILED)
        if same.exists() and not again:
            raise Refused(
                "Ce relevé a déjà été envoyé aujourd'hui à cette adresse.", code="DEJA_ENVOYE"
            )
        sending.document = files.store(
            made["pdf"], name=made["name"], content_type="application/pdf"
        )
        outgoing.queue(sending, recipient)
        sending.save()
        audit.record(
            "statement.send",
            sending,
            after={
                "customer": customer.number,
                "from": start.isoformat() if start else None,
                "to": content["end"],
            },
        )
        _announce(sending)
        _deliver_soon()
    return sending


def _announce(sending) -> None:
    events.emit("statement.changed", payload={"id": str(sending.pk)})


def _deliver_soon() -> None:
    organisation_id = str(current().organisation_id)

    def later():
        from ..tasks import deliver_statements

        deliver_statements.delay(organisation_id=organisation_id)

    transaction.on_commit(later)


def _compose(sending):
    lang, hotel = sending.language, sending.content["hotel"]
    end = languages.day(sending.end, lang)

    def balance(row) -> str:
        value = Decimal(row["amount"])
        shown = pdf._amount(abs(value), row["currency"], lang)
        if value > 0:
            return languages.say(lang, f"Solde à régler : {shown}", f"Balance due: {shown}")
        if value < 0:
            return languages.say(
                lang, f"Solde en votre faveur : {shown}", f"Balance in your favour: {shown}"
            )
        return languages.say(
            lang, f"Compte soldé ({row['currency']})", f"Account settled ({row['currency']})"
        )

    parts = [
        languages.say(lang, "Bonjour,", "Dear customer,"),
        sending.message,
        languages.say(
            lang,
            f"Veuillez trouver ci-joint votre relevé de compte arrêté au {end}.",
            f"Please find attached your statement of account up to {end}.",
        ),
        "\n".join(map(balance, sending.content["balances"])),
        languages.say(
            lang,
            "Si un paiement récent n'y figure pas, ou pour toute question, contactez-nous.",
            "If a recent payment is missing, or if you have any questions, please contact us.",
        ),
        "\n".join(v for v in (hotel["name"], hotel["phone"], hotel["email"]) if v),
    ]
    title = languages.say(lang, "relevé de compte au", "statement of account up to")
    colon = languages.say(lang, " :", ":")
    return (
        f"{hotel['name']}{colon} {title} {end} ({sending.content['number']})",
        "\n\n".join(p for p in parts if p) + "\n",
        [(sending.document.name, files.read(sending.document), "application/pdf")],
    )


def _finished(sending) -> None:
    audit.record("statement.result", sending, after={"status": sending.status})
    _announce(sending)


def deliver() -> int:
    return outgoing.deliver(StatementSending, _compose, _finished)


def forget(customer) -> None:
    """Efface les relevés envoyés à un client anonymisé ; le journal garde la date et la période."""
    rows = StatementSending.objects.filter(customer=customer)
    stored = [row.document for row in rows.select_related("document")]
    rows.delete()
    for document in stored:
        files.remove(document)

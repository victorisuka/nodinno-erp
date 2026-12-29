"""Centre de préférences : la page personnelle du client, sans compte (5.2, 5.5, 13.2).

Le client présente un jeton dont seule l'empreinte est gardée. La page montre l'hôtel et des
contacts masqués, jamais le nom ni l'historique (15.3). L'ouvrir ne change rien : certains logiciels
de messagerie suivent les liens tout seuls. Le lien part à l'adresse du client et ne s'affiche
jamais à l'employé : redonner un accord par ce lien reste donc un geste du client.
"""

import datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.context import lookup, tenant_context
from apps.core.errors_identity import InvalidLink, Refused
from apps.core.models import Establishment, Organisation
from apps.core.services import audit, mail, modules
from apps.core.services.tokens import digest, new_token
from apps.socle.models import Customer
from apps.socle.services import customers, languages

from ..models import Decision, Message, MessageEvent, Method, PreferenceLink
from . import consents, contacts, texts

# Les spécifications veulent un lien limité dans le temps, sans chiffre (décision 0104).
LIFE = datetime.timedelta(days=365)
RUNNING = (Organisation.Status.ACTIVE, Organisation.Status.SETUP)


def _token(customer, establishment, email, message=None) -> str:
    token, token_hash = new_token()
    PreferenceLink.objects.create(
        customer=customer,
        establishment=establishment,
        contact_hash=contacts.digest(email),
        token_hash=token_hash,
        expires_at=timezone.now() + LIFE,
        message=message,
    )
    return token


def for_message(customer, establishment, value, message) -> str:
    """Jeton d'un message de campagne : se retirer, choisir, suivre un bouton."""
    return _token(customer, establishment, value, message)


def _new(customer, establishment, email) -> str:
    token = _token(customer, establishment, email)
    suffix = "?lang=en" if languages.of(customer, establishment) == languages.ENGLISH else ""
    return f"{settings.FRONTEND_URL}/mes-preferences/{token}{suffix}"


def _email(customer) -> str:
    email = customers.email_of(customer)
    if not email:
        raise Refused(
            "Ce client n'a pas d'adresse e-mail : le lien ne peut pas lui parvenir. "
            "Recueillez son choix sur la tablette ou sur une fiche signée.",
            code="CONFIRMATION_IMPOSSIBLE",
        )
    return email


def _write(customer, establishment, subject, sentences) -> None:
    email, language = _email(customer), languages.of(customer, establishment)
    url = _new(customer, establishment, email)
    hotel = establishment.name
    lines = [sentence[language == languages.ENGLISH] for sentence in sentences]
    hello = languages.say(language, "Bonjour,", "Hello,")
    mail.message(
        email,
        f"{hotel} : {subject[0]}" if language == languages.FRENCH else f"{hotel}: {subject[1]}",
        "\n".join([hello, "", *lines, url, "", hotel, ""]),
    )


def send(customer_id, *, establishment_id) -> str:
    """Envoie le lien au client ; renvoie son adresse, jamais le lien."""
    with transaction.atomic():
        customer = contacts.reachable(customer_id)
        establishment = Establishment.objects.get(pk=establishment_id)
        _write(
            customer,
            establishment,
            ("vos préférences de contact", "your contact preferences"),
            [
                (
                    "Choisissez ici ce que vous acceptez de recevoir, ou ne plus rien recevoir :",
                    "Choose here what you agree to receive, or to receive nothing:",
                )
            ],
        )
        audit.record("contact_consent.link", customer, after={"by_email": True})
    return customers.email_of(customer)


def confirm(customer, establishment) -> None:
    """Accord donné au téléphone : le client le relit et peut le retirer (5.2)."""
    _write(
        customer,
        establishment,
        ("votre accord est enregistré", "your choice has been recorded"),
        [
            (
                "Au téléphone, vous avez accepté d'être contacté par notre établissement.",
                "By phone, you agreed to be contacted by our establishment.",
            ),
            (
                "Pour relire votre choix ou vous retirer, sans motif et à tout moment :",
                "To review your choice or withdraw it, at any time and without giving a reason:",
            ),
        ],
    )


def acknowledge(customer, establishment) -> None:
    """Accusé de réception d'un retrait demandé à l'hôtel (Code du numérique, article 70)."""
    if not customers.email_of(customer):
        return
    _write(
        customer,
        establishment,
        ("votre retrait est enregistré", "your withdrawal has been recorded"),
        [
            (
                "Comme vous l'avez demandé, votre accord de contact est retiré.",
                "As you asked, your consent to be contacted has been withdrawn.",
            ),
            ("Pour relire vos choix :", "To review your choices:"),
        ],
    )


# Côté client, sans session.


def _find(token) -> PreferenceLink:
    token_hash = digest(token)
    with lookup("token", token_hash):
        row = PreferenceLink.unscoped.filter(token_hash=token_hash).first()
    if row is None or row.expires_at <= timezone.now():
        raise InvalidLink
    return row


def _place(row) -> tuple[Customer, Establishment]:
    if Organisation.objects.get(pk=row.organisation_id).status not in RUNNING:
        raise InvalidLink
    customer = customers.resolve(row.customer_id)
    if customer.status == Customer.Status.ANONYMISED:
        raise InvalidLink
    return customer, Establishment.objects.get(pk=row.establishment_id)


def serving(establishment) -> bool:
    """L'établissement utilise la relation client aujourd'hui."""
    return (
        establishment.status == Establishment.Status.ACTIVE
        and modules.situation(fresh=True).state(establishment.pk, "crm") == modules.State.ACTIVE
    )


def collecting(customer, establishment) -> bool:
    """Un accord se donne si le module est actif ; un retrait est possible dans tous les cas."""
    return customer.status == Customer.Status.ACTIVE and serving(establishment)


def public_view(token, language) -> dict:
    row = _find(token)
    with tenant_context(organisation_id=row.organisation_id):
        customer, establishment = _place(row)
        shown = (
            texts.for_client(establishment.legal_entity_id, language, establishment.language)
            if collecting(customer, establishment)
            else {}
        )
        known = []
        for contact in consents.overview(customer, establishment):
            own = contacts.digest(contact["value"]) == row.contact_hash
            lines = [
                {
                    "channel": line["channel"],
                    "purpose": line["purpose"],
                    "state": line["state"],
                    "may_accept": line["purpose"] in shown
                    and (line["state"] != consents.OPPOSED or own),
                }
                for line in contact["lines"]
                if line["purpose"] in shown or line["state"] in (Decision.GRANTED, consents.STALE)
            ]
            known.append(
                {
                    "contact_id": contact["contact_id"],
                    "label": contacts.masked(contact["value"]),
                    "lines": lines,
                }
            )
        return {
            "hotel": establishment.name,
            "texts": [
                {"purpose": purpose, "text_id": text.pk, "body": text.body}
                for purpose, text in shown.items()
            ],
            "contacts": known,
        }


def submit(token, *, answers=(), withdrawals=(), everything=False) -> None:
    """Le client choisit : tout retirer, ou décider ligne par ligne."""
    row = _find(token)
    with tenant_context(organisation_id=row.organisation_id):
        customer, establishment = _place(row)
        if everything or withdrawals:
            consents.withdraw(
                customer.pk,
                establishment_id=establishment.pk,
                method=Method.LINK,
                targets=None
                if everything
                else [(w["contact_id"], w["channel"], w["purpose"]) for w in withdrawals],
            )
        if answers and not everything:
            if not collecting(customer, establishment):
                raise InvalidLink
            consents.record(
                customer.pk,
                establishment_id=establishment.pk,
                answers=[{**answer, "decision": Decision.GRANTED} for answer in answers],
                method=Method.LINK,
                received_on=row.contact_hash,
            )


def unsubscribe(token) -> None:
    """Un clic dans la messagerie du client (RFC 8058)."""
    row = _find(token)
    with tenant_context(organisation_id=row.organisation_id):
        if row.message_id is None:
            raise InvalidLink
        message = Message.objects.select_related("campaign").get(pk=row.message_id)
        consents.close_contact(
            row, channel=message.channel, purposes=[message.campaign.purpose], method=Method.LINK
        )


def follow(token, language, rank) -> str:
    """Adresse du bouton suivi. Elle vient de la campagne : ce lien ne mène nulle part ailleurs."""
    row = _find(token)
    with tenant_context(organisation_id=row.organisation_id):
        if row.message_id is None:
            raise InvalidLink
        message = Message.objects.select_related("campaign").get(pk=row.message_id)
        blocks = message.campaign.contents.get(language, {}).get("blocks", ())
        url = blocks[rank].get("url") if rank < len(blocks) else None
        if not url:
            raise InvalidLink
        clicks = message.events.filter(kind=MessageEvent.Kind.CLICK)
        if message.status in Message.LEFT and not clicks.exists():
            MessageEvent.objects.create(
                message=message, kind=MessageEvent.Kind.CLICK, occurred_at=timezone.now()
            )
    return url

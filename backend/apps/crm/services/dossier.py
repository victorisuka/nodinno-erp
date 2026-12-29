"""Fichier remis au client qui demande ses données (spécifications du CRM, 11.4 et RG-PRE-05).

Produit à la demande et jamais gardé : une copie de plus serait une copie à protéger. Il parle au
client : ses remarques y sont toutes, même masquées, mais ni leur auteur ni un autre client.
"""

from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.core.models import Organisation
from apps.socle.models import CustomerAddress
from apps.socle.services import customers, languages
from apps.socle.services.languages import day, say

from .. import pdf
from ..models import (
    Complaint,
    ComplaintStep,
    ConsentEvent,
    CustomerFact,
    CustomerNote,
    CustomerProfile,
    DataRequest,
    LoyaltyAccount,
    Message,
    Review,
    SurveyResponse,
)
from . import arrival, contacts, loyalty, profiles, requests, surveys, tastes
from . import loyalty_program as programs

FACTS = {
    "reservation": ("Réservation", "Booking"),
    "cancellation": ("Réservation annulée", "Booking cancelled"),
    "no_show": ("Non-présentation", "No-show"),
    "stay": ("Séjour", "Stay"),
    "visit": ("Repas ou bar", "Restaurant or bar"),
    "event": ("Événement", "Event"),
    "event_cancelled": ("Événement annulé", "Event cancelled"),
    "invoice": ("Facture", "Invoice"),
    "credit_note": ("Avoir", "Credit note"),
    "covered": ("Séjour payé par un tiers", "Stay paid by someone else"),
}
FEASTS = {
    "mariage": ("mariage", "wedding"),
    "seminaire": ("séminaire", "seminar"),
    "conference": ("conférence", "conference"),
    "banquet": ("banquet", "banquet"),
}
SOURCES = {
    "client": ("dite par vous", "told by you"),
    "pre_enregistrement": ("choisie en ligne", "chosen online"),
    "equipe": ("observée par l'équipe", "noticed by the team"),
}
POINTS = {
    "gain": ("Points gagnés", "Points earned"),
    "reprise": ("Points repris", "Points taken back"),
    "ajustement": ("Ajustement", "Adjustment"),
    "expiration": ("Points expirés", "Points expired"),
    "cloture": ("Clôture du compte", "Account closed"),
}
DECISIONS = {
    "accord": ("accord", "agreed"),
    "refus": ("refus", "declined"),
    "retrait": ("retrait", "withdrawn"),
}
PAPERS = {
    "passeport": ("Passeport", "Passport"),
    "cni": ("Carte d'identité", "Identity card"),
    "permis": ("Permis de conduire", "Driving licence"),
}


def _identity(customer, language, both) -> list:
    known = customers.read_sensitive(customer.pk)
    rows = [
        (both("Numéro de client", "Customer number"), customer.number),
        (both("Nom", "Name"), customer.display_name),
        (both("Société", "Company"), customer.company.display_name if customer.company_id else ""),
        (
            both("Date de naissance", "Date of birth"),
            day(known["birth_date"], language) if known["birth_date"] else "",
        ),
        (both("Nationalité", "Nationality"), known["nationality"]),
        (both("Langue", "Language"), customer.language),
        *((both("Contact", "Contact"), row.value) for row in contacts.of(customer)),
    ]
    for row in CustomerAddress.objects.filter(customer=customer).order_by("created_at"):
        parts = (*row.lines.splitlines(), row.postal_code, row.city, row.country)
        rows.append((both("Adresse", "Address"), ", ".join(p for p in parts if p)))
    for row in known["documents"]:
        # Assez pour la reconnaître : le fichier peut se perdre, la pièce non.
        name = both(*PAPERS.get(row["doc_type"], ("Autre pièce", "Other document")))
        rows.append((name, f"•••• {row['number'][-3:]}"))
    rows.append((both("Notes de la fiche", "File notes"), customer.notes))
    return [row for row in rows if row[1]]


def _history(customer, both, date) -> list:
    rows = []
    facts = CustomerFact.objects.filter(profile__customer=customer).select_related("establishment")
    for fact in facts.order_by("-occurred_on", "-created_at"):
        said = [both(*FACTS[fact.kind])]
        if fact.detail in FEASTS:
            said.append(both(*FEASTS[fact.detail]))
        if fact.starts_on and fact.ends_on and fact.starts_on != fact.ends_on:
            said.append(f"{date(fact.starts_on)} – {date(fact.ends_on)}")
        covered = fact.kind == CustomerFact.Kind.COVERED
        amount = fact.amount is not None and not covered
        rows.append(
            [
                date(fact.occurred_on),
                ", ".join(said),
                # La facture d'un autre payeur ne se cite pas : c'est la sienne.
                "" if covered else fact.reference,
                fact.establishment.name,
                f"{profiles.shown(fact.amount, fact.currency)} {fact.currency}" if amount else "",
            ]
        )
    return rows


def _consents(customer, both, moment) -> list:
    known = {contacts.digest(row.value): row.value for row in contacts.of(customer)}
    events = ConsentEvent.objects.filter(customer_id__in=contacts.family(customer)).select_related(
        "legal_entity"
    )
    return [
        [
            moment(row.occurred_at),
            both(*arrival.PURPOSES[row.purpose]),
            f"{both(*arrival.CHANNELS[row.channel])} "
            f"{known.get(row.contact_hash, both('(ancien contact)', '(former contact)'))}",
            row.legal_entity.legal_name,
            both(*DECISIONS[row.decision]),
        ]
        for row in events.order_by("-occurred_at", "-created_at")
    ]


def _complaints(customer, both, moment) -> list:
    """Ce que le client a dit et ce qu'on lui a répondu ; jamais le nom d'un employé."""
    found = []
    for row in Complaint.objects.filter(customer=customer).select_related("establishment"):
        replies = row.steps.filter(kind=ComplaintStep.Kind.REPLY).order_by("created_at")
        answered = [f"{both('Réponse', 'Reply')} : {step.body}" for step in replies]
        found.append(
            (
                row.created_at,
                [
                    moment(row.created_at),
                    row.number,
                    " / ".join([row.description, *answered]),
                    row.establishment.name,
                ],
            )
        )
    return [line for _, line in sorted(found, key=lambda pair: pair[0], reverse=True)]


def _messages(customer, both, moment) -> list:
    rows = Message.objects.filter(customer=customer, status__in=Message.LEFT)
    return [
        [
            moment(row.sent_at),
            row.campaign.name,
            both(*arrival.PURPOSES[row.campaign.purpose]),
            row.campaign.establishment.name,
        ]
        for row in rows.select_related("campaign__establishment").order_by("-sent_at")
    ]


def _opinions(customer, both, moment, language) -> list:
    """Ses réponses et ses avis, même masqués ; pas le motif, qui parle de l'équipe."""
    found = []
    answers = SurveyResponse.objects.filter(customer=customer)
    for row in answers.select_related("survey__establishment"):
        notes = zip(
            surveys.labels(row.survey, language), (row.first, row.second, row.third), strict=True
        )
        said = [f"{row.score}/10", *(f"{label} {note}/5" for label, note in notes if note)]
        found.append((row.created_at.date(), said, row.comment, row.survey.establishment.name))
    for row in Review.objects.filter(customer=customer).select_related("establishment"):
        said = [f"{row.platform} {row.rating.normalize():f}/{row.scale}"]
        found.append((row.published_on, said, row.body, row.establishment.name))
    return [
        [day(on, language), ", ".join(said), text, place]
        for on, said, text, place in sorted(found, key=lambda line: line[0], reverse=True)
    ]


def _loyalty(customer, both, date, language) -> list:
    """Compte par compte : le niveau, puis chaque mouvement."""
    rules = programs.last()
    rows = []
    for account in LoyaltyAccount.objects.filter(customer=customer, merged_into=None):
        name = programs.level_name(programs.level(rules, account.level), language)
        total = loyalty.balance(account)
        rows.append(
            [
                date(account.joined_on),
                f"{both('Membre', 'Member')} {account.number}, {name}",
                both(f"règlement n° {account.terms.number}", f"terms no. {account.terms.number}"),
                f"{both('solde', 'balance')} {total}",
            ]
        )
        for row in loyalty.movements(account).order_by("-occurred_on", "-created_at"):
            if row.points:
                said = both(*POINTS[row.kind])
                rows.append([date(row.occurred_on), said, row.reference, f"{row.points:+d}"])
    return rows


def content(customer, establishment) -> dict:
    language = languages.of(customer, establishment)
    zone = ZoneInfo(establishment.timezone or "UTC")

    def both(french, english):
        return say(language, french, english)

    def date(value):
        return day(value, language)

    def moment(value):
        return date(value.astimezone(zone).date())

    preferences = [
        [
            both(found["taste"].label, found["taste"].label_en),
            both(*SOURCES[found["row"].source]),
            moment(found["row"].confirmed_at or found["row"].updated_at),
        ]
        for found in tastes.of(customer)
    ]
    profile = CustomerProfile.objects.filter(customer=customer).first()
    if profile and profile.birthday_day:
        written = f"{profile.birthday_day:02d}/{profile.birthday_month:02d}"
        if language == languages.ENGLISH:
            written = f"{profile.birthday_day} {languages.MONTHS[profile.birthday_month - 1]}"
        preferences.append([f"{both('Anniversaire', 'Birthday')} : {written}", "", ""])
    remarks = CustomerNote.objects.filter(customer=customer).select_related("establishment")
    return {
        "language": language,
        "hotel": establishment.name,
        "contact": " · ".join(
            v for v in (establishment.address, establishment.phone, establishment.email) if v
        ),
        "organisation": Organisation.objects.values_list("name", flat=True).get(
            pk=customer.organisation_id
        ),
        "made_on": moment(timezone.now()),
        "identity": _identity(customer, language, both),
        "preferences": preferences,
        "notes": [
            [moment(row.created_at), row.body, row.establishment.name]
            for row in remarks.order_by("-created_at")
        ],
        "complaints": _complaints(customer, both, moment),
        "history": _history(customer, both, date),
        "consents": _consents(customer, both, moment),
        "messages": _messages(customer, both, moment),
        "opinions": _opinions(customer, both, moment, language),
        "loyalty": _loyalty(customer, both, date, language),
    }


def produce(request_id) -> tuple[str, bytes]:
    """Nom et contenu du fichier d'une demande d'accès ouverte."""
    with transaction.atomic():
        row = requests.given(request_id)
        row = DataRequest.objects.select_related("customer__company", "establishment").get(
            pk=row.pk
        )
        made = pdf.render_dossier(content(row.customer, row.establishment))
    return f"donnees-{row.customer.number}.pdf", made

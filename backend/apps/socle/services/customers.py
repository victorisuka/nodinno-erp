"""Clients : interface de service du socle (spécifications du Socle, sections 3 et 11.2).

Les autres modules passent par ces fonctions, jamais par les tables (décision S7). Toutes
s'exécutent dans le contexte d'une organisation.
"""

import hashlib
import hmac
import unicodedata
from decimal import Decimal

import phonenumbers
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Organisation
from apps.core.services import audit, mfa
from apps.core.services.legal_entities import VersionConflict

from ..models import (
    Customer,
    CustomerAddress,
    CustomerContact,
    CustomerCounter,
    CustomerIdentityDocument,
)

Kind = Customer.Kind
Status = Customer.Status
Channel = CustomerContact.Channel
EDITABLE = {
    "kind",
    "category",
    "first_name",
    "last_name",
    "company_name",
    "company_id",
    "language",
    "currency",
    "tax_identifiers",
    "credit_limit",
    "payment_days",
    "notes",
}
WALK_IN_NAME = "Client de passage"
ANONYMOUS_NAME = "Client anonymisé"
# Raisons qui empêchent l'anonymisation (solde dû, séjour en cours) : ajoutées par les lots
# Encaissements et par le PMS. Chacune reçoit le client et renvoie une liste de raisons.
ADULT = 18
ANONYMISATION_BLOCKERS = []
# Fonctions (client) qui effacent ce qu'un module garde de lui, dans la même transaction.
ANONYMISATION_HANDLERS = []


class Duplicate(Exception):
    """Une fiche proche existe : l'interface propose de l'utiliser (RG-CLI-10)."""

    def __init__(self, candidates):
        super().__init__("Doublon probable")
        self.candidates = candidates


# Normalisation.


def simplify(text: str) -> str:
    """Sans accents, sans majuscules, sans espaces ni ponctuation : base de la recherche."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if c.isalnum() and not unicodedata.combining(c)).lower()


def _country() -> str:
    return (
        Organisation.objects.values_list("country", flat=True).get(pk=current().organisation_id)
        or "CD"
    )


def normalise_phone(raw: str) -> str:
    """Format international, la région de l'organisation servant aux numéros locaux."""
    try:
        number = phonenumbers.parse(raw, _country())
    except phonenumbers.NumberParseException:
        number = None
    if number is None or not phonenumbers.is_valid_number(number):
        raise Refused(f"Numéro de téléphone invalide : {raw}", code="TELEPHONE_INVALIDE")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def normalise_email(raw: str) -> str:
    value = raw.strip().lower()
    try:
        validate_email(value)
    except DjangoValidationError:
        raise Refused(f"Adresse e-mail invalide : {raw}", code="EMAIL_INVALIDE") from None
    return value


def document_hash(number: str) -> str:
    """Empreinte du numéro de pièce : la recherche ne voit jamais le numéro en clair."""
    key = hashlib.sha256(f"piece:{settings.FIELD_ENCRYPTION_KEY}".encode()).digest()
    return hmac.new(key, simplify(number).encode(), hashlib.sha256).hexdigest()


def _search_text(customer) -> str:
    return simplify(f"{customer.first_name} {customer.last_name} {customer.company_name}")


# Lecture.


def search(query: str = "", *, include_archived=False):
    """Par nom, téléphone, e-mail, numéro client ou numéro de pièce (section 3.2)."""
    queryset = Customer.objects.exclude(status__in=[Status.MERGED, Status.ANONYMISED])
    if not include_archived:
        queryset = queryset.exclude(status=Status.ARCHIVED)
    query = (query or "").strip()
    if not query:
        return queryset
    key = simplify(query)
    condition = Q(number__iexact=query)
    if key:
        condition |= Q(search_text__contains=key)
        condition |= Q(contacts__value__icontains=query.strip().lower())
    digits = "".join(c for c in query if c.isdigit())
    if len(digits) >= 4:
        condition |= Q(contacts__value__contains=digits.lstrip("0"))
    if key:
        documents = CustomerIdentityDocument.objects.filter(number_hash=document_hash(query))
        condition |= Q(pk__in=documents.values("customer_id"))
    return queryset.filter(condition).distinct()


def resolve(customer_id) -> Customer:
    """Une fiche fusionnée renvoie à la fiche conservée (RG-CLI-06)."""
    customer = Customer.objects.get(pk=customer_id)
    while customer.status == Status.MERGED and customer.merged_into_id:
        customer = Customer.objects.get(pk=customer.merged_into_id)
    return customer


def is_minor(customer, day) -> bool:
    """Né moins de dix-huit ans avant ce jour ; sans date de naissance connue, un adulte."""
    born = customer.birth_date
    if born is None:
        return False
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day)) < ADULT


def find_duplicates(*, phones=(), emails=(), documents=(), name="", birth_date=None, exclude=None):
    """Fiches proches : même téléphone, e-mail, pièce d'identité, ou nom et date de naissance."""
    candidates = {}

    def add(rows, reason):
        for row in rows:
            entry = candidates.setdefault(
                row.pk,
                {"id": row.pk, "number": row.number, "name": row.display_name, "reasons": []},
            )
            if reason not in entry["reasons"]:
                entry["reasons"].append(reason)

    base = Customer.objects.filter(walk_in_establishment=None).exclude(
        status__in=[Status.MERGED, Status.ANONYMISED]
    )
    if exclude is not None:
        base = base.exclude(pk=exclude)
    if phones:
        add(base.filter(contacts__channel=Channel.PHONE, contacts__value__in=phones), "telephone")
    if emails:
        add(base.filter(contacts__channel=Channel.EMAIL, contacts__value__in=emails), "email")
    if documents:
        hashes = [document_hash(number) for number in documents]
        add(base.filter(documents__number_hash__in=hashes), "piece_identite")
    if name and birth_date:
        add(base.filter(search_text=simplify(name), birth_date=birth_date), "nom_naissance")
    return list(candidates.values())


# Écriture.


def _next_number() -> str:
    counter, _ = CustomerCounter.objects.select_for_update().get_or_create()
    counter.last_number += 1
    counter.save(update_fields=["last_number", "updated_at"])
    return f"C{counter.last_number:06d}"


def _check_identity(customer):
    """RG-CLI-02 : une société a une dénomination, une personne un nom ou un prénom."""
    if customer.kind == Kind.COMPANY and not customer.company_name.strip():
        raise Refused("Une société exige une dénomination.", code="NOM_OBLIGATOIRE")
    if customer.kind == Kind.PERSON and not (customer.first_name or customer.last_name).strip():
        raise Refused("Une personne exige un nom ou un prénom.", code="NOM_OBLIGATOIRE")


def _check_company(customer):
    if customer.company_id is None:
        return
    company = Customer.objects.filter(pk=customer.company_id).first()
    if company is None or company.kind != Kind.COMPANY or company.pk == customer.pk:
        raise Refused("La société de rattachement doit être une fiche société.")
    if company.status != Status.ACTIVE:
        raise Refused("La société de rattachement n'est pas active.")


def _clean_contacts(contacts):
    """Valeurs normalisées ; un principal par canal (le premier, si aucun n'est indiqué)."""
    cleaned, seen = [], set()
    for contact in contacts:
        channel = contact["channel"]
        value = (
            normalise_phone(contact["value"])
            if channel == Channel.PHONE
            else normalise_email(contact["value"])
        )
        if (channel, value) in seen:
            continue
        seen.add((channel, value))
        cleaned.append(
            {"channel": channel, "value": value, "is_primary": bool(contact.get("is_primary"))}
        )
    for channel in Channel.values:
        own = [c for c in cleaned if c["channel"] == channel]
        primaries = [c for c in own if c["is_primary"]]
        for c in own:
            c["is_primary"] = False
        if own:
            (primaries[0] if primaries else own[0])["is_primary"] = True
    return cleaned


def _clean_addresses(addresses):
    for address in addresses:
        if address["kind"] == CustomerAddress.Kind.BILLING and not address.get("country"):
            raise Refused("Une adresse de facturation exige un pays.", code="PAYS_OBLIGATOIRE")
        if not address.get("lines", "").strip():
            raise Refused("Une adresse doit avoir au moins une ligne.")
    return addresses


def _write_children(customer, contacts=None, addresses=None):
    if contacts is not None:
        CustomerContact.objects.filter(customer=customer).delete()
        for contact in contacts:
            CustomerContact.objects.create(customer=customer, **contact)
    if addresses is not None:
        CustomerAddress.objects.filter(customer=customer).delete()
        for address in addresses:
            CustomerAddress.objects.create(
                customer=customer,
                kind=address["kind"],
                lines=address["lines"].strip(),
                city=address.get("city", ""),
                postal_code=address.get("postal_code", ""),
                country=address.get("country", "").upper(),
            )


def snapshot(customer) -> dict:
    """État audité, sans données sensibles."""
    data = {name: getattr(customer, name) for name in sorted(EDITABLE | {"status", "number"})}
    data["credit_limit"] = None if customer.credit_limit is None else str(customer.credit_limit)
    data["company_id"] = None if customer.company_id is None else str(customer.company_id)
    data["contacts"] = [f"{c.channel}:{c.value}" for c in customer.contacts.all()]
    data["addresses"] = [f"{a.kind}:{a.city}:{a.country}" for a in customer.addresses.all()]
    return data


def create(*, contacts=(), addresses=(), force=False, origin_module="", **fields) -> Customer:
    """Création, rapide ou complète. Lève Duplicate si une fiche proche existe, sauf si force."""
    unknown = set(fields) - EDITABLE
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        customer = Customer(origin_module=origin_module, **fields)
        _check_identity(customer)
        _check_company(customer)
        contacts = _clean_contacts(contacts)
        addresses = _clean_addresses(list(addresses))
        if not force:
            candidates = find_duplicates(
                phones=[c["value"] for c in contacts if c["channel"] == Channel.PHONE],
                emails=[c["value"] for c in contacts if c["channel"] == Channel.EMAIL],
            )
            if candidates:
                raise Duplicate(candidates)
        customer.number = _next_number()
        customer.search_text = _search_text(customer)
        customer.full_clean(
            exclude=["organisation"], validate_unique=False, validate_constraints=False
        )
        customer.save()
        _write_children(customer, contacts, addresses)
        audit.record("customer.create", customer, after=snapshot(customer))
        from . import published

        published.customer_created(customer)
    return customer


def _locked(customer_id, expected_version=None) -> Customer:
    customer = Customer.objects.select_for_update().get(pk=customer_id)
    if expected_version is not None and customer.version != expected_version:
        raise VersionConflict
    return customer


def _editable(customer):
    if customer.status in (Status.MERGED, Status.ANONYMISED):
        raise Refused("Cette fiche ne se modifie plus.", code="CLIENT_INACTIF")


def update(customer_id, *, expected_version, contacts=None, addresses=None, **changes) -> Customer:
    unknown = set(changes) - EDITABLE
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        customer = _locked(customer_id, expected_version)
        _editable(customer)
        if customer.walk_in_establishment_id and (
            changes.get("credit_limit") or changes.get("payment_days")
        ):
            raise Refused("Le client de passage ne peut pas avoir de compte à crédit.")
        before = snapshot(customer)
        for name, value in changes.items():
            setattr(customer, name, value)
        _check_identity(customer)
        _check_company(customer)
        if contacts is not None:
            contacts = _clean_contacts(contacts)
        if addresses is not None:
            addresses = _clean_addresses(list(addresses))
        customer.search_text = _search_text(customer)
        customer.version += 1
        customer.full_clean(
            exclude=["organisation"], validate_unique=False, validate_constraints=False
        )
        customer.save()
        _write_children(customer, contacts, addresses)
        audit.record("customer.edit", customer, before=before, after=snapshot(customer))
    return customer


def set_archived(customer_id, archived: bool) -> Customer:
    """Archiver masque la fiche des recherches ; elle ne se supprime jamais (RG-CLI-04)."""
    with transaction.atomic():
        customer = _locked(customer_id)
        _editable(customer)
        if customer.walk_in_establishment_id:
            raise Refused("Le client de passage ne s'archive pas.")
        target = Status.ARCHIVED if archived else Status.ACTIVE
        if customer.status == target:
            return customer
        before = {"status": customer.status}
        customer.status = target
        customer.version += 1
        customer.save()
        audit.record(
            "customer.archive" if archived else "customer.reactivate",
            customer,
            before=before,
            after={"status": target},
        )
    return customer


def walk_in(establishment_id) -> Customer:
    """Fiche générique de l'établissement, créée à la première vente sans identité."""
    with transaction.atomic():
        establishment = Establishment.objects.get(pk=establishment_id)
        customer = Customer.objects.filter(walk_in_establishment=establishment).first()
        if customer is None:
            customer = Customer(
                kind=Kind.PERSON,
                category=Customer.Category.INDIVIDUAL,
                last_name=f"{WALK_IN_NAME} – {establishment.name}",
                walk_in_establishment=establishment,
                origin_module="socle",
            )
            customer.number = _next_number()
            customer.search_text = _search_text(customer)
            customer.save()
            audit.record("customer.create", customer, after={"walk_in": str(establishment.pk)})
    return customer


def find_or_create(*, name: str, phone: str = "", email: str = "", origin_module: str = ""):
    """Service des modules (11.2) : retrouve la fiche par téléphone ou e-mail, sinon la crée."""
    contacts = []
    if phone:
        contacts.append({"channel": Channel.PHONE, "value": phone})
    if email:
        contacts.append({"channel": Channel.EMAIL, "value": email})
    contacts = _clean_contacts(contacts)
    candidates = find_duplicates(
        phones=[c["value"] for c in contacts if c["channel"] == Channel.PHONE],
        emails=[c["value"] for c in contacts if c["channel"] == Channel.EMAIL],
    )
    if candidates:
        return resolve(candidates[0]["id"]), False
    customer = create(
        kind=Kind.PERSON, last_name=name, contacts=contacts, force=True, origin_module=origin_module
    )
    return customer, True


# Données sensibles (EF-SOC-03).


def has_identity(customer_id) -> bool:
    """Une pièce d'identité est enregistrée ; aucune valeur lue, donc rien à journaliser."""
    return CustomerIdentityDocument.objects.filter(customer_id=customer_id).exists()


def read_sensitive(customer_id) -> dict:
    """Chaque consultation est journalisée, sans les valeurs elles-mêmes."""
    customer = Customer.objects.get(pk=customer_id)
    fernet = mfa._fernet()
    documents = [
        {
            "id": d.pk,
            "doc_type": d.doc_type,
            "number": fernet.decrypt(d.number_encrypted.encode()).decode(),
            "valid_until": d.valid_until,
            "country": d.country,
        }
        for d in CustomerIdentityDocument.objects.filter(customer=customer).order_by("created_at")
    ]
    audit.record("customer.sensitive_view", customer, after={"documents": len(documents)})
    return {
        "birth_date": customer.birth_date,
        "nationality": customer.nationality,
        "documents": documents,
    }


def update_sensitive(customer_id, *, birth_date=None, nationality="", documents=(), force=False):
    with transaction.atomic():
        customer = _locked(customer_id)
        _editable(customer)
        if customer.walk_in_establishment_id:
            raise Refused("Le client de passage ne porte aucune donnée sensible.")
        numbers = [d["number"] for d in documents]
        if not force:
            candidates = find_duplicates(
                documents=numbers,
                name=customer.display_name,
                birth_date=birth_date,
                exclude=customer.pk,
            )
            if candidates:
                raise Duplicate(candidates)
        customer.birth_date = birth_date
        customer.nationality = (nationality or "").upper()
        customer.version += 1
        customer.save()
        fernet = mfa._fernet()
        CustomerIdentityDocument.objects.filter(customer=customer).delete()
        for document in documents:
            if not document["number"].strip():
                raise Refused("Le numéro de la pièce est obligatoire.")
            CustomerIdentityDocument.objects.create(
                customer=customer,
                doc_type=document["doc_type"],
                number_encrypted=fernet.encrypt(document["number"].strip().encode()).decode(),
                number_hash=document_hash(document["number"]),
                valid_until=document.get("valid_until"),
                country=document.get("country", "").upper(),
            )
        # L'audit garde le fait, pas les valeurs (données personnelles).
        audit.record(
            "customer.sensitive_edit",
            customer,
            before={"documents": "masqué"},
            after={"documents": len(documents), "birth_date": bool(birth_date)},
        )
    return customer


def _absorbed(customer) -> list[Customer]:
    """Fiches fusionnées dans celle-ci, directement ou non : elles gardent leur ancien nom."""
    found, parents = [], [customer]
    while parents:
        parents = list(Customer.objects.select_for_update().filter(merged_into__in=parents))
        found += parents
    return found


def _erase(customer) -> None:
    customer.first_name = ""
    customer.last_name = ANONYMOUS_NAME if customer.kind == Kind.PERSON else ""
    customer.company_name = ANONYMOUS_NAME if customer.kind == Kind.COMPANY else ""
    customer.tax_identifiers = []
    customer.notes = ""
    customer.birth_date = None
    customer.nationality = ""
    customer.credit_limit = None
    customer.search_text = ""
    customer.version += 1
    customer.save()
    # Avant d'effacer les contacts : le CRM en garde l'empreinte dans sa liste d'opposition.
    for handler in ANONYMISATION_HANDLERS:
        handler(customer)
    for model in (CustomerContact, CustomerAddress, CustomerIdentityDocument):
        model.objects.filter(customer=customer).delete()


def anonymise(customer_id) -> Customer:
    """Irréversible. Les pièces émises gardent le nom figé à leur émission (RG-CLI-05, 09)."""
    with transaction.atomic():
        customer = _locked(customer_id)
        _editable(customer)
        if customer.walk_in_establishment_id:
            raise Refused("Le client de passage ne s'anonymise pas.")
        absorbed = _absorbed(customer)
        reasons = list(
            dict.fromkeys(
                reason
                for row in (customer, *absorbed)
                for check in ANONYMISATION_BLOCKERS
                for reason in check(row)
            )
        )
        if reasons:
            raise Refused(
                f"Anonymisation impossible : {'; '.join(reasons)}.", code="ANONYMISATION_BLOQUEE"
            )
        before = {"status": customer.status}
        customer.status = Status.ANONYMISED
        for row in (customer, *absorbed):  # Une fiche fusionnée garde son renvoi (RG-CLI-06).
            _erase(row)
        audit.record(
            "customer.anonymise", customer, before=before, after={"status": customer.status}
        )
    return customer


# Fusion (section 3.3, workflow 9.6).

# Autres modules (réservations du PMS…) : fonctions (conservée, fusionnée) appelées pendant la
# fusion pour reporter leurs propres références, comme ANONYMISATION_BLOCKERS.
MERGE_HANDLERS = []
MERGE_FIELDS = sorted(EDITABLE - {"kind"})


def duplicate_pairs(limit=50) -> list[dict]:
    """Paires suggérées : même téléphone, e-mail ou pièce, ou même nom et date de naissance."""
    from django.db.models import Count

    base = Customer.objects.filter(walk_in_establishment=None).exclude(
        status__in=[Status.MERGED, Status.ANONYMISED]
    )
    pairs = {}

    def add(ids, reason):
        ids = sorted({str(i) for i in ids})
        for index, first in enumerate(ids):
            for second in ids[index + 1 :]:
                entry = pairs.setdefault((first, second), set())
                entry.add(reason)

    shared = (
        CustomerContact.objects.filter(customer__in=base)
        .values("channel", "value")
        .annotate(n=Count("customer", distinct=True))
        .filter(n__gt=1)
    )
    for row in shared:
        ids = CustomerContact.objects.filter(
            customer__in=base, channel=row["channel"], value=row["value"]
        ).values_list("customer_id", flat=True)
        add(ids, "telephone" if row["channel"] == Channel.PHONE else "email")
    documents = (
        CustomerIdentityDocument.objects.filter(customer__in=base)
        .values("number_hash")
        .annotate(n=Count("customer", distinct=True))
        .filter(n__gt=1)
    )
    for row in documents:
        ids = CustomerIdentityDocument.objects.filter(
            customer__in=base, number_hash=row["number_hash"]
        ).values_list("customer_id", flat=True)
        add(ids, "piece_identite")
    people = (
        base.exclude(birth_date=None)
        .values("search_text", "birth_date")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
    )
    for row in people:
        ids = base.filter(search_text=row["search_text"], birth_date=row["birth_date"])
        add(ids.values_list("id", flat=True), "nom_naissance")
    by_id = {str(c.pk): c for c in base.filter(pk__in={i for pair in pairs for i in pair})}
    return [
        {"first": by_id[a], "second": by_id[b], "reasons": sorted(reasons)}
        for (a, b), reasons in list(pairs.items())[:limit]
        if a in by_id and b in by_id
    ]


def merge(keep_id, drop_id, *, choices=None) -> Customer:
    """Deux fiches deviennent une ; la fusionnée reste lisible avec un renvoi (RG-CLI-08).

    `choices` : {champ: "drop"} pour garder la valeur de la fiche fusionnée ; par défaut,
    celle de la fiche conservée, ou celle de l'autre si la conservée est vide. Factures,
    encaissements, bons, contacts, adresses, pièces et exonérations passent à la fiche
    conservée ; les pièces émises gardent le nom figé à leur émission (RG-CLI-05).
    """
    from ..models import GiftCard, Invoice, Payment, Reminder, StatementSending, TaxExemption

    choices = choices or {}
    unknown = set(choices) - set(MERGE_FIELDS)
    if unknown:
        raise Refused(f"Champ non fusionnable : {', '.join(sorted(unknown))}.")
    if str(keep_id) == str(drop_id):
        raise Refused("Choisissez deux fiches différentes.", code="FUSION_IMPOSSIBLE")
    with transaction.atomic():
        rows = {
            str(c.pk): c
            for c in Customer.objects.select_for_update().filter(pk__in=[keep_id, drop_id])
        }
        keep, drop = rows.get(str(keep_id)), rows.get(str(drop_id))
        if keep is None or drop is None:
            raise Customer.DoesNotExist
        for customer in (keep, drop):
            if customer.walk_in_establishment_id:
                raise Refused("Le client de passage ne se fusionne pas.", code="FUSION_IMPOSSIBLE")
            if customer.status in (Status.MERGED, Status.ANONYMISED):
                raise Refused(
                    f"La fiche {customer.number} est déjà fusionnée ou anonymisée.",
                    code="FUSION_IMPOSSIBLE",
                )
        if keep.kind != drop.kind:
            raise Refused(
                "Une personne et une société ne se fusionnent pas.", code="FUSION_IMPOSSIBLE"
            )
        before = {"kept": snapshot(keep), "merged": snapshot(drop)}
        for field in MERGE_FIELDS:
            mine, theirs = getattr(keep, field), getattr(drop, field)
            if choices.get(field) == "drop" or (choices.get(field) is None and not mine):
                setattr(keep, field, theirs)
        if str(keep.company_id) == str(keep.pk) or str(keep.company_id) == str(drop.pk):
            keep.company_id = None
        # Données sensibles : celles de la fiche conservée, complétées par l'autre.
        keep.birth_date = keep.birth_date or drop.birth_date
        keep.nationality = keep.nationality or drop.nationality
        # D'abord la fiche fusionnée : la base n'accepte de déplacer une pièce émise que vers
        # la fiche dans laquelle son client a été fusionné.
        drop.status = Status.MERGED
        drop.merged_into = keep
        drop.version += 1
        drop.save()
        existing = set(keep.contacts.values_list("channel", "value"))
        for contact in drop.contacts.all():
            if (contact.channel, contact.value) in existing:
                contact.delete()
            else:
                contact.customer = keep
                contact.is_primary = False
                contact.save()
        drop.addresses.update(customer=keep)
        drop.documents.update(customer=keep)
        TaxExemption.objects.filter(customer=drop).update(customer=keep)
        Customer.objects.filter(company=drop).exclude(pk=keep.pk).update(company=keep)
        moved = {
            "invoices": Invoice.objects.filter(customer=drop).update(customer=keep),
            "payments": Payment.objects.filter(customer=drop).update(customer=keep),
            "gift_cards": GiftCard.objects.filter(customer=drop).update(customer=keep),
            "reminders": Reminder.objects.filter(customer=drop).update(customer=keep),
            "statements": StatementSending.objects.filter(customer=drop).update(customer=keep),
        }
        for handler in MERGE_HANDLERS:
            handler(keep, drop)
        keep.search_text = _search_text(keep)
        keep.version += 1
        keep.save()
        audit.record(
            "customer.merge",
            keep,
            before=before,
            after={
                "kept": keep.number,
                "merged_number": drop.number,  # L'ancien numéro reste dans la trace.
                "choices": choices,
                "moved": moved,
            },
        )
        from . import published

        published.customer_merged(keep, drop)
    return keep


def credit_limit(customer) -> tuple[Decimal, str] | None:
    """Plafond d'un compte société et sa devise ; None : pas de compte à crédit."""
    if customer.kind != Kind.COMPANY or customer.credit_limit is None:
        return None
    organisation = Organisation.objects.get(pk=customer.organisation_id)
    return customer.credit_limit, customer.currency or organisation.base_currency


def credit_accounts() -> list[Customer]:
    """Sociétés actives qui règlent sur compte (plafond de crédit renseigné)."""
    return list(
        Customer.objects.filter(
            kind=Kind.COMPANY, status=Status.ACTIVE, credit_limit__isnull=False
        ).order_by("company_name")
    )


def _main(customer, channel) -> str:
    row = (
        CustomerContact.objects.filter(customer=customer, channel=channel)
        .order_by("-is_primary", "created_at")
        .first()
    )
    return row.value if row else ""


def email_of(customer) -> str:
    """Adresse e-mail principale, ou vide (interface des modules)."""
    return _main(customer, Channel.EMAIL)


def phone_of(customer) -> str:
    """Téléphone principal, ou vide."""
    return _main(customer, Channel.PHONE)


def complete_identity(
    customer_id, *, document, birth_date=None, nationality="", force=False
) -> Customer:
    """Ajoute une pièce vérifiée sans effacer celles déjà connues (pré-enregistrement).

    Date de naissance et nationalité ne remplacent jamais une valeur déjà enregistrée.
    """
    with transaction.atomic():
        known = read_sensitive(customer_id)
        documents = [
            {k: d[k] for k in ("doc_type", "number", "valid_until", "country")}
            for d in known["documents"]
        ]
        if document_hash(document["number"]) not in {document_hash(d["number"]) for d in documents}:
            documents.append(document)
        return update_sensitive(
            customer_id,
            birth_date=known["birth_date"] or birth_date,
            nationality=known["nationality"] or nationality,
            documents=documents,
            force=force,
        )

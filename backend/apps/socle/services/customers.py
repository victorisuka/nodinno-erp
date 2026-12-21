"""Clients : interface de service du socle (spécifications du Socle, sections 3 et 11.2).

Les autres modules passent par ces fonctions, jamais par les tables (décision S7). Toutes
s'exécutent dans le contexte d'une organisation.
"""

import hashlib
import hmac
import unicodedata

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
ANONYMISATION_BLOCKERS = []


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


def anonymise(customer_id) -> Customer:
    """Irréversible. Les pièces émises gardent le nom figé à leur émission (RG-CLI-05, 09)."""
    with transaction.atomic():
        customer = _locked(customer_id)
        _editable(customer)
        if customer.walk_in_establishment_id:
            raise Refused("Le client de passage ne s'anonymise pas.")
        reasons = [reason for check in ANONYMISATION_BLOCKERS for reason in check(customer)]
        if reasons:
            raise Refused(
                f"Anonymisation impossible : {'; '.join(reasons)}.", code="ANONYMISATION_BLOQUEE"
            )
        before = {"status": customer.status}
        customer.first_name = ""
        customer.last_name = ANONYMOUS_NAME if customer.kind == Kind.PERSON else ""
        customer.company_name = ANONYMOUS_NAME if customer.kind == Kind.COMPANY else ""
        customer.tax_identifiers = []
        customer.notes = ""
        customer.birth_date = None
        customer.nationality = ""
        customer.credit_limit = None
        customer.search_text = ""
        customer.status = Status.ANONYMISED
        customer.version += 1
        customer.save()
        for model in (CustomerContact, CustomerAddress, CustomerIdentityDocument):
            model.objects.filter(customer=customer).delete()
        audit.record(
            "customer.anonymise", customer, before=before, after={"status": customer.status}
        )
    return customer

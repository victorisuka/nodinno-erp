"""Fournisseurs de l'organisation (spécifications, 3.1, 3.2 et 3.5)."""

from django.db import transaction
from django.db.models import Q

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.services import money
from apps.socle.services.customers import normalise_email, normalise_phone, simplify

from ..models import (
    ListStatus,
    PaymentTerm,
    Supplier,
    SupplierAddress,
    SupplierBankAccount,
    SupplierCategory,
    SupplierContact,
    SupplierEstablishment,
)
from . import common, lists

Status = Supplier.Status
FIELDS = {
    "name",
    "tax_identifiers",
    "category_id",
    "payment_term_id",
    "currency",
    "language",
    "lead_time_days",
    "delivery_days",
    "minimum_order",
    "notes",
}
# Formes de société : « Bralima SARL » et « BRALIMA » sont la même maison.
FORMS = {"sarl", "sarlu", "sa", "sas", "sasu", "sprl", "spri", "ets", "scs", "snc", "ltd", "sca"}


class Duplicate(Exception):
    """Une fiche proche existe : l'écran propose de l'utiliser."""

    def __init__(self, candidates):
        super().__init__("Doublon probable")
        self.candidates = candidates


def _key(name) -> str:
    words = [simplify(word) for word in name.replace(".", "").split()]
    return "".join(word for word in words if word not in FORMS) or simplify(name)


# Lecture.


def search(query="", *, establishment_id=None, statuses=(Status.ACTIVE, Status.BLOCKED)):
    """`establishment_id` : seulement ceux que cet établissement utilise."""
    rows = Supplier.objects.filter(status__in=statuses)
    if establishment_id:
        rows = rows.filter(places__establishment_id=establishment_id)
    query = (query or "").strip()
    if query:
        condition = Q(code__icontains=query)
        if key := simplify(query):
            condition |= Q(search_text__contains=key)
        rows = rows.filter(condition)
    return rows.order_by("name", "pk")


def resolve(supplier_id) -> Supplier:
    """Une fiche fusionnée renvoie à celle qui a été gardée (RG-FOU-07)."""
    supplier = Supplier.objects.get(pk=supplier_id)
    while supplier.merged_into_id:
        supplier = Supplier.objects.get(pk=supplier.merged_into_id)
    return supplier


def is_open(supplier, establishment_id) -> bool:
    return supplier.places.filter(establishment_id=establishment_id).exists()


def available(establishment_id, supplier_id) -> Supplier:
    """Fournisseur à qui cet établissement peut commander (RG-FOU-02)."""
    supplier = Supplier.objects.get(pk=supplier_id)
    if supplier.status != Status.ACTIVE:
        raise Refused(
            f"{supplier.name} est bloqué, archivé ou fusionné.", code="FOURNISSEUR_INDISPONIBLE"
        )
    if not is_open(supplier, establishment_id):
        raise Refused(
            f"{supplier.name} n'est pas ouvert à cet établissement.",
            code="FOURNISSEUR_INDISPONIBLE",
        )
    return supplier


def find_duplicates(*, name="", phones=(), emails=(), tax_identifiers=(), exclude=None) -> list:
    """Fiches proches par le nom, l'identifiant fiscal, le téléphone ou l'e-mail (3.1)."""
    phones, emails, key = set(phones), set(emails), _key(name) if name else ""
    numbers = {simplify(row["value"]) for row in tax_identifiers} - {""}
    found = []
    rows = Supplier.objects.exclude(status=Status.MERGED).exclude(pk=exclude)
    for row in rows.order_by("name").prefetch_related("contacts"):
        reasons, other = [], _key(row.name)
        close = min(len(key), len(other)) >= 5 and (key in other or other in key)
        if key and (key == other or close):
            reasons.append("nom")
        if numbers & {simplify(n["value"]) for n in row.tax_identifiers}:
            reasons.append("identifiant_fiscal")
        contacts = row.contacts.all()
        if phones & {c.phone for c in contacts}:
            reasons.append("telephone")
        if emails & {c.email for c in contacts}:
            reasons.append("email")
        if reasons:
            found.append({"id": row.pk, "code": row.code, "name": row.name, "reasons": reasons})
    return found


# Écriture.


def _clean(values, supplier=None) -> dict:
    if "name" in values:
        values["name"] = " ".join(values["name"].split())
        if not values["name"]:
            raise Refused("Indiquez la raison sociale.", code="NOM_OBLIGATOIRE")
        values["search_text"] = simplify(values["name"])
    if values.get("currency"):
        values["currency"] = money.currency(values["currency"]).code
    if "tax_identifiers" in values:
        values["tax_identifiers"] = [
            {"type": row["type"].strip(), "value": row["value"].strip()}
            for row in values["tax_identifiers"]
            if row["value"].strip()
        ]
    if "delivery_days" in values:
        values["delivery_days"] = sorted(set(values["delivery_days"]))
    for field, model in (("category_id", SupplierCategory), ("payment_term_id", PaymentTerm)):
        # Un choix archivé depuis reste sur la fiche qui l'a déjà.
        if values.get(field) and str(values[field]) != str(getattr(supplier, field, None)):
            lists.known(model, values[field])
    return values


def _clean_contacts(contacts) -> list[dict]:
    """Un contact principal, avec un e-mail : c'est lui qui reçoit les commandes."""
    cleaned = []
    for row in contacts:
        contact = {
            "name": row.get("name", "").strip(),
            "role": row.get("role", "").strip(),
            "phone": normalise_phone(row["phone"]) if row.get("phone", "").strip() else "",
            "email": normalise_email(row["email"]) if row.get("email", "").strip() else "",
            "is_primary": bool(row.get("is_primary")),
        }
        if not (contact["name"] or contact["phone"] or contact["email"]):
            continue
        cleaned.append(contact)
    reachable = [c for c in cleaned if c["email"]]
    primary = next((c for c in reachable if c["is_primary"]), reachable[0] if reachable else None)
    for contact in cleaned:
        contact["is_primary"] = contact is primary
    return cleaned


def _write_children(supplier, contacts=None, addresses=None) -> None:
    if contacts is not None:
        supplier.contacts.all().delete()
        for position, row in enumerate(contacts):
            SupplierContact.objects.create(supplier=supplier, position=position, **row)
    if addresses is not None:
        supplier.addresses.all().delete()
        for position, row in enumerate(addresses):
            if not row["lines"].strip():
                raise Refused("Une adresse a au moins une ligne.", code="ADRESSE_INVALIDE")
            SupplierAddress.objects.create(
                supplier=supplier,
                position=position,
                kind=row["kind"],
                lines=row["lines"].strip(),
                city=row.get("city", "").strip(),
                country=row.get("country", "").strip().upper(),
            )


def snapshot(supplier) -> dict:
    fields = sorted(FIELDS | {"code", "status"})
    data = {field: common.plain(getattr(supplier, field)) for field in fields}
    data["contacts"] = [f"{c.name} {c.phone} {c.email}".strip() for c in supplier.contacts.all()]
    data["addresses"] = [f"{a.kind} : {a.lines} {a.city}" for a in supplier.addresses.all()]
    return data


def _free_code() -> str:
    number = Supplier.objects.count() + 1
    while Supplier.objects.filter(code=f"F{number:04d}").exists():
        number += 1
    return f"F{number:04d}"


def create(
    *, establishment_id, code="", contacts=(), addresses=(), force=False, **values
) -> Supplier:
    """Ouvert à l'établissement qui le crée. Lève Duplicate si une fiche proche existe."""
    unknown = set(values) - FIELDS
    if unknown:
        raise Refused(f"Champ inconnu : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        contacts = _clean_contacts(contacts)
        supplier = Supplier(code=code.strip().upper() or _free_code(), **_clean(values))
        if not force:
            near = find_duplicates(
                name=supplier.name,
                phones=[c["phone"] for c in contacts if c["phone"]],
                emails=[c["email"] for c in contacts if c["email"]],
                tax_identifiers=supplier.tax_identifiers,
            )
            if near:
                raise Duplicate(near)
        common.save(supplier, f"Le code {supplier.code} est déjà pris.")
        _write_children(supplier, contacts, addresses)
        SupplierEstablishment.objects.create(supplier=supplier, establishment_id=establishment_id)
        audit.record("supplier.create", supplier, after=snapshot(supplier))
        common.changed()
    return supplier


def _editable(supplier) -> None:
    if supplier.status in (Status.MERGED, Status.ARCHIVED):
        raise Refused(
            "Cette fiche est archivée ou fusionnée : elle ne se modifie plus.",
            code="FOURNISSEUR_INDISPONIBLE",
        )


def update(supplier_id, *, expected_version, contacts=None, addresses=None, **changes) -> Supplier:
    """Le code ne change pas : il est sur les pièces déjà émises."""
    unknown = set(changes) - FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        supplier = common.locked(Supplier, supplier_id, expected_version)
        _editable(supplier)
        before = snapshot(supplier)
        for field, value in _clean(changes, supplier).items():
            setattr(supplier, field, value)
        supplier.version += 1
        supplier.save()
        _write_children(
            supplier, None if contacts is None else _clean_contacts(contacts), addresses
        )
        audit.record("supplier.edit", supplier, before=before, after=snapshot(supplier))
        common.changed()
    return supplier


def set_open(supplier_id, establishment_id, opened: bool) -> Supplier:
    """Chaque établissement choisit les fournisseurs qu'il utilise (décision A1)."""
    with transaction.atomic():
        supplier = common.locked(Supplier, supplier_id)
        if opened:
            _editable(supplier)
        if is_open(supplier, establishment_id) == opened:
            return supplier
        if opened:
            SupplierEstablishment.objects.create(
                supplier=supplier, establishment_id=establishment_id
            )
        else:
            supplier.places.filter(establishment_id=establishment_id).delete()
            supplier.supplies.filter(
                stock_item__establishment_id=establishment_id, is_preferred=True
            ).update(is_preferred=False)
        action = "supplier.open" if opened else "supplier.close"
        audit.record(action, supplier, after={"establishment": str(establishment_id)})
        common.changed()
    return supplier


def block(supplier_id, *, reason, invoices=False) -> Supplier:
    """Plus de commande ; ce qui est déjà commandé reste recevable (3.2)."""
    reason = reason.strip()
    if not reason:
        raise Refused("Indiquez pourquoi ce fournisseur est bloqué.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        supplier = common.locked(Supplier, supplier_id)
        _editable(supplier)
        changes = {"status": Status.BLOCKED, "block_reason": reason, "block_invoices": invoices}
        common.apply(supplier, changes, action="supplier.block")
    return supplier


def unblock(supplier_id) -> Supplier:
    with transaction.atomic():
        supplier = common.locked(Supplier, supplier_id)
        if supplier.status == Status.BLOCKED:
            changes = {"status": Status.ACTIVE, "block_reason": "", "block_invoices": False}
            common.apply(supplier, changes, action="supplier.unblock")
    return supplier


def set_archived(supplier_id, archived: bool) -> Supplier:
    """Jamais supprimé (RG-FOU-01). Un fournisseur bloqué se débloque d'abord."""
    with transaction.atomic():
        supplier = common.locked(Supplier, supplier_id)
        source, target = (
            (Status.ACTIVE, Status.ARCHIVED) if archived else (Status.ARCHIVED, Status.ACTIVE)
        )
        if supplier.status == target:
            return supplier
        if supplier.status != source:
            raise Refused(
                "Seul un fournisseur actif s'archive : débloquez-le d'abord.",
                code="FOURNISSEUR_INDISPONIBLE",
            )
        if archived:
            supplier.supplies.filter(is_preferred=True).update(is_preferred=False)
        action = "supplier.archive" if archived else "supplier.reactivate"
        common.apply(supplier, {"status": target}, action=action)
    return supplier


# Autres pièces (commandes, factures) : fonctions (gardé, fusionné) ajoutées par les lots suivants.
MERGE_HANDLERS = []


def merge(keep_id, drop_id) -> Supplier:
    """La fiche fusionnée reste lisible et renvoie à l'autre (RG-FOU-07).

    Un article vendu par les deux garde ses prix sur chaque fiche : celle qui est gardée fait foi.
    Les coordonnées bancaires ne suivent pas : elles se proposent et se valident à nouveau.
    """
    if str(keep_id) == str(drop_id):
        raise Refused("Choisissez deux fiches différentes.", code="FUSION_IMPOSSIBLE")
    with transaction.atomic():
        rows = {
            str(row.pk): row
            for row in Supplier.objects.select_for_update()
            .filter(pk__in=[keep_id, drop_id])
            .order_by("pk")
        }
        if len(rows) != 2:
            raise Supplier.DoesNotExist
        keep, drop = rows[str(keep_id)], rows[str(drop_id)]
        if keep.status != Status.ACTIVE or drop.status == Status.MERGED:
            raise Refused(
                "La fiche gardée doit être active, et l'autre pas déjà fusionnée.",
                code="FUSION_IMPOSSIBLE",
            )
        before = {"kept": snapshot(keep), "merged": snapshot(drop)}
        for field in FIELDS - {"name", "language"}:
            if getattr(keep, field) in (None, "", []):
                setattr(keep, field, getattr(drop, field))
        held = {(c.phone, c.email) for c in keep.contacts.all()}
        for contact in drop.contacts.all():
            if (contact.phone, contact.email) not in held:
                contact.supplier = keep
                contact.is_primary = False
                contact.position += len(held)
                contact.save()
        drop.addresses.update(supplier=keep)
        drop.documents.update(supplier=keep)
        places = set(keep.places.values_list("establishment_id", flat=True))
        drop.places.exclude(establishment_id__in=places).update(supplier=keep)
        drop.places.all().delete()
        sold = keep.supplies.values("stock_item_id")
        moved = drop.supplies.exclude(stock_item_id__in=sold).update(supplier=keep)
        drop.supplies.update(is_preferred=False, status=ListStatus.ARCHIVED)
        drop.bank_accounts.filter(status=SupplierBankAccount.Status.PENDING).update(
            status=SupplierBankAccount.Status.REJECTED
        )
        if not keep.contacts.filter(is_primary=True).exists():
            first = keep.contacts.exclude(email="").order_by("position").first()
            if first:
                first.is_primary = True
                first.save()
        drop.status, drop.merged_into = Status.MERGED, keep
        drop.block_reason, drop.block_invoices = "", False
        for handler in MERGE_HANDLERS:
            handler(keep, drop)
        for row in (keep, drop):
            row.version += 1
            row.save()
        audit.record(
            "supplier.merge",
            keep,
            before=before,
            after={"kept": keep.code, "merged": drop.code, "items": moved},
        )
        common.changed()
    return keep

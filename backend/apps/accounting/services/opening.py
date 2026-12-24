"""Reprise des soldes de l'ancien système (section 4.1, étape 5).

Deux fichiers CSV : la balance générale, et le détail des comptes collectifs par tiers et par
pièce. Tout se contrôle d'abord ; l'import donne ensuite une seule écriture d'ouverture, en
brouillard, qu'une autre personne valide. Avant validation, un nouvel import la remplace.
"""

import hashlib
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, csv_files
from apps.purchasing.models import Supplier
from apps.socle.models import Currency, Customer, Invoice
from apps.socle.services import money

from ..models import Account, Department, Entry, FiscalYear, ThirdParty
from . import accounts, chain, common, entries, ledgers, third_parties
from .integration import Party

ZERO = Decimal(0)
MAX_BYTES, MAX_LINES, MAX_ISSUES = 2 * 1024 * 1024, 5000, 100
FILE, INCOHERENT = "IMPORT_INVALIDE", "BALANCE_INCOHERENTE"
BALANCE, PARTIES = "balance", "tiers"
MONEY = {
    "debit": ("solde débit", "solde debit", "débit", "debit"),
    "credit": ("solde crédit", "solde credit", "crédit", "credit"),
    "currency": ("devise", "devise d'origine"),
    "original": ("montant d'origine", "montant en devise"),
    "establishment": ("établissement", "etablissement"),
}
NUMBER = ("compte", "numéro", "numero", "n°")
HEADERS = {
    BALANCE: {
        "number": NUMBER,
        "label": ("intitulé", "intitule", "libellé", "libelle"),
        "department": ("service",),
        **MONEY,
    },
    PARTIES: {
        "number": NUMBER,
        "code": ("code tiers", "code"),
        "name": ("tiers", "nom", "nom du tiers"),
        "document": ("n° de pièce", "n° pièce", "pièce", "piece", "facture"),
        "day": ("date de pièce", "date"),
        "due": ("échéance", "echeance"),
        **MONEY,
    },
}
NEEDED = {BALANCE: {"number", "debit", "credit"}, PARTIES: {"number", "code", "debit", "credit"}}


class _Bad(Exception):
    """Ligne à corriger dans le fichier."""


@dataclass
class _Item:
    account: Account
    site: object
    amount: Decimal  # Positif au débit, négatif au crédit.
    values: dict


def _rows(kind, content) -> list[tuple[int, dict]]:
    if len(content) > MAX_BYTES:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code=FILE)
    if content.startswith(b"PK"):
        raise Refused("Enregistrez le classeur au format CSV, puis importez-le.", code=FILE)
    lines = csv_files.rows(content)
    columns = csv_files.columns(lines[0], HEADERS[kind]) if lines else {}
    if missing := NEEDED[kind] - set(columns):
        names = ", ".join(f"« {HEADERS[kind][name][0]} »" for name in sorted(missing))
        raise Refused(f"Fichier « {kind} » : il manque la colonne {names}.", code=FILE)
    found = [
        (
            rank,
            {
                name: row[columns[name]].strip()
                if name in columns and columns[name] < len(row)
                else ""
                for name in HEADERS[kind]
            },
        )
        for rank, row in enumerate(lines[1:], start=2)
        if any(cell.strip() for cell in row)
    ]
    if len(found) > MAX_LINES:
        raise Refused(f"{MAX_LINES} lignes au plus par fichier.", code=FILE)
    return found


def _amount(raw) -> Decimal:
    if not raw:
        return ZERO
    try:
        return csv_files.decimal(raw)
    except ValueError:
        raise _Bad(f"montant illisible : {raw[:30]}") from None


def _date(raw):
    if not raw:
        return None
    try:
        return csv_files.date(raw)
    except ValueError:
        raise _Bad(f"date illisible : {raw[:30]}") from None


class _Reader:
    """Lit et contrôle les deux fichiers contre le dossier, sans rien écrire."""

    def __init__(self, ledger, year, establishment_id, department_id):
        self.ledger, self.year = ledger, year
        rows = accounts.with_children(Account.objects.filter(ledger=ledger))
        self.accounts = {row.number: row for row in rows}
        self.places = {
            place.name.casefold(): place.pk for place in ledgers.places(ledger.legal_entity_id)
        }
        if establishment_id not in self.places.values():
            raise Refused("Choisissez un établissement de la société.", code="AXE_OBLIGATOIRE")
        self.establishment_id = establishment_id
        services = Department.objects.filter(ledger=ledger, status=Department.Status.ACTIVE)
        self.departments = {row.code.casefold(): row.pk for row in services}
        self.department = services.get(pk=department_id).pk if department_id else None
        self.currencies = set(Currency.objects.values_list("code", flat=True))
        self.issues = []

    def _item(self, row) -> _Item | None:
        account = self.accounts.get(row["number"])
        amount = _amount(row["debit"]) - _amount(row["credit"])
        if not amount:
            return None
        if account is None:
            raise _Bad("ce compte n'est pas dans le plan")
        if account.status != Account.Status.ACTIVE or account.subdivided:
            raise _Bad("ce compte est fermé ou subdivisé : choisissez un sous-compte")
        if money.quantize(amount, self.ledger.currency) != amount:
            raise _Bad(f"trop de décimales pour {self.ledger.currency}")
        site = self.establishment_id
        if name := row["establishment"]:
            site = self.places.get(name.casefold())
            if site is None:
                raise _Bad(f"établissement inconnu : {name[:60]}")
        return _Item(account, site, amount, self._origin(account, amount, row))

    def _origin(self, account, amount, row) -> dict:
        """Montant dans une autre devise ; le taux s'en déduit."""
        code = row["currency"].upper()
        if code == self.ledger.currency:
            code = ""
        if account.currency and account.currency != (code or self.ledger.currency):
            raise _Bad(f"ce compte est tenu en {account.currency} : indiquez le montant d'origine")
        if not code:
            return {}
        if code not in self.currencies:
            raise _Bad(f"devise inconnue : {code[:10]}")
        original = abs(_amount(row["original"]))
        if not original:
            raise _Bad(f"indiquez le montant d'origine en {code}")
        if money.quantize(original, code) != original:
            raise _Bad(f"trop de décimales pour {code}")
        return {
            "currency": code,
            "original_amount": original,
            "rate": (abs(amount) / original).quantize(Decimal(1).scaleb(-10)),
            "rate_date": self.year.kept_from,
        }

    def _each(self, kind, content, read) -> list[_Item]:
        found = []
        for rank, row in _rows(kind, content):
            try:
                if item := read(row):
                    found.append(item)
            except _Bad as problem:
                self.issues.append(
                    {
                        "file": kind,
                        "line": rank,
                        "number": row["number"][:20],
                        "message": str(problem),
                    }
                )
        return found

    def balance(self, content) -> list[_Item]:
        return self._each(BALANCE, content, self._general)

    def _general(self, row) -> _Item | None:
        item = self._item(row)
        if item and item.account.nature != Account.Nature.BALANCE:
            if self.year.kept_from == self.year.starts_on:
                raise _Bad(
                    "charges et produits repartent de zéro au premier jour de l'exercice : "
                    "reprenez le résultat en classe 1"
                )
            if item.account.number[0] in "67":
                service = row["department"]
                pk = self.departments.get(service.casefold()) if service else self.department
                if pk is None:
                    raise _Bad(f"service inconnu : {service[:20]}" if service else "sans service")
                item.values["department_id"] = pk
        return item

    def parties(self, content) -> list[_Item]:
        return self._each(PARTIES, content, self._party)

    def _party(self, row) -> _Item | None:
        item = self._item(row)
        if item is None:
            return None
        if not item.account.is_control:
            raise _Bad("ce compte ne se détaille pas par tiers")
        code = row["code"].upper()
        if not code or len(code) > 20:
            raise _Bad("code du tiers absent, ou de plus de 20 caractères")
        day, due = _date(row["day"]), _date(row["due"])
        if day and day >= self.year.kept_from:
            raise _Bad("une pièce reprise date d'avant le premier jour tenu ici")
        item.values |= {
            "code": code,
            "name": row["name"][:200],
            "document": row["document"][:60],
            # Sans échéance, la date de la pièce fait courir le retard.
            "due_on": due or day,
        }
        return item


def _controls(general, detail) -> list[dict]:
    """RG-TIE-01 : le détail par tiers égale le solde de chaque compte collectif."""
    totals = {}
    for rank, items in enumerate((general, detail)):
        for item in items:
            if item.account.is_control:
                row = totals.setdefault(item.account.number, [ZERO, ZERO])
                row[rank] += item.amount
    return [
        {"number": number, "balance": row[0], "detail": row[1], "gap": row[0] - row[1]}
        for number, row in sorted(totals.items())
    ]


def _year(ledger) -> FiscalYear:
    return FiscalYear.objects.filter(ledger=ledger).order_by("starts_on").first()


def _current(ledger) -> Entry | None:
    return (
        Entry.objects.filter(ledger=ledger, origin=Entry.Origin.OPENING)
        .exclude(status=Entry.Status.CORRECTED)
        .select_related("journal", "year")
        .first()
    )


def situation(ledger) -> dict:
    """Où en est la reprise : la date qu'elle prendra, et son écriture si elle existe."""
    entry = _current(ledger)
    return {
        "day": _year(ledger).kept_from,
        "entry_id": entry and entry.pk,
        "reference": chain.name(entry) if entry else "",
        "status": entry.status if entry else "",
        "total": entry.total if entry else None,
    }


def _owner(ledger, item) -> ThirdParty:
    """Le tiers du fichier : la fiche du Socle ou des Achats de même code, pour que les pièces à
    venir suivent le même compte ; sinon un tiers saisi ici."""
    account, code = item.account, item.values["code"]
    if account.number.startswith("41"):
        found = Customer.objects.filter(number=code, status=Customer.Status.ACTIVE).first()
        if found:
            party = Party(third_parties.SOCLE, str(found.pk), found.number, found.display_name)
            return third_parties.ensure(ledger, account, party)
    if account.number.startswith("40"):
        found = Supplier.objects.filter(code=code).exclude(status=Supplier.Status.MERGED).first()
        if found:
            party = Party("purchasing", str(found.pk), found.code, found.name)
            return third_parties.ensure(ledger, account, party)
    row = ThirdParty.objects.filter(ledger=ledger, account=account, code=code).first()
    if row:
        return row.merged_into or row
    row = ThirdParty(
        ledger=ledger,
        kind=third_parties.kind_of(account),
        account=account,
        code=code,
        name=item.values["name"] or code,
    )
    row.save()
    audit.record("third_party.create", row, after={"code": code, "account": account.number})
    return row


def _piece(ledger, owner, number):
    """La facture du Socle encore due : son règlement à venir la lettrera seul."""
    if not number or owner.source_module != third_parties.SOCLE:
        return None
    return (
        Invoice.objects.filter(
            number=number, legal_entity_id=ledger.legal_entity_id, customer_id=owner.source_id
        )
        .values_list("pk", flat=True)
        .first()
    )


def _content(ledger, general, detail) -> list[dict]:
    rows, owners = [], {}
    for item in general:
        if not item.account.is_control:
            rows.append((item, {}))
    for item in detail:
        key = (item.account.pk, item.values["code"])
        if key not in owners:
            owners[key] = _owner(ledger, item)
        document = item.values["document"]
        rows.append(
            (
                item,
                {
                    "third_party_id": owners[key].pk,
                    "label": document,
                    "piece_id": _piece(ledger, owners[key], document),
                },
            )
        )
    kept = ("currency", "original_amount", "rate", "rate_date", "due_on", "department_id")
    return [
        {
            "account_id": item.account.pk,
            "establishment_id": item.site,
            "debit" if item.amount > 0 else "credit": abs(item.amount),
            **{name: item.values[name] for name in kept if name in item.values},
            **more,
        }
        for item, more in rows
    ]


def run(
    ledger_id, balance, parties=None, *, establishment_id, department_id=None, confirm=False
) -> dict:
    """Contrôle les fichiers ; avec `confirm`, écrit le brouillard d'ouverture."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        current = _current(ledger)
        if current and current.status not in Entry.DRAFTS:
            raise Refused(
                f"La balance d'ouverture est déjà validée ({chain.name(current)}) : corrigez-la "
                "avant d'en importer une autre.",
                code="OUVERTURE_VALIDEE",
            )
        year = _year(ledger)
        reader = _Reader(ledger, year, establishment_id, department_id)
        general = reader.balance(balance)
        detail = reader.parties(parties) if parties else []
        controls = _controls(general, detail)
        debit = sum((item.amount for item in general if item.amount > 0), ZERO)
        credit = -sum((item.amount for item in general if item.amount < 0), ZERO)
        ready = (
            bool(general)
            and not reader.issues
            and debit == credit
            and not any(row["gap"] for row in controls)
        )
        report = {
            "day": year.kept_from,
            "accounts": len(general),
            "parties": len({(item.account.pk, item.values["code"]) for item in detail}),
            "debit": debit,
            "credit": credit,
            "controls": controls,
            "issues": reader.issues[:MAX_ISSUES],
            "ready": ready,
            "entry_id": None,
        }
        if not confirm:
            return report
        if not ready:
            raise Refused(
                "La balance n'est pas cohérente : corrigez les points signalés.", code=INCOHERENT
            )
        if current:
            entries.remove(ledger.pk, current.pk, expected_version=current.version)
        entry = entries.open_balance(
            ledger,
            day=year.kept_from,
            label="Balance d'ouverture",
            rows=_content(ledger, general, detail),
            maximum=2 * MAX_LINES,
        )
        audit.record(
            "ledger.opening",
            entry,
            after={
                "reference": chain.name(entry),
                "total": str(entry.total),
                "balance_sha256": hashlib.sha256(balance).hexdigest(),
                "parties_sha256": hashlib.sha256(parties).hexdigest() if parties else "",
            },
        )
        common.changed()
        return {**report, "entry_id": entry.pk}

"""Écritures : saisie, validation, correction et extourne (section 6).

Tout passe sous le verrou du dossier : deux personnes ne prennent jamais le même numéro, et un
mois ne se ferme pas pendant qu'une écriture y entre.
"""

import datetime
import logging
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, files, notifications, parameters, uploads
from apps.socle.models import Currency
from apps.socle.services import money

from ..models import (
    Account,
    Department,
    Entry,
    EntryFile,
    EntryLine,
    EntryTax,
    Journal,
    Ledger,
    Period,
    ThirdParty,
)
from . import accounts, chain, common, documents, ledgers, periods

Status, Origin = Entry.Status, Entry.Origin
ZERO = Decimal(0)
logger = logging.getLogger(__name__)
DAY = datetime.timedelta(days=1)
# Travail d'inventaire qui réévalue un compte tenu dans une autre devise : la valeur change, le
# montant d'origine non.
CONVERSION = "conversion"
MAX_LINES, MAX_FILES, MAX_BATCH = 500, 5, 200
VALIDATE = "journal_entry.validate"
# Saisies par une personne : seuil, justificatif et second regard s'appliquent.
TYPED = (Origin.MANUAL, Origin.EXACT)
# Avec la balance d'ouverture, importée : une autre personne la valide aussi.
CHECKED = (*TYPED, Origin.OPENING)


def _incomplete(rank, message, code="ECRITURE_INCOMPLETE") -> Refused:
    return Refused(f"Ligne {rank} : {message}", code=code)


# Contenu.


def _period(ledger, day, inventory=False) -> Period:
    """La période ouverte d'une date ; l'inventaire seulement sur demande, au dernier jour."""
    rows = Period.objects.select_related("year").filter(year__ledger=ledger)
    kind = Period.Kind.INVENTORY if inventory else Period.Kind.MONTH
    found = rows.filter(kind=kind, starts_on__lte=day, ends_on__gte=day).first()
    if found is None:
        raise Refused(
            "La période d'inventaire ne reçoit que des écritures au dernier jour de l'exercice."
            if inventory
            else f"Aucun exercice n'est ouvert au {day:%d/%m/%Y}.",
            code="PERIODE_ABSENTE",
        )
    if found.status == Period.Status.SEALED:
        raise Refused(f"{periods.name(found)} est clôturée.", code="PERIODE_SCELLEE")
    if found.status == Period.Status.CLOSED:
        raise Refused(
            f"{periods.name(found)} est fermée : choisissez une autre date.", code="PERIODE_FERMEE"
        )
    if found.status == Period.Status.COMING:
        raise Refused(f"{periods.name(found)} n'est pas encore ouverte.", code="PERIODE_A_VENIR")
    return found


def _journal(ledger, journal_id) -> Journal:
    row = Journal.objects.get(pk=journal_id, ledger=ledger)
    if row.status != Journal.Status.ACTIVE:
        raise Refused(f"Le journal {row.code} est archivé.", code="JOURNAL_ARCHIVE")
    if row.type == Journal.Type.OPENING:
        raise Refused(
            "Le journal des à-nouveaux est tenu par la clôture annuelle.", code="JOURNAL_RESERVE"
        )
    return row


def _money(ledger, account, row, rank, automatic=False, revalued=False) -> dict:
    """Montants d'une ligne, et leur origine dans une autre devise (RG-ACC-05)."""
    debit, credit = row.get("debit") or ZERO, row.get("credit") or ZERO
    if (debit == 0) == (credit == 0):  # RG-ECR-02
        raise _incomplete(rank, "indiquez un débit ou un crédit, pas les deux.")
    if not automatic and (debit < 0 or credit < 0):  # RG-ECR-03
        raise _incomplete(
            rank, "un montant négatif est réservé aux corrections.", "MONTANT_NEGATIF"
        )
    amount = debit or credit
    if money.quantize(amount, ledger.currency) != amount:
        raise _incomplete(rank, f"trop de décimales pour {ledger.currency}.")
    code = (row.get("currency") or "").upper()
    if code == ledger.currency:
        code = ""
    if account.currency and account.currency != (code or ledger.currency):
        raise _incomplete(rank, f"le compte {account.number} est tenu en {account.currency}.")
    if not code:
        return {"debit": debit, "credit": credit}
    original, rate = row.get("original_amount"), row.get("rate")
    if revalued and original == 0 and rate and row.get("rate_date"):
        return {
            "debit": debit,
            "credit": credit,
            "currency": code,
            "original_amount": original,
            "rate": rate,
            "rate_date": row["rate_date"],
        }
    negative = not automatic and original is not None and original < 0
    if not original or not rate or not row.get("rate_date") or negative or rate < 0:
        raise _incomplete(rank, "indiquez le montant d'origine, le taux et sa date.")
    if not Currency.objects.filter(code=code).exists():
        raise _incomplete(rank, f"devise inconnue : {code}.", "DEVISE_INCONNUE")
    if money.quantize(original, code) != original:
        raise _incomplete(rank, f"trop de décimales pour {code}.")
    # Une affectation suit le taux de l'encaissement : celui de la ligne en découle.
    if not automatic and money.quantize(original * rate, ledger.currency) != amount:
        raise _incomplete(
            rank, "le montant ne correspond pas au montant d'origine et au taux.", "CONVERSION"
        )
    return {
        "debit": debit,
        "credit": credit,
        "currency": code,
        "original_amount": original,
        "rate": rate,
        "rate_date": row["rate_date"],
    }


def _lines(
    ledger, rows, *, reserved, automatic=False, revalued=False, maximum=MAX_LINES
) -> list[EntryLine]:
    """Lignes contrôlées, prêtes à écrire. `reserved` : peut toucher un compte réservé.
    `automatic` : née d'une pièce, un avoir garde ses montants négatifs."""
    if len(rows) < 2:
        raise Refused("Une écriture a au moins deux lignes.", code="ECRITURE_INCOMPLETE")
    if len(rows) > maximum:
        raise Refused(f"{maximum} lignes au plus par écriture.", code="ECRITURE_INCOMPLETE")

    def known(queryset, field):
        return {row.pk: row for row in queryset.filter(pk__in={r.get(field) for r in rows})}

    chart = known(accounts.with_children(Account.objects.filter(ledger=ledger)), "account_id")
    parties = known(ThirdParty.objects.filter(ledger=ledger), "third_party_id")
    services = known(Department.objects.filter(ledger=ledger), "department_id")
    sites = {row.pk for row in ledgers.places(ledger.legal_entity_id)}
    found = []
    for rank, row in enumerate(rows, start=1):
        account = chart.get(row.get("account_id"))
        if account is None:
            raise _incomplete(rank, "choisissez un compte.")
        if account.status != Account.Status.ACTIVE:
            raise _incomplete(rank, f"le compte {account.number} n'est pas actif.", "COMPTE_FERME")
        if account.subdivided:  # RG-PLC-03
            raise _incomplete(
                rank,
                f"le compte {account.number} est subdivisé : choisissez un sous-compte.",
                "COMPTE_SUBDIVISE",
            )
        if account.is_reserved and not reserved:  # RG-ECR-06
            raise _incomplete(
                rank,
                f"le compte {account.number} est réservé aux écritures automatiques.",
                "COMPTE_RESERVE",
            )
        party = parties.get(row.get("third_party_id"))
        if account.is_control and (party is None or party.account_id != account.pk):
            raise _incomplete(
                rank, f"choisissez un tiers du compte {account.number}.", "AUXILIAIRE_OBLIGATOIRE"
            )
        if party and not account.is_control:
            raise _incomplete(rank, f"le compte {account.number} ne se détaille pas par tiers.")
        # Une fiche fusionnée depuis garde ses brouillards (RG-TIE-06).
        if party and party.status != ThirdParty.Status.ACTIVE and not party.merged_into_id:
            raise _incomplete(rank, f"{party.name} est archivé.")
        service = services.get(row.get("department_id"))
        if service is None and account.number[0] in "67":  # C11
            raise _incomplete(rank, "choisissez un service.", "AXE_OBLIGATOIRE")
        if service and service.status != Department.Status.ACTIVE:
            raise _incomplete(rank, f"le service {service.label} est archivé.")
        if row.get("establishment_id") not in sites:
            raise _incomplete(rank, "choisissez un établissement.", "AXE_OBLIGATOIRE")
        line = EntryLine(
            position=rank,
            account=account,
            third_party=party,
            department=service,
            establishment_id=row["establishment_id"],
            label=(row.get("label") or "").strip(),
            due_on=row.get("due_on") if party else None,
            piece_id=row.get("piece_id"),
            **_money(ledger, account, row, rank, automatic, revalued),
        )
        line.tax_parts = row.get("taxes") or []
        found.append(line)
    _check_balance(ledger, found)
    return found


def _check_balance(ledger, lines) -> None:
    gap = sum((line.debit - line.credit for line in lines), ZERO)
    if gap:  # RG-ECR-01
        side = "crédit" if gap > 0 else "débit"
        raise Refused(
            f"Il manque {money.quantize(abs(gap), ledger.currency)} {ledger.currency} au {side}.",
            code="ECRITURE_DESEQUILIBREE",
        )
    sites = {}
    for line in lines:
        site = line.establishment_id
        sites[site] = sites.get(site, ZERO) + line.debit - line.credit
    if any(sites.values()):  # RG-ECR-05
        raise Refused(
            "L'écriture est équilibrée au total, mais pas pour chaque établissement : ajoutez les "
            "lignes de liaison (comptes 18).",
            code="ETABLISSEMENTS_DESEQUILIBRES",
        )


def _write(entry, lines) -> None:
    """Enregistre l'en-tête puis ses lignes ; l'équilibre est revérifié par la base."""
    entry.total = sum((line.debit for line in lines), ZERO)
    entry.save()
    user_id = current().user_id
    for line in lines:
        line.entry = entry
        line.organisation_id = entry.organisation_id
        line.created_by_id = line.updated_by_id = user_id
    EntryLine.objects.bulk_create(lines, batch_size=500)
    EntryTax.objects.bulk_create(
        EntryTax(
            organisation_id=entry.organisation_id,
            created_by_id=user_id,
            updated_by_id=user_id,
            line=line,
            **part,
        )
        for line in lines
        for part in line.tax_parts
    )


def _new(ledger, *, journal, period, origin, source=None, **fields) -> Entry:
    # Relu : le dossier est verrouillé, mais l'objet reçu a pu être chargé avant.
    ledger.refresh_from_db(fields=["last_draft"])
    ledger.last_draft += 1
    ledger.save(update_fields=["last_draft"])
    return Entry(
        ledger=ledger,
        journal=journal,
        year=period.year,
        period=period,
        provisional_number=ledger.last_draft,
        origin=origin,
        source=source,
        **fields,
    )


def _header(ledger, data) -> dict:
    period = _period(ledger, data["entry_date"], data.get("inventory", False))
    label = data["label"].strip()
    if not label:
        raise Refused("Donnez un libellé à l'écriture.", code="ECRITURE_INCOMPLETE")
    return {
        "journal": _journal(ledger, data["journal_id"]),
        "period": period,
        "entry_date": data["entry_date"],
        "document_date": data["document_date"],
        "document_number": (data.get("document_number") or "").strip(),
        "label": label,
        "reverses_on": period.ends_on + DAY if data.get("reverses") else None,
        "edited_by_id": current().user_id,
    }


def _locked(ledger, entry_id, expected_version) -> Entry:
    row = (
        Entry.objects.select_for_update(of=("self",))
        .select_related("journal", "period", "year")
        .get(pk=entry_id, ledger=ledger)
    )
    common.check_version(row, expected_version)
    return row


def _draft(entry) -> None:
    if entry.status not in Entry.DRAFTS:
        raise Refused(
            "Cette écriture est validée : elle se corrige, elle ne se modifie pas.",
            code="ECRITURE_IMMUABLE",
        )


def _typed(entry, origins=TYPED) -> None:
    _draft(entry)
    if entry.origin not in origins:
        raise Refused(
            "Cette écriture suit une autre écriture ou une pièce reçue : validez-la, puis "
            "corrigez-la au besoin.",
            code="ECRITURE_IMMUABLE",
        )


# Brouillard.


def create(ledger_id, data, *, reserved=False, work="") -> Entry:
    """`work` : travail d'inventaire, ou affectation du résultat, qui propose l'écriture."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        entry = _new(ledger, origin=Origin.MANUAL, work=work, **_header(ledger, data))
        revalued = work == CONVERSION
        _write(entry, _lines(ledger, data["lines"], reserved=reserved, revalued=revalued))
        common.changed()
    return entry


def update(ledger_id, entry_id, data, *, expected_version, reserved=False) -> Entry:
    """Remplace le contenu ; une écriture soumise revient en brouillard."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        entry = _locked(ledger, entry_id, expected_version)
        _typed(entry)
        for field, value in _header(ledger, data).items():
            setattr(entry, field, value)
        entry.year = entry.period.year
        entry.status = Status.DRAFT
        entry.version += 1
        revalued = entry.work == CONVERSION
        lines = _lines(ledger, data["lines"], reserved=reserved, revalued=revalued)
        entry.lines.all().delete()
        _write(entry, lines)
        common.changed()
    return entry


def remove(ledger_id, entry_id, *, expected_version) -> None:
    """Seul un brouillard saisi à la main ou importé se supprime (6.2)."""
    with transaction.atomic():
        entry = _locked(common.lock(ledger_id), entry_id, expected_version)
        _typed(entry, CHECKED)
        for row in entry.files.select_related("file"):
            _forget(row)
        audit.record(
            "journal_entry.delete",
            entry,
            before={
                "reference": chain.name(entry),
                "label": entry.label,
                "total": str(entry.total),
            },
        )
        entry.lines.all().delete()
        entry.delete()
        common.changed()


# Écritures des pièces reçues.


def placement(ledger, day) -> tuple[Period, datetime.date, bool]:
    """Période et date d'une pièce ; d'un mois fermé, elle passe au premier jour ouvert (5.4)."""
    months = Period.objects.filter(year__ledger=ledger, kind=Period.Kind.MONTH)
    coming = months.filter(starts_on__lte=day, ends_on__gte=day, status=Period.Status.COMING)
    if coming.filter(starts_on__lte=periods.today()).exists():
        periods.open_due(ledger)  # Premières minutes du mois : la tâche n'est pas encore passée.
    try:
        return _period(ledger, day), day, False
    except Refused as error:
        if error.detail.code not in ("PERIODE_FERMEE", "PERIODE_SCELLEE"):
            raise
    found = (
        months.filter(starts_on__gt=day, status=Period.Status.OPEN)
        .select_related("year")
        .order_by("starts_on")
        .first()
    )
    if found is None:
        raise Refused(
            "Le mois de cette pièce est fermé et aucun mois suivant n'est ouvert.",
            code="PERIODE_FERMEE",
        )
    return found, found.starts_on, True


def post(ledger, *, journal, day, label, number, rows, book=False) -> Entry:
    """Écriture d'une pièce reçue : en brouillard, ou validée si le journal le veut (7.6), ou avec
    `book` : un écart se valide avec son lettrage. Le dossier est déjà verrouillé."""
    period, date, late = placement(ledger, day)
    lines = _lines(ledger, rows, reserved=True, automatic=True)
    entry = _new(
        ledger,
        journal=journal,
        period=period,
        origin=Origin.AUTOMATIC,
        entry_date=date,
        document_date=day,
        document_number=number,
        label=label,
        is_late=late,
    )
    _write(entry, lines)
    if book or journal.auto_validate:
        _book(ledger, entry)
        _watch(ledger, [entry.pk])
    return entry


def discard(entry) -> None:
    """Retire un brouillard né d'un geste que l'on défait ; rien n'en a été compté."""
    _draft(entry)
    entry.lines.all().delete()
    entry.delete()


def _watch(ledger, entry_ids) -> None:
    """RG-TRE-04 : une caisse passée sous zéro se signale aussitôt."""
    from . import treasury

    treasury.watch(ledger, entry_ids)


def _parts(line, *, negative) -> list[dict]:
    sign = -1 if negative else 1
    return [
        {
            "code": part.code,
            "rate": part.rate,
            "base": part.base and sign * part.base,
            "amount": sign * part.amount,
        }
        for part in line.taxes.all()
    ]


def negate(ledger, entry, *, day, label) -> Entry:
    """La même écriture en négatif : la pièce qu'elle comptait est annulée. Ses lignes suivent les
    mêmes pièces, et se lettrent avec elles."""
    rows = [
        {
            "account_id": line.account_id,
            "third_party_id": line.third_party_id,
            "department_id": line.department_id,
            "establishment_id": line.establishment_id,
            "piece_id": line.piece_id,
            "debit": -line.debit,
            "credit": -line.credit,
            "currency": line.currency,
            "original_amount": line.original_amount and -line.original_amount,
            "rate": line.rate,
            "rate_date": line.rate_date,
            "taxes": _parts(line, negative=True),
        }
        for line in entry.lines.prefetch_related("taxes")
    ]
    return post(
        ledger,
        journal=entry.journal,
        day=day,
        label=label,
        number=entry.document_number,
        rows=rows,
    )


def open_balance(ledger, *, day, label, rows, maximum) -> Entry:
    """Balance d'ouverture, en brouillard dans le journal des à-nouveaux (4.1)."""
    period = _period(ledger, day)
    entry = _new(
        ledger,
        journal=Journal.objects.get(ledger=ledger, type=Journal.Type.OPENING),
        period=period,
        origin=Origin.OPENING,
        entry_date=day,
        document_date=day,
        label=label,
        edited_by_id=current().user_id,
    )
    _write(entry, _lines(ledger, rows, reserved=True, automatic=True, maximum=maximum))
    return entry


def settle_year(ledger, year, account) -> Entry | None:
    """Solde les comptes de charges et de produits vers le résultat (12.3), par établissement et
    par service. Aucune ligne n'est relue : un compte fermé depuis se solde aussi."""
    period = _period(ledger, year.ends_on, inventory=True)
    rows = (
        EntryLine.objects.filter(
            account__nature__in=(Account.Nature.EXPENSE, Account.Nature.INCOME),
            entry__year=year,
            entry__status__in=Entry.BOOKED,
        )
        .order_by("account__number", "establishment_id", "department_id")
        .values("account_id", "establishment_id", "department_id")
        .annotate(amount=Sum(F("debit") - F("credit")))
    )
    lines, net = [], {}

    def add(amount, **fields):
        side = "credit" if amount > 0 else "debit"
        lines.append(EntryLine(position=len(lines) + 1, **{side: abs(amount)}, **fields))
        lines[-1].tax_parts = []

    for row in rows:
        amount = row.pop("amount")
        if amount:
            net[row["establishment_id"]] = net.get(row["establishment_id"], ZERO) + amount
            add(amount, **row)
    for place, amount in net.items():
        if amount:
            add(-amount, account=account, establishment_id=place)
    if not lines:
        return None
    entry = _new(
        ledger,
        journal=documents.journal_for(ledger, Journal.Type.GENERAL),
        period=period,
        origin=Origin.CLOSING,
        entry_date=year.ends_on,
        document_date=year.ends_on,
        label=f"Résultat de l'exercice {year.ends_on.year}",
    )
    _write(entry, lines)
    _book(ledger, entry)
    return entry


# Justificatifs.


def attach(ledger_id, entry_id, *, name, content) -> Entry:
    body, content_type, extension = uploads.checked(content)
    name = name.strip()
    if not name:
        raise Refused("Donnez un nom au justificatif.", code="NOM_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        entry = Entry.objects.get(pk=entry_id, ledger=ledger)
        _draft(entry)
        if entry.files.count() >= MAX_FILES:
            raise Refused(
                f"Une écriture porte au plus {MAX_FILES} justificatifs.", code="TROP_DE_DOCUMENTS"
            )
        stored = files.store(body, name=f"{name}.{extension}", content_type=content_type)
        EntryFile(entry=entry, name=name, file=stored).save()
        common.changed()
    return entry


def _forget(row) -> None:
    stored = row.file
    row.delete()
    files.remove(stored)


def detach(ledger_id, file_id) -> Entry:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        row = EntryFile.objects.select_related("file", "entry").get(
            pk=file_id, entry__ledger=ledger
        )
        _draft(row.entry)
        _forget(row)
        common.changed()
    return row.entry


# Validation.


def _units(key) -> Decimal:
    return Decimal(parameters.get(key, None))


def needs_other(entry) -> bool:
    """Au-dessus du seuil, qui a saisi ou modifié ne valide pas (RG-ECR-07)."""
    return (
        entry.origin in CHECKED
        and entry.total > _units("accounting.self_validation_limit")
        and current().user_id in (entry.created_by_id, entry.edited_by_id)
    )


def proof_missing(entry) -> bool:
    if entry.origin not in TYPED or entry.total <= _units("accounting.attachment_threshold"):
        return False
    owners = [entry.pk] + ([entry.source_id] if entry.source_id else [])
    return not EntryFile.objects.filter(entry_id__in=owners).exists()


def _recheck(ledger, entry) -> None:
    """Un compte, un tiers ou un service a pu se fermer depuis la saisie."""
    rows = [
        {
            field: getattr(line, field)
            for field in (
                "account_id",
                "third_party_id",
                "department_id",
                "establishment_id",
                "debit",
                "credit",
                "currency",
                "original_amount",
                "rate",
                "rate_date",
            )
        }
        for line in entry.lines.all()
    ]
    # Compte réservé : accepté à la saisie par quelqu'un qui en avait le droit. La longueur a
    # été contrôlée à l'écriture.
    _lines(
        ledger,
        rows,
        reserved=True,
        automatic=entry.origin not in TYPED,
        revalued=entry.work == CONVERSION,
        maximum=max(len(rows), MAX_LINES),
    )


def _book(ledger, entry) -> None:
    """Numéro définitif et empreinte. Le dossier est verrouillé : la série est continue."""
    number, previous = chain.last(entry.journal_id, entry.year_id)
    entry.number, entry.previous_hash = number + 1, previous
    entry.status = Status.VALIDATED
    entry.validated_at, entry.validated_by_id = timezone.now(), current().user_id
    entry.version += 1
    entry.hash = chain.digest(
        entry,
        list(entry.lines.prefetch_related("taxes")),
        list(entry.files.select_related("file")),
    )
    entry.save()
    audit.record(
        "journal_entry.validate",
        entry,
        after={"reference": chain.name(entry), "total": str(entry.total), "hash": entry.hash},
    )
    domain_events.publish(
        "accounting.entry_validated",
        {
            "ledger_id": str(ledger.pk),
            "entry_id": str(entry.pk),
            "reference": chain.name(entry),
            "entry_date": entry.entry_date.isoformat(),
            "origin": entry.origin,
        },
        producer="accounting",
    )
    if entry.reverses_on:
        _reverse(ledger, entry)
    from . import matchings

    matchings.after_booking(ledger, entry)


def _over(entry, limit) -> bool:
    """`limit(établissements)` donne le plafond du rôle, en monnaie légale ; vide, aucun."""
    if limit is None or entry.origin not in CHECKED:
        return False
    ceiling = limit(set(entry.lines.values_list("establishment_id", flat=True)))
    return ceiling is not None and entry.total > ceiling


def _check_validation(ledger, entry, limit) -> None:
    _draft(entry)
    if entry.period.status != Period.Status.OPEN:
        raise Refused(
            f"{periods.name(entry.period)} n'est pas ouverte.",
            code="PERIODE_FERMEE",
        )
    if needs_other(entry):
        raise Refused(
            "Vous avez saisi cette écriture : une autre personne la valide.",
            code="AUTO_APPROBATION",
        )
    if _over(entry, limit):
        raise Refused(
            "Le total de cette écriture dépasse votre plafond.",
            code="PLAFOND_DEPASSE",
        )
    if proof_missing(entry):
        raise Refused("Joignez le justificatif avant de valider.", code="JUSTIFICATIF_OBLIGATOIRE")
    _recheck(ledger, entry)


def validate(ledger_id, entry_id, *, expected_version, limit=None) -> Entry:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        entry = _locked(ledger, entry_id, expected_version)
        _check_validation(ledger, entry, limit)
        _book(ledger, entry)
        _watch(ledger, [entry.pk])
        common.changed()
    return entry


def validate_many(ledger_id, entries, *, limit=None) -> list[dict]:
    """Chaque écriture à part : un refus n'empêche pas les autres (6.4). `entries` : une
    sélection, un journal ou un mois."""
    report = []
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        rows = (
            Entry.objects.select_for_update(of=("self",))
            .select_related("journal", "period", "year")
            .filter(pk__in=entries.filter(status__in=Entry.DRAFTS).values("pk"), ledger=ledger)
            .order_by("entry_date", "provisional_number")
        )
        for entry in rows[:MAX_BATCH]:
            reference = chain.name(entry)
            try:
                with transaction.atomic():
                    _check_validation(ledger, entry, limit)
                    _book(ledger, entry)
                report.append({"id": entry.pk, "reference": chain.name(entry), "message": ""})
            except Refused as error:
                report.append(
                    {"id": entry.pk, "reference": reference, "message": str(error.detail)}
                )
        _watch(ledger, [row["id"] for row in report if not row["message"]])
        common.changed()
    return report


def _tell(ledger, entry) -> int:
    """Prévient ceux qui peuvent valider partout où l'écriture a une ligne."""
    sites = set(entry.lines.values_list("establishment_id", flat=True))
    held = [
        {member.pk: member for member in notifications.holders(VALIDATE, site)} for site in sites
    ]
    people = set.intersection(*(set(found) for found in held)) if held else set()
    authors = {entry.created_by_id, entry.edited_by_id}
    told = 0
    for pk in people:
        if held[0][pk].user_id not in authors:
            notifications.notify(
                pk,
                "journal_entry.to_validate",
                reference=chain.name(entry),
                label=entry.label,
                amount=f"{money.quantize(entry.total, ledger.currency)} {ledger.currency}",
            )
            told += 1
    return told


def _submit(ledger, entry) -> None:
    if not _tell(ledger, entry):
        raise Refused(
            "Personne d'autre ne peut valider cette écriture : donnez ce droit dans les rôles, ou "
            "relevez le seuil dans les paramètres.",
            code="AUCUN_VALIDEUR",
        )
    entry.status, entry.reason_back = Status.SUBMITTED, ""


def submit(ledger_id, entry_id, *, expected_version) -> Entry:
    """Demande la validation d'une autre personne."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        entry = _locked(ledger, entry_id, expected_version)
        _typed(entry, CHECKED)
        if entry.status == Status.SUBMITTED:
            raise Refused("Cette écriture est déjà soumise.", code="ECRITURE_SOUMISE")
        if proof_missing(entry):
            raise Refused(
                "Joignez le justificatif avant de soumettre.", code="JUSTIFICATIF_OBLIGATOIRE"
            )
        _submit(ledger, entry)
        entry.version += 1
        entry.save()
        common.changed()
    return entry


def send_back(ledger_id, entry_id, *, expected_version, reason) -> Entry:
    """Renvoie en brouillard, avec un motif pour l'auteur."""
    if not reason.strip():
        raise Refused("Indiquez ce qui est à revoir.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        entry = _locked(common.lock(ledger_id), entry_id, expected_version)
        if entry.status != Status.SUBMITTED:
            raise Refused("Cette écriture n'attend pas d'accord.", code="ECRITURE_NON_SOUMISE")
        entry.status, entry.reason_back = Status.DRAFT, reason.strip()
        entry.version += 1
        entry.save()
        audit.record(
            "journal_entry.send_back",
            entry,
            after={"reference": chain.name(entry), "reason": entry.reason_back},
        )
        common.notify_user(
            entry.created_by_id,
            "journal_entry.sent_back",
            reference=chain.name(entry),
            reason=entry.reason_back,
        )
        common.changed()
    return entry


# Correction (6.5) et extourne.


def _mirror(line, *, negative) -> EntryLine:
    """La même ligne en négatif, ou débit et crédit échangés."""
    debit, credit = (-line.debit, -line.credit) if negative else (line.credit, line.debit)
    original = line.original_amount
    mirrored = EntryLine(
        position=line.position,
        account_id=line.account_id,
        third_party_id=line.third_party_id,
        establishment_id=line.establishment_id,
        department_id=line.department_id,
        label=line.label,
        debit=debit,
        credit=credit,
        currency=line.currency,
        original_amount=-original if negative and original is not None else original,
        rate=line.rate,
        rate_date=line.rate_date,
        due_on=line.due_on,
    )
    mirrored.tax_parts = _parts(line, negative=negative)
    return mirrored


def correct(
    ledger_id,
    entry_id,
    *,
    expected_version,
    reason,
    exact=None,
    entry_date=None,
    limit=None,
    reserved=False,
) -> tuple[Entry, Entry | None]:
    """L'originale en négatif, validée aussitôt, puis l'exacte. Sans `exact` : annulation.

    L'exacte est une saisie comme une autre : validée tout de suite si son auteur en a le droit
    seul, sinon soumise à une autre personne.
    """
    if not reason.strip():
        raise Refused("Corriger une écriture exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        entry = _locked(ledger, entry_id, expected_version)
        if entry.status == Status.CORRECTED:  # RG-ECR-08
            raise Refused(
                "Cette écriture est déjà corrigée : reprenez l'écriture exacte.",
                code="ECRITURE_DEJA_CORRIGEE",
            )
        if entry.status != Status.VALIDATED:
            raise Refused("Un brouillard se modifie directement.", code="ECRITURE_NON_VALIDEE")
        if entry.origin == Origin.CLOSING:
            raise Refused(
                "L'exercice est clôturé : une erreur se corrige dans l'exercice en cours.",
                code="ECRITURE_IMMUABLE",
            )
        if entry.origin == Origin.NEGATIVE:
            raise Refused(
                "Une écriture en négatif ne se corrige pas : passez une nouvelle écriture.",
                code="ECRITURE_IMMUABLE",
            )
        if entry.linked.filter(origin=Origin.REVERSAL, status=Status.VALIDATED).exists():
            raise Refused(
                "L'extourne de cette écriture est validée : corrigez-la d'abord.",
                code="EXTOURNE_VALIDEE",
            )
        # Un travail d'inventaire se corrige à sa place, tant que l'exercice est ouvert.
        inventory = (
            entry.period.kind == Period.Kind.INVENTORY and entry.period.status == Period.Status.OPEN
        )
        day = entry.entry_date if inventory else entry_date or periods.today()
        if day < entry.entry_date:
            raise Refused(
                "Une correction ne se date pas avant l'écriture d'origine.", code="DATE_INVALIDE"
            )
        period = _period(ledger, day, inventory)
        reason = reason.strip()
        from . import analytics, assets, matchings, tax_returns, treasury

        analytics.before_correction(ledger, entry, period, day)
        treasury.before_correction(entry)
        tax_returns.before_correction(entry)
        assets.before_correction(entry, exact)
        matchings.before_correction(entry, reason, day)
        for pending in entry.linked.filter(origin=Origin.REVERSAL, status__in=Entry.DRAFTS):
            pending.lines.all().delete()
            pending.delete()
        negative = _new(
            ledger,
            journal=entry.journal,
            period=period,
            origin=Origin.NEGATIVE,
            source=entry,
            entry_date=day,
            document_date=entry.document_date,
            document_number=entry.document_number,
            label=entry.label,
            reason=reason,
            edited_by_id=current().user_id,
        )
        _write(
            negative,
            [_mirror(line, negative=True) for line in entry.lines.prefetch_related("taxes")],
        )
        _book(ledger, negative)
        entry.status = Status.CORRECTED
        entry.version += 1
        entry.save()
        audit.record(
            "journal_entry.correct",
            entry,
            after={"reference": chain.name(entry), "reason": reason, "by": chain.name(negative)},
        )
        replacement = None
        if exact:
            exact = {**exact, "entry_date": day, "inventory": inventory}
            replacement = _exact(ledger, entry, exact, reason, reserved)
            if needs_other(replacement) or _over(replacement, limit):
                _submit(ledger, replacement)
                replacement.version += 1
                replacement.save()
            else:
                _check_validation(ledger, replacement, limit)
                _book(ledger, replacement)
        _watch(ledger, [negative.pk, *([replacement.pk] if replacement else [])])
        common.changed()
    return negative, replacement


def _exact(ledger, entry, data, reason, reserved) -> Entry:
    row = _new(
        ledger,
        origin=Origin.EXACT,
        source=entry,
        work=entry.work,
        reason=reason,
        **_header(ledger, data),
    )
    revalued = entry.work == CONVERSION
    _write(row, _lines(ledger, data["lines"], reserved=reserved, revalued=revalued))
    return row


def _reverse(ledger, entry) -> Entry | None:
    """Propose le renversement dès que la période suivante est ouverte ; une seule fois. Un travail
    d'inventaire arrive souvent quand janvier est déjà fermé : il passe au premier mois ouvert."""
    months = Period.objects.select_related("year").filter(
        year__ledger=ledger, kind=Period.Kind.MONTH, ends_on__gte=entry.reverses_on
    )
    period = months.exclude(status__in=Period.DONE).order_by("starts_on").first()
    if (
        period is None
        or period.status != Period.Status.OPEN
        or entry.linked.filter(origin=Origin.REVERSAL).exists()
    ):
        return None
    row = _new(
        ledger,
        journal=entry.journal,
        period=period,
        origin=Origin.REVERSAL,
        source=entry,
        work=entry.work,
        entry_date=max(entry.reverses_on, period.starts_on),
        document_date=entry.document_date,
        document_number=entry.document_number,
        label=entry.label,
    )
    _write(row, [_mirror(line, negative=False) for line in entry.lines.prefetch_related("taxes")])
    return row


def reverse_due(ledger, period) -> int:
    """À l'ouverture d'un mois : les extournes qui l'attendaient."""
    due = Entry.objects.filter(
        ledger=ledger, status=Status.VALIDATED, reverses_on__lte=period.starts_on
    ).select_related("journal")
    due = due.exclude(linked__origin=Origin.REVERSAL)
    return sum(_reverse(ledger, entry) is not None for entry in due)


# Contrôle des empreintes.


def verify_chains() -> int:
    """Chaque nuit : une chaîne rompue prévient les responsables du dossier."""
    from . import seals

    count = 0
    for ledger in Ledger.objects.filter(status=Ledger.Status.ACTIVE):
        broken = [chain.name(entry) for entry in chain.broken(Entry.objects.filter(ledger=ledger))]
        broken += seals.broken(ledger)
        if not broken:
            continue
        count += len(broken)
        logger.error("Chaîne comptable rompue : dossier %s, %s anomalies", ledger.pk, len(broken))
        people = {
            member.pk
            for place in ledgers.places(ledger.legal_entity_id)
            for member in notifications.holders("ledger.manage", place.pk)
        }
        for pk in people:
            notifications.notify(
                pk,
                "accounting.chain_broken",
                references=", ".join(broken[:5]),
                count=len(broken),
            )
    return count

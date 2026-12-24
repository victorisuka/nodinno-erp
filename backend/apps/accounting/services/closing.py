"""Clôture annuelle : étapes, demande et accord de deux personnes, affectation (section 12.3).

L'accord d'une seconde personne fait tout dans une transaction : solder charges et produits,
conserver les livres, figer la balance et les à-nouveaux, fermer l'exercice. Rien ne se rouvre.
"""

import datetime
from decimal import Decimal
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, files, notifications
from apps.socle.services import money

from .. import pdf
from ..models import (
    Account,
    BookSeal,
    Entry,
    EntryLine,
    FiscalYear,
    Journal,
    Period,
    SealedBook,
)
from . import (
    accounts,
    asset_register,
    cash_flows,
    chain,
    closing_checks,
    common,
    documents,
    editions,
    entries,
    inventory,
    ledgers,
    openings,
    periods,
    seals,
    statement_tables,
    statements,
    year_notes,
)

Status, Kind = BookSeal.Status, SealedBook.Kind
YEAR = FiscalYear.Status
ZERO = Decimal(0)
APPROPRIATION = "affectation"
MONTHS, WORKS, CONTROLS, REVIEW, CLOSE = STEPS = (
    "mois",
    "travaux",
    "controles",
    "revision",
    "cloture",
)
# Comptes de liaison entre établissements : soldés entre eux (RG-ANA-04).
LINKING = ("185", "186", "187", "188")
WAITING = ("471",)


def deadline(year) -> datetime.date:
    """Quatre mois pour arrêter les comptes (RG-CLA-04)."""
    return datetime.date(year.ends_on.year + 1, 4, 30)


def sites_of(ledger) -> set:
    return seals.everywhere(ledger) | {p.pk for p in ledgers.places(ledger.legal_entity_id)}


def _digits(ledger) -> Decimal:
    return Decimal(1).scaleb(-money.currency(ledger.currency).decimals)


# Contrôles, étape par étape.


def _months(year) -> list[Period]:
    return list(year.periods.filter(kind=Period.Kind.MONTH).order_by("starts_on"))


def _balances(ledger, year, prefixes) -> list[str]:
    """Comptes qui commencent ainsi et ne sont pas soldés : « 4711 : 25,00 »."""
    rows = EntryLine.objects.filter(
        entry__ledger=ledger, entry__status__in=Entry.BOOKED, entry__entry_date__lte=year.ends_on
    )
    found = []
    for account in Account.objects.filter(ledger=ledger, lines__isnull=False).distinct():
        if account.number.startswith(prefixes):
            if gap := common.balance(rows.filter(account=account)):
                found.append(f"{account.number} : {money.quantize(gap, ledger.currency)}")
    return sorted(found)


def mark_of(year) -> str:
    """Empreinte des écritures de l'exercice : la révision vaut pour elles seules."""
    return seals.entries_of(year.periods.all())["sha256"]


def checks(ledger, year, *, chained=False) -> list[dict]:
    """Points relevés : [{step, code, blocking, detail}]. Un point non bloquant se justifie.

    `chained` recalcule l'empreinte de chaque écriture : long, donc à la demande et à l'accord
    seulement ; la vérification de nuit l'a déjà fait."""
    found = []

    def add(step, code, detail="", blocking=True):
        found.append({"step": step, "code": code, "blocking": blocking, "detail": str(detail)})

    if year.ends_on >= periods.today():
        add(MONTHS, "EXERCICE_EN_COURS")
    others = FiscalYear.objects.filter(ledger=ledger)
    before = others.filter(ends_on__lt=year.starts_on, status=YEAR.OPEN).first()
    if before:
        add(MONTHS, "EXERCICE_PRECEDENT", before.ends_on.year)
    if not others.filter(starts_on__gt=year.ends_on).exists():
        add(MONTHS, "EXERCICE_SUIVANT_ABSENT", year.ends_on.year + 1)
    months = _months(year)
    if left := [m for m in months if m.status not in Period.DONE or m.needs_review]:
        add(MONTHS, "PERIODE_NON_FERMEE", ", ".join(periods.name(m) for m in left[:3]))
    if asked := [m for m in months if m.reopen_requested_at]:
        add(MONTHS, "REOUVERTURE_DEMANDEE", ", ".join(periods.name(m) for m in asked[:3]))
    if works := inventory.remaining(year):
        add(WORKS, "TRAVAUX_RESTANTS", ", ".join(works))
    if drafts := year.entries.filter(status__in=Entry.DRAFTS).count():
        add(WORKS, "BROUILLARD_RESTANT", drafts)
    if chained and (broken := chain.broken(year.entries.all())):
        add(CONTROLS, "CHAINE_ROMPUE", ", ".join(chain.name(entry) for entry in broken[:5]))
    if late := asset_register.undepreciated(ledger, year.ends_on):
        add(WORKS, "DOTATIONS_ABSENTES", ", ".join(late[:5]))
    if gaps := asset_register.gaps(ledger, year.ends_on):
        add(CONTROLS, "IMMOBILISATIONS_ECART", ", ".join(row["number"] for row in gaps[:5]))
    if apart := _balances(ledger, year, LINKING):
        add(CONTROLS, "LIAISON_NON_SOLDEE", ", ".join(apart))
    if apart := _balances(ledger, year, WAITING):
        add(CONTROLS, "ATTENTE_NON_SOLDEE", ", ".join(apart), blocking=False)
    for row in closing_checks.found(ledger, year.ends_on):
        add(CONTROLS, row["code"], row["detail"], blocking=row["blocking"])
    table = statement_tables.published(ledger)
    if table is None:
        add(CONTROLS, "TABLE_ABSENTE")
    else:
        found_problems = statements.compute(
            ledger,
            table.items,
            start=year.starts_on,
            end=year.ends_on,
            sites=sites_of(ledger),
            whole=True,
        )["problems"]
        for problem in found_problems:
            add(CONTROLS, problem["code"], problem["detail"])
    if year.reviewed_at is None:
        add(REVIEW, "REVISION_ABSENTE")
    elif year.review_mark != mark_of(year):
        add(REVIEW, "REVISION_PERIMEE")
    return found


def steps(found, year) -> list[dict]:
    """Une étape n'est accessible que si les précédentes sont levées ou justifiables (RG-CLA-03)."""
    rows, reached = [], True
    closed = year.status == YEAR.CLOSED
    for step in STEPS:
        blocking = any(row["blocking"] for row in found if row["step"] == step)
        done = closed or (reached and not blocking and step != CLOSE)
        rows.append({"code": step, "done": done, "open": reached and not closed})
        reached = reached and not blocking
    return rows


# Révision.


def _year(ledger, year_id) -> FiscalYear:
    year = FiscalYear.objects.select_for_update(of=("self",)).get(pk=year_id, ledger=ledger)
    if year.status == YEAR.CLOSED:
        raise Refused("Cet exercice est déjà clôturé.", code="EXERCICE_CLOTURE")
    return year


def review(ledger_id, year_id, *, note="") -> None:
    """Les états provisoires sont relus et acceptés. Une écriture de plus, et c'est à refaire."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = _year(ledger, year_id)
        left = [row for row in checks(ledger, year) if row["step"] != REVIEW and row["blocking"]]
        if left:
            raise Refused(
                "Levez d'abord les points bloquants : la révision porte sur des états complets.",
                code="CONTROLES_NON_LEVES",
            )
        year.reviewed_at, year.reviewed_by_id = timezone.now(), current().user_id
        year.review_note, year.review_mark = note.strip(), mark_of(year)
        year.save()
        audit.record("fiscal_year.review", year, after={"note": year.review_note})
        common.changed()


# Demande, puis accord d'une autre personne.


def result_accounts(ledger, net) -> list[Account]:
    """Comptes possibles du résultat ; le plus probable d'abord : bénéfice 131, perte 139."""
    rows = accounts.with_children(Account.objects.filter(ledger=ledger, status="actif"))
    rows = list(rows.filter(number__startswith="13", subdivided=False).order_by("number"))
    likely = "131" if net >= 0 else "139"
    return sorted(rows, key=lambda row: (not row.number.startswith(likely), row.number))


def pending(year) -> BookSeal | None:
    return BookSeal.objects.filter(
        through__year=year, through__kind=Period.Kind.INVENTORY, status=Status.REQUESTED
    ).first()


def _refuse(found, reasons) -> dict:
    """Les justifications gardées ; un refus s'il reste un point bloquant ou sans motif."""
    if any(row["code"] == "CHAINE_ROMPUE" for row in found):
        raise Refused(
            "Des écritures ne correspondent plus à leur empreinte : la clôture est impossible.",
            code="CHAINE_ROMPUE",
        )
    if any(row["blocking"] for row in found):
        raise Refused(
            "Des contrôles empêchent la clôture : levez chaque point.", code="CONTROLES_NON_LEVES"
        )
    kept = {row["code"]: (reasons.get(row["code"]) or "").strip() for row in found}
    if not all(kept.values()):
        raise Refused("Justifiez chaque avertissement avant de clôturer.", code="MOTIF_OBLIGATOIRE")
    return kept


def _holders(ledger) -> dict:
    return {
        member.pk: member.user_id
        for place in ledgers.places(ledger.legal_entity_id)
        for member in notifications.holders("fiscal_year.close", place.pk)
    }


def _result_account(ledger, account_id) -> Account:
    account = Account.objects.get(pk=account_id, ledger=ledger)
    if not account.number.startswith("13") or account.is_control:
        raise Refused(
            "Le résultat se solde vers un compte 13, sans détail par tiers.", code="COMPTE_INVALIDE"
        )
    accounts.check_postable(account)
    return account


def request(ledger_id, year_id, *, result_account_id, justifications=None) -> BookSeal:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = _year(ledger, year_id)
        if BookSeal.objects.filter(ledger=ledger, status=Status.REQUESTED).exists():
            raise Refused("Une clôture est déjà demandée.", code="DEMANDE_EN_COURS")
        account = _result_account(ledger, result_account_id)
        kept = _refuse(checks(ledger, year, chained=True), justifications or {})
        seal = BookSeal(
            ledger=ledger,
            through=inventory.period_of(year),
            requested_at=timezone.now(),
            requested_by_id=current().user_id,
            content={"result_account": str(account.pk), "justifications": kept},
        )
        seal.save()
        audit.record(
            "fiscal_year.close_request",
            year,
            after={"result_account": account.number, "justifications": kept},
        )
        for pk, user_id in _holders(ledger).items():
            if user_id != current().user_id:
                notifications.notify(pk, "fiscal_year.closing", year=str(year.ends_on.year))
        common.changed()
    return seal


def _asked(ledger, year, expected_version) -> BookSeal:
    seal = pending(year)
    if seal is None:
        raise Refused("Aucune clôture n'est demandée.", code="DEMANDE_ABSENTE")
    common.check_version(seal, expected_version)
    return seal


def cancel(ledger_id, year_id, *, expected_version) -> None:
    """Refusée par un collègue, ou retirée par son auteur : l'exercice reste ouvert."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = _year(ledger, year_id)
        seal = _asked(ledger, year, expected_version)
        seal.status = Status.CANCELLED
        seal.version += 1
        seal.save()
        audit.record("fiscal_year.close_cancel", year, before={"seal": str(seal.pk)})
        common.changed()


def _opened(period) -> None:
    """Le temps de la transaction : l'écriture de clôture entre dans la période d'inventaire."""
    if period.status != Period.Status.OPEN:
        period.status, period.closed_at, period.closed_by = Period.Status.OPEN, None, None
        period.save()


def confirm(ledger_id, year_id, *, expected_version) -> FiscalYear:
    """Une seconde personne prononce la clôture. Rien ne permet de revenir en arrière."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = _year(ledger, year_id)
        seal = _asked(ledger, year, expected_version)
        if seal.requested_by_id == current().user_id:
            raise Refused(
                "Vous avez demandé cette clôture : une autre personne doit la prononcer.",
                code="AUTO_APPROBATION",
            )
        reasons = seal.content["justifications"]
        kept = _refuse(checks(ledger, year, chained=True), reasons)
        account = _result_account(ledger, seal.content["result_account"])
        moment, sites = timezone.now(), sites_of(ledger)
        period = inventory.period_of(year)
        _opened(period)
        entry = entries.settle_year(ledger, year, account)
        opening = openings.freeze(ledger, year, sites)
        months = [m for m in _months(year) if m.status == Period.Status.CLOSED]
        covered = [*months, period]
        table = statement_tables.published(ledger)
        _keep_statements(ledger, year, seal, table, sites)
        _check_result(year, seal)
        books = _books(ledger, year, seal, table, sites, moment)
        before = seals.last(ledger)
        seal.content = {
            "ledger": str(ledger.pk),
            "company": editions.company(ledger),
            "year": year.ends_on.year,
            "months": [month.starts_on.isoformat() for month in covered],
            "entries": seals.entries_of(covered),
            "books": books,
            "table": table.number,
            "result_entry": chain.name(entry) if entry else "",
            "result_account": account.number,
            "opening": opening,
            "justifications": kept,
            "previous": before.hash if before else "",
            "requested_by": str(seal.requested_by_id),
            "sealed_by": str(current().user_id),
            "sealed_at": moment.astimezone(datetime.UTC).isoformat(),
        }
        seal.hash = seals.digest_of(seal.content)
        seals.keep(seal, Kind.CERTIFICATE, seals.certificate(ledger, seal, covered, moment))
        seal.table, seal.status = table, Status.SEALED
        seal.sealed_at, seal.sealed_by_id = moment, current().user_id
        seal.version += 1
        seal.save()
        for month in covered:
            month.status, month.seal = Period.Status.SEALED, seal
            if month.closed_at is None:
                month.closed_at, month.closed_by_id = moment, current().user_id
            month.needs_review = False
            month.version += 1
            month.save()
            periods.publish("period_sealed", ledger, month)
        year.status, year.seal = YEAR.CLOSED, seal
        year.save()
        audit.record(
            "fiscal_year.close",
            year,
            after={
                "hash": seal.hash,
                "result": chain.name(entry) if entry else "",
                "requested_by": str(seal.requested_by_id),
                "justifications": kept,
            },
        )
        domain_events.publish(
            "accounting.fiscal_year_closed",
            {
                "ledger_id": str(ledger.pk),
                "legal_entity_id": str(ledger.legal_entity_id),
                "year_id": str(year.pk),
                "starts_on": year.starts_on.isoformat(),
                "ends_on": year.ends_on.isoformat(),
            },
            producer="accounting",
        )
        common.changed()
    return year


# États et livres conservés.


def as_text(value, unit):
    """Montants en texte, à la précision de la monnaie, pour rester relisibles à l'identique."""
    if isinstance(value, Decimal):
        return str(value.quantize(unit))
    if isinstance(value, dict):
        return {key: as_text(item, unit) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [as_text(item, unit) for item in value]
    return str(value) if isinstance(value, UUID) else value


def _keep_statements(ledger, year, seal, table, sites) -> None:
    unit = _digits(ledger)
    asked = {"start": year.starts_on, "end": year.ends_on, "sites": sites}
    seal.statements = {
        **statements.frozen(ledger, table.items, unit=unit, inventory=True, **asked),
        "flows": as_text(cash_flows.compute(ledger, **asked), unit),
        "notes": as_text(year_notes.compute(ledger, year, sites), unit),
    }


def _check_result(year, seal) -> None:
    """RG-CLA-02 : le résultat du compte de résultat est celui que le bilan reçoit."""
    income = seal.statements["income"]
    shown = next(Decimal(row["amount"]) for row in income if row["kind"] == statement_tables.GRAND)
    booked = sum((row["amount"] for row in openings.settled_result(year)), ZERO)
    if shown != booked:
        raise Refused(
            "Le résultat du bilan ne retrouve pas celui du compte de résultat.",
            code="BALANCE_INCOHERENTE",
        )


def _books(ledger, year, seal, table, sites, moment) -> dict:
    options = {
        "start": year.starts_on,
        "end": year.ends_on,
        "sites": sites,
        "unit": _digits(ledger),
        "moment": moment,
        "final": True,
        "inventory": True,
        "found": {**seal.statements, "table": table},
    }
    made = {
        kind.value: seals.keep(seal, kind, editions.render(ledger, kind, **options))
        for kind in editions.TITLES
    }
    for kind in editions.ANNUAL:
        made[kind.value] = seals.keep(
            seal, kind, annual_book(ledger, year, kind, moment=moment, seal=seal, table=table)
        )
    return made


def annual_book(ledger, year, kind, *, moment, seal=None, table=None) -> bytes:
    """Flux et notes, livre d'inventaire ou à-nouveaux ; provisoire sans `seal`."""
    sites, unit = sites_of(ledger), _digits(ledger)
    options = {"start": year.starts_on, "end": year.ends_on, "moment": moment}
    sheet = editions.book(ledger, editions.ANNUAL[kind], final=bool(seal), table=table, **options)
    if kind == Kind.OPENING:
        return pdf.openings(sheet, openings.detail(ledger, year, sites, unit))
    if kind == Kind.ANNEXES:
        flows, notes = shown_annexes(ledger, year, sites, seal)
        return pdf.annexes(sheet, flows, notes)
    asked = {"start": year.starts_on, "end": year.ends_on, "sites": sites}
    found = (
        seal.statements
        if seal
        else editions.rounded(statements.show(ledger, whole=True, **asked), unit)
    )
    pdf.inventory(sheet, _summary(year), unit)
    return pdf.statements(sheet, found)


STATES = {"fait": "Fait", "sans_objet": "Sans objet", "": "À faire"}


def _summary(year) -> list[dict]:
    """Résumé des travaux, pour le livre d'inventaire."""
    return [{**row, "state": STATES[row["state"]]} for row in inventory.situation(year)]


def shown_annexes(ledger, year, sites, seal=None) -> tuple[dict, list]:
    """Flux et notes : ceux qu'a gardés la clôture, sinon calculés."""
    seal = seal or (year.seal if year.status == YEAR.CLOSED else None)
    if seal:
        return seal.statements["flows"], seal.statements["notes"]
    flows = cash_flows.compute(ledger, start=year.starts_on, end=year.ends_on, sites=sites)
    return flows, year_notes.compute(ledger, year, sites)


def book(ledger, year, kind) -> tuple[bytes, bool]:
    """(contenu, conservé) d'un livre annuel : celui de la clôture, ou une édition provisoire."""
    if year.status == YEAR.CLOSED:
        kept = SealedBook.objects.select_related("file").get(seal=year.seal, kind=kind)
        return files.read(kept.file), True
    table = statement_tables.published(ledger)
    return annual_book(ledger, year, kind, moment=timezone.now(), table=table), False


# Affectation du résultat, après l'assemblée.


def appropriation(ledger, year) -> dict | None:
    """Ce qui reste à affecter d'un exercice clôturé, et l'écriture si elle existe."""
    if year.status != YEAR.CLOSED:
        return None
    parts = openings.settled_result(year)
    if not parts:
        return None
    entry = (
        Entry.objects.filter(ledger=ledger, work=APPROPRIATION, document_number=_reference(year))
        .exclude(origin=Entry.Origin.NEGATIVE)
        .exclude(status=Entry.Status.CORRECTED)
        .select_related("journal", "year")
        .first()
    )
    return {
        "amount": sum((row["amount"] for row in parts), ZERO),
        "entry_id": entry and entry.pk,
        "reference": chain.name(entry) if entry else "",
        "status": entry.status if entry else "",
    }


def _reference(year) -> str:
    return f"AFFECTATION-{year.ends_on.year}"


def _shared(ledger, amount, parts, total) -> list[tuple]:
    """Un montant selon le résultat de chaque établissement ; l'arrondi va au dernier."""
    found, left = [], amount
    for rank, row in enumerate(parts, start=1):
        share = left
        if rank < len(parts):
            share = money.quantize(amount * row["amount"] / total, ledger.currency)
        left -= share
        found.append((row["establishment_id"], share))
    return found


def appropriate(ledger_id, year_id, *, day, lines, label="", reserved=False) -> Entry:
    """L'affectation décidée par l'assemblée, en brouillard dans l'exercice suivant."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        year = FiscalYear.objects.get(pk=year_id, ledger=ledger)
        found = appropriation(ledger, year)
        if found is None:
            raise Refused(
                "Seul le résultat d'un exercice clôturé s'affecte.", code="EXERCICE_OUVERT"
            )
        if found["entry_id"]:
            raise Refused(
                f"Ce résultat est déjà affecté ({found['reference']}).", code="RESULTAT_AFFECTE"
            )
        total = found["amount"]
        if not total:
            raise Refused(
                "Le résultat de la société est nul : rien n'est à affecter.", code="RESULTAT_NUL"
            )
        if day <= year.ends_on:
            raise Refused(
                "L'affectation date d'après la clôture de l'exercice.", code="DATE_INVALIDE"
            )
        if any(line["amount"] <= 0 for line in lines):
            raise Refused("Chaque montant est positif.", code="MONTANT_INVALIDE")
        if (gap := abs(total) - sum(line["amount"] for line in lines)) != 0:
            raise Refused(
                f"Il reste {money.quantize(gap, ledger.currency)} {ledger.currency} à affecter.",
                code="AFFECTATION_INCOMPLETE",
            )
        parts = [row for row in openings.settled_result(year) if row["amount"]]
        sign, rows = (1 if total > 0 else -1), []

        def add(site, account_id, amount, **more):
            """Positif au crédit."""
            if amount:
                side = "credit" if amount > 0 else "debit"
                rows.append(
                    {
                        "establishment_id": site,
                        "account_id": account_id,
                        side: abs(amount),
                        **more,
                    }
                )

        for part in parts:
            add(part["establishment_id"], part["account_id"], -part["amount"])
        spent = dict.fromkeys((part["establishment_id"] for part in parts), ZERO)
        for rank, line in enumerate(lines, start=1):
            amount = sign * line["amount"]
            shares = _shared(ledger, amount, parts, total)
            if rank == len(lines):  # Chaque établissement s'équilibre : l'arrondi se règle ici.
                shares = [
                    (part["establishment_id"], part["amount"] - spent[part["establishment_id"]])
                    for part in parts
                ]
            for site, share in shares:
                spent[site] += share
                add(site, line["account_id"], share, third_party_id=line.get("third_party_id"))
        entry = entries.create(
            ledger.pk,
            {
                "journal_id": documents.journal_for(ledger, Journal.Type.GENERAL).pk,
                "entry_date": day,
                "document_date": day,
                "document_number": _reference(year),
                "label": label.strip() or f"Affectation du résultat {year.ends_on.year}",
                "lines": rows,
            },
            reserved=reserved,
            work=APPROPRIATION,
        )
    return entry

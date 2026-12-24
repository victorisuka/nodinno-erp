"""Clôture informatique : définitive, à deux, avec livres conservés (5.2 et 14.3).

Une personne la demande jusqu'à un mois fermé, une autre la prononce. Les livres sont gardés en
PDF et une empreinte couvre les écritures, les livres et la clôture d'avant. L'attestation la
porte dans le stockage des fichiers, hors de la base : recalculer toute la chaîne ne suffit pas à
effacer une altération.
"""

import calendar
import datetime
import hashlib
import json
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, notifications
from apps.socle.services import money

from .. import pdf
from ..models import BookSeal, Entry, EntryLine, FiscalYear, Ledger, Period, SealedBook
from . import chain, common, editions, ledgers, periods, statement_tables, statements

Status, Kind = BookSeal.Status, SealedBook.Kind
REMINDER = datetime.timedelta(days=30)


def _months(ledger):
    return Period.objects.filter(year__ledger=ledger, kind=Period.Kind.MONTH).order_by("starts_on")


def _open_ends(ledger):
    """Les mois que la prochaine clôture peut prendre."""
    return _months(ledger).exclude(status=Period.Status.SEALED)


def _covered(ledger, through) -> list[Period]:
    return list(_open_ends(ledger).filter(starts_on__lte=through.starts_on).select_related("year"))


def last(ledger) -> BookSeal | None:
    """La dernière prononcée : l'exercice se clôture parfois après janvier."""
    return (
        BookSeal.objects.filter(ledger=ledger, status=Status.SEALED).order_by("-sealed_at").first()
    )


# Échéance légale (article 22, RG-PRD-04).


def due_on(month) -> datetime.date:
    """Fin du trimestre qui suit celui de ce mois."""
    end = month.ends_on
    first = (end.month - 1) // 3 * 3 + 4  # Premier mois du trimestre suivant.
    year, last_month = (end.year, first + 2) if first < 12 else (end.year + 1, 3)
    return datetime.date(year, last_month, calendar.monthrange(year, last_month)[1])


def deadline(ledger) -> dict | None:
    """Le plus ancien mois terminé et pas encore clôturé, avec sa date limite."""
    today = periods.today()
    month = _open_ends(ledger).filter(ends_on__lt=today).first()
    if month is None:
        return None
    limit = due_on(month)
    return {
        "period": periods.name(month),
        "due_on": limit,
        "late": today > limit,
        "soon": today >= limit - REMINDER,
    }


def _people(ledger) -> dict:
    return {
        member.pk: member.user_id
        for place in ledgers.places(ledger.legal_entity_id)
        for member in notifications.holders("period.seal", place.pk)
    }


def remind() -> int:
    """Chaque jour : un seul rappel par échéance, trente jours avant."""
    count = 0
    for ledger in Ledger.objects.filter(status=Ledger.Status.ACTIVE):
        found = deadline(ledger)
        if not found or not found["soon"] or ledger.seal_reminded == found["due_on"]:
            continue
        Ledger.objects.filter(pk=ledger.pk).update(seal_reminded=found["due_on"])
        for pk in _people(ledger):
            notifications.notify(
                pk,
                "accounting_period.seal_due",
                period=found["period"],
                due_on=found["due_on"].isoformat(),
            )
        count += 1
    return count


# Contrôles.


def everywhere(ledger) -> set:
    """Tous les établissements qui ont des lignes, même fermés depuis."""
    rows = EntryLine.objects.filter(entry__ledger=ledger)
    return set(rows.order_by().values_list("establishment_id", flat=True).distinct())


def checks(ledger, through, *, chains=True) -> list[dict]:
    """Ce qui empêche la clôture : [{code, blocking, detail}]."""
    found = []

    def blocked(code, detail=""):
        found.append({"code": code, "blocking": True, "detail": detail})

    months = _covered(ledger, through)
    if months[0].year_id != through.year_id:  # Une clôture garde les livres d'un seul exercice.
        blocked("EXERCICE_PRECEDENT", f"{months[0].year.ends_on.year}")
    else:  # Tant que l'exercice d'avant peut bouger, l'ouverture de celui-ci bouge aussi.
        before = FiscalYear.objects.filter(
            ledger=ledger, ends_on__lt=through.year.starts_on, status=FiscalYear.Status.OPEN
        ).first()
        if before:
            blocked("EXERCICE_PRECEDENT", f"{before.ends_on.year}")
    unready = [m for m in months if m.status != Period.Status.CLOSED or m.needs_review]
    if unready:
        blocked("PERIODE_NON_FERMEE", ", ".join(periods.name(m) for m in unready[:3]))
    if asked := [m for m in months if m.reopen_requested_at]:
        blocked("REOUVERTURE_DEMANDEE", ", ".join(periods.name(m) for m in asked[:3]))
    if chains and (broken := chain.broken(Entry.objects.filter(period__in=months))):
        blocked("CHAINE_ROMPUE", ", ".join(chain.name(entry) for entry in broken[:5]))
    table = statement_tables.published(ledger)
    if table is None:
        blocked("TABLE_ABSENTE")
    elif not unready:
        states = statements.compute(
            ledger,
            table.items,
            start=through.year.starts_on,
            end=through.ends_on,
            sites=everywhere(ledger),
            whole=True,
            inventory=False,
        )
        for problem in states["problems"]:
            blocked(problem["code"], problem["detail"])
    return found


def _refuse(found) -> None:
    if any(check["code"] == "CHAINE_ROMPUE" for check in found):
        raise Refused(
            "Des écritures ne correspondent plus à leur empreinte : la clôture est impossible.",
            code="CHAINE_ROMPUE",
        )
    if found:
        raise Refused(
            "Des contrôles empêchent la clôture : levez chaque point.", code="CONTROLES_NON_LEVES"
        )


# Demande, puis accord d'une autre personne.


def _period(ledger, period_id) -> Period:
    through = _months(ledger).select_related("year").get(pk=period_id)
    if through.status == Period.Status.SEALED:
        raise Refused("Ce mois est déjà clôturé.", code="PERIODE_SCELLEE")
    return through


def request(ledger_id, *, period_id) -> BookSeal:
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        through = _period(ledger, period_id)
        if BookSeal.objects.filter(ledger=ledger, status=Status.REQUESTED).exists():
            raise Refused("Une clôture est déjà demandée.", code="DEMANDE_EN_COURS")
        _refuse(checks(ledger, through))
        seal = BookSeal(
            ledger=ledger,
            through=through,
            requested_at=timezone.now(),
            requested_by_id=current().user_id,
        )
        seal.save()
        audit.record("period.seal_request", seal, after={"through": periods.name(through)})
        for pk, user_id in _people(ledger).items():
            if user_id != current().user_id:
                notifications.notify(pk, "accounting_period.sealing", period=periods.name(through))
        common.changed()
    return seal


def _pending(ledger_id, seal_id, expected_version) -> tuple[Ledger, BookSeal]:
    ledger = common.lock(ledger_id, active=True)
    seal = (
        BookSeal.objects.select_for_update(of=("self",))
        .select_related("through__year")
        .get(pk=seal_id, ledger=ledger)
    )
    common.check_version(seal, expected_version)
    if seal.status != Status.REQUESTED or seal.through.kind != Period.Kind.MONTH:
        raise Refused("Cette demande n'est plus en attente.", code="DEMANDE_ABSENTE")
    return ledger, seal


def cancel(ledger_id, seal_id, *, expected_version) -> BookSeal:
    """Refusée par un collègue, ou retirée par son auteur : les mois restent fermés."""
    with transaction.atomic():
        _, seal = _pending(ledger_id, seal_id, expected_version)
        seal.status = Status.CANCELLED
        seal.version += 1
        seal.save()
        audit.record("period.seal_cancel", seal, before={"through": periods.name(seal.through)})
        common.changed()
    return seal


def entries_of(months) -> dict:
    """Nombre d'écritures de ces mois, et empreinte de leurs empreintes, dans l'ordre."""
    rows = Entry.objects.filter(period__in=months, status__in=Entry.BOOKED).order_by(
        "journal__code", "year__starts_on", "number"
    )
    digest, count = hashlib.sha256(), 0
    for value in rows.values_list("hash", flat=True).iterator(chunk_size=5000):
        digest.update(value.encode())
        count += 1
    return {"count": count, "sha256": digest.hexdigest()}


def digest_of(content) -> str:
    text = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def keep(seal, kind, content) -> str:
    titles = {**editions.TITLES, **editions.ANNUAL, Kind.CERTIFICATE: "Attestation de clôture"}
    title = titles[kind]
    stored = files.store(
        content,
        name=f"{title} {seal.through.ends_on:%Y-%m}.pdf",
        content_type="application/pdf",
    )
    SealedBook(seal=seal, kind=kind, file=stored).save()
    return stored.sha256


def certificate(ledger, seal, months, moment) -> bytes:
    books = pdf.Book(
        "Attestation de clôture informatique",
        company=editions.company(ledger),
        lines=[f"Mois clôturés : {', '.join(periods.name(m) for m in months)}"],
        foot=f"Arrêté le {editions.stamp(moment)}",
    )
    books.text(
        "",
        f"Écritures couvertes : {seal.content['entries']['count']}",
        f"Empreinte des écritures : {seal.content['entries']['sha256']}",
        f"Clôture précédente : {seal.content['previous'] or 'aucune'}",
        "",
    )
    titles = {**editions.TITLES, **editions.ANNUAL}
    for kind, sha256 in seal.content["books"].items():
        books.text(f"{titles[Kind(kind)]} : {sha256}")
    books.text("", f"Empreinte de la clôture : {seal.hash}", "")
    books.text("Conservez ce document avec vos sauvegardes : il prouve l'état des livres.")
    return books.done()


def confirm(ledger_id, seal_id, *, expected_version) -> BookSeal:
    """Une seconde personne prononce la clôture. Rien ne permet de revenir en arrière."""
    with transaction.atomic():
        ledger, seal = _pending(ledger_id, seal_id, expected_version)
        if seal.requested_by_id == current().user_id:
            raise Refused(
                "Vous avez demandé cette clôture : une autre personne doit la prononcer.",
                code="AUTO_APPROBATION",
            )
        through = _period(ledger, seal.through_id)
        _refuse(checks(ledger, through))
        months, table = _covered(ledger, through), statement_tables.published(ledger)
        before, moment = last(ledger), timezone.now()
        start, end = months[0].starts_on, through.ends_on
        sites = everywhere(ledger)
        digits = Decimal(1).scaleb(-money.currency(ledger.currency).decimals)
        seal.statements = statements.frozen(
            ledger, table.items, start=through.year.starts_on, end=end, sites=sites, unit=digits
        )
        books = {}
        for kind in editions.TITLES:
            state = kind == Kind.STATEMENTS
            books[kind.value] = keep(
                seal,
                kind,
                editions.render(
                    ledger,
                    kind,
                    start=through.year.starts_on if state else start,
                    end=end,
                    sites=sites,
                    unit=digits,
                    moment=moment,
                    final=True,
                    found={**seal.statements, "table": table} if state else None,
                ),
            )
        seal.content = {
            "ledger": str(ledger.pk),
            "company": editions.company(ledger),
            "months": [month.starts_on.isoformat() for month in months],
            "entries": entries_of(months),
            "books": books,
            "table": table.number,
            "previous": before.hash if before else "",
            "requested_by": str(seal.requested_by_id),
            "sealed_by": str(current().user_id),
            "sealed_at": moment.astimezone(datetime.UTC).isoformat(),
        }
        seal.hash = digest_of(seal.content)
        keep(seal, Kind.CERTIFICATE, certificate(ledger, seal, months, moment))
        seal.table, seal.status = table, Status.SEALED
        seal.sealed_at, seal.sealed_by_id = moment, current().user_id
        seal.version += 1
        seal.save()
        for month in months:
            month.status, month.seal = Period.Status.SEALED, seal
            month.version += 1
            month.save()
            periods.publish("period_sealed", ledger, month)
        audit.record(
            "period.seal",
            seal,
            after={
                "months": [periods.name(month) for month in months],
                "hash": seal.hash,
                "requested_by": str(seal.requested_by_id),
            },
        )
        common.changed()
    return seal


def broken(ledger) -> list[str]:
    """Clôtures dont l'empreinte, les écritures ou l'enchaînement ne concordent plus."""
    found, previous = [], ""
    rows = BookSeal.objects.filter(ledger=ledger, status=Status.SEALED)
    for seal in rows.select_related("through").order_by("sealed_at"):
        same = (
            seal.hash == digest_of(seal.content)
            and seal.content["previous"] == previous
            and seal.content["entries"] == entries_of(seal.periods.all())
        )
        if not same:
            found.append(f"clôture {periods.name(seal.through)}")
        previous = seal.hash
    return found

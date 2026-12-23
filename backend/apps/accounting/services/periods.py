"""Exercices et périodes : ouverture, fermeture, réouverture à deux (section 5)."""

import datetime
from calendar import monthrange

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import approvals, audit, books, domain_events, notifications

from ..models import Entry, FiscalYear, Ledger, Period
from . import common

Status, Kind = Period.Status, Period.Kind
DAY = datetime.timedelta(days=1)
MAX_OPEN_YEARS = 2


def today() -> datetime.date:
    """Le jour de l'organisation : un dossier couvre plusieurs établissements."""
    return approvals.today()


def name(period) -> str:
    kind = " (inventaire)" if period.kind == Kind.INVENTORY else ""
    return f"{period.ends_on:%m/%Y}{kind}"


def _month_end(day):
    return day.replace(day=monthrange(day.year, day.month)[1])


# Exercices.


def _create(ledger, starts_on, ends_on, kept_from) -> FiscalYear:
    year = FiscalYear(ledger=ledger, starts_on=starts_on, ends_on=ends_on, kept_from=kept_from)
    year.save()
    start, number = starts_on, 1
    while start <= ends_on:
        end = _month_end(start)
        if end >= kept_from:
            Period(year=year, number=number, starts_on=start, ends_on=end).save()
        start, number = end + DAY, number + 1
    Period(year=year, number=number, kind=Kind.INVENTORY, starts_on=ends_on, ends_on=ends_on).save()
    audit.record(
        "fiscal_year.open",
        year,
        after={
            "starts_on": starts_on.isoformat(),
            "ends_on": ends_on.isoformat(),
            "kept_from": kept_from.isoformat(),
        },
    )
    common.changed()
    return year


def set_first_year(ledger_id, *, starts_on, extended=False, kept_from=None) -> FiscalYear:
    """Premier exercice tenu ici. Il se corrige tant que le dossier est en préparation."""
    kept_from = kept_from or starts_on
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        if ledger.status == Ledger.Status.ACTIVE:
            raise Refused(
                "Le dossier est actif : son premier exercice ne change plus.", code="DOSSIER_ACTIF"
            )
        if abs(starts_on.year - today().year) > 2:
            raise Refused("Cet exercice est trop éloigné d'aujourd'hui.", code="DATE_INVALIDE")
        if extended and starts_on.month < 7:  # AUDCIF, article 7.
            raise Refused(
                "Seule une société créée au second semestre peut prolonger son premier exercice.",
                code="DATE_INVALIDE",
            )
        ends_on = datetime.date(starts_on.year + bool(extended), 12, 31)
        if not starts_on <= kept_from < ends_on or (kept_from != starts_on and kept_from.day != 1):
            raise Refused(
                "La reprise commence le premier jour d'un mois de cet exercice.",
                code="DATE_INVALIDE",
            )
        Period.objects.filter(year__ledger=ledger).delete()
        FiscalYear.objects.filter(ledger=ledger).delete()
        return _create(ledger, starts_on, ends_on, kept_from)


def add_next_year(ledger_id) -> FiscalYear:
    """L'exercice suivant, sans interruption (RG-PRD-05) ; deux ouverts au plus (5.1)."""
    with transaction.atomic():
        ledger = common.lock(ledger_id, active=True)
        years = FiscalYear.objects.filter(ledger=ledger)
        last = years.order_by("-starts_on").first()
        if years.filter(status=FiscalYear.Status.OPEN).count() >= MAX_OPEN_YEARS:
            raise Refused(
                "Deux exercices sont déjà ouverts : clôturez d'abord le plus ancien.",
                code="EXERCICES_OUVERTS",
            )
        start = last.ends_on + DAY
        year = _create(ledger, start, datetime.date(start.year, 12, 31), start)
        open_due(ledger)
    return year


# Périodes.


def _all(ledger):
    return Period.objects.filter(year__ledger=ledger)


def _previous(ledger, period) -> Period | None:
    """Le mois d'avant. L'inventaire d'un exercice n'empêche pas le suivant d'avancer."""
    months = _all(ledger).filter(kind=Kind.MONTH).order_by("-starts_on")
    if period.kind == Kind.INVENTORY:
        return months.filter(year_id=period.year_id).first()
    return months.filter(starts_on__lt=period.starts_on).first()


def _locked(ledger_id, period_id, expected_version) -> tuple[Ledger, Period]:
    ledger = common.lock(ledger_id, active=True)
    period = _all(ledger).select_for_update(of=("self",)).get(pk=period_id)
    common.check_version(period, expected_version)
    if period.status == Status.SEALED:  # RG-PRD-02
        raise Refused("Cette période est clôturée définitivement.", code="PERIODE_SCELLEE")
    return ledger, period


def _open(ledger, period) -> None:
    period.status = Status.OPEN
    period.version += 1
    period.save()
    audit.record("period.open", period, after={"period": name(period)})
    if period.kind == Kind.MONTH:
        from . import entries

        entries.reverse_due(ledger, period)


def open_due(ledger) -> int:
    """Ouvre les périodes dont le premier jour est arrivé."""
    due = list(_all(ledger).filter(status=Status.COMING, starts_on__lte=today()))
    for period in due:
        _open(ledger, period)
    if due:
        common.changed()
    return len(due)


def open_months() -> int:
    """Tâche planifiée : un nouveau mois s'ouvre sans geste du comptable."""
    count = 0
    for pk in Ledger.objects.filter(status=Ledger.Status.ACTIVE).values_list("pk", flat=True):
        with transaction.atomic():
            count += open_due(common.lock(pk))
    return count


def open_period(ledger_id, period_id, *, expected_version) -> Period:
    """Ouvre un mois en avance, dans l'ordre."""
    with transaction.atomic():
        ledger, period = _locked(ledger_id, period_id, expected_version)
        if period.status != Status.COMING:
            raise Refused("Cette période est déjà ouverte.", code="PERIODE_OUVERTE")
        before = _previous(ledger, period)
        if before and before.status == Status.COMING:
            raise Refused(f"Ouvrez d'abord {name(before)}.", code="PERIODE_PRECEDENTE")
        _open(ledger, period)
        common.changed()
    return period


def checks(ledger, period) -> list[dict]:
    """Points relevés avant fermeture (5.3) : [{code, blocking, detail}].

    Ceux de la banque, du stock et des comptes d'attente arrivent avec leurs lots.
    """
    from . import chain, closing_checks, ledgers

    found = []
    before = _previous(ledger, period)
    if before and (before.status not in (Status.CLOSED, Status.SEALED) or before.needs_review):
        found.append(
            {"code": "PERIODE_PRECEDENTE_OUVERTE", "blocking": True, "detail": name(before)}
        )
    if period.ends_on >= today():
        found.append({"code": "PERIODE_EN_COURS", "blocking": True, "detail": ""})
    if count := period.entries.filter(status__in=Entry.DRAFTS).count():
        found.append({"code": "BROUILLARD_RESTANT", "blocking": True, "detail": str(count)})
    if broken := chain.broken(Entry.objects.filter(period=period)):
        detail = ", ".join(chain.name(entry) for entry in broken[:5])
        found.append({"code": "CHAINE_ROMPUE", "blocking": True, "detail": detail})
    found += closing_checks.found(ledger, period.ends_on)
    if names := ledgers.without_module(ledger.legal_entity_id):
        found.append(
            {
                "code": "ETABLISSEMENT_SANS_MODULE",
                "blocking": False,
                "detail": ", ".join(names),
            }
        )
    return found


def _publish(kind, ledger, period) -> None:
    domain_events.publish(
        f"accounting.{kind}",
        {
            "ledger_id": str(ledger.pk),
            "legal_entity_id": str(ledger.legal_entity_id),
            "period_id": str(period.pk),
            "kind": period.kind,
            "starts_on": period.starts_on.isoformat(),
            "ends_on": period.ends_on.isoformat(),
        },
        producer="accounting",
    )


def _deposit(ledger) -> None:
    """Dépose au CORE le dernier jour fermé sans interruption (RG-PRD-06)."""
    limit = None
    for month in _all(ledger).filter(kind=Kind.MONTH).order_by("starts_on"):
        if month.status not in (Status.CLOSED, Status.SEALED):
            break
        limit = month.ends_on
    books.set_closed_through(ledger.legal_entity_id, limit)


def close(ledger_id, period_id, *, expected_version, justifications=None) -> Period:
    """Ferme le mois, ou confirme un mois « à recontrôler ». Réversible (décision C9)."""
    reasons = {k: v.strip() for k, v in (justifications or {}).items() if v.strip()}
    with transaction.atomic():
        ledger, period = _locked(ledger_id, period_id, expected_version)
        if period.status == Status.COMING or (
            period.status == Status.CLOSED and not period.needs_review
        ):
            raise Refused("Seule une période ouverte se ferme.", code="PERIODE_NON_OUVERTE")
        found = checks(ledger, period)
        blocking = {check["code"] for check in found if check["blocking"]}
        if "PERIODE_PRECEDENTE_OUVERTE" in blocking:  # RG-PRD-01
            raise Refused(
                "La période précédente n'est pas fermée.", code="PERIODE_PRECEDENTE_OUVERTE"
            )
        if blocking:
            reason = (
                "Cette période n'est pas terminée."
                if "PERIODE_EN_COURS" in blocking
                else "Des contrôles empêchent la fermeture : levez chaque point bloquant."
            )
            raise Refused(reason, code="CONTROLES_NON_LEVES")
        warned = {check["code"] for check in found}
        if warned - set(reasons):
            raise Refused(
                "Justifiez chaque avertissement avant de fermer.", code="CONTROLES_NON_LEVES"
            )
        period.justifications = {code: reasons[code] for code in sorted(warned)}
        period.status, period.needs_review = Status.CLOSED, False
        period.closed_at, period.closed_by_id = timezone.now(), current().user_id
        period.version += 1
        period.save()
        audit.record(
            "period.close",
            period,
            after={"period": name(period), "justifications": period.justifications},
        )
        _deposit(ledger)
        _publish("period_closed", ledger, period)
        common.changed()
    return period


def request_reopening(ledger_id, period_id, *, expected_version, reason) -> Period:
    if not reason.strip():
        raise Refused("Rouvrir une période exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ledger, period = _locked(ledger_id, period_id, expected_version)
        if period.status != Status.CLOSED:
            raise Refused("Seule une période fermée se rouvre.", code="PERIODE_NON_FERMEE")
        if period.reopen_requested_at:
            raise Refused("La réouverture est déjà demandée.", code="DEMANDE_EN_COURS")
        period.reopen_reason = reason.strip()
        period.reopen_requested_at = timezone.now()
        period.reopen_requested_by_id = current().user_id
        period.version += 1
        period.save()
        audit.record(
            "period.reopen_request",
            period,
            after={"period": name(period), "reason": period.reopen_reason},
        )
        _tell(ledger, period)
        common.changed()
    return period


def _tell(ledger, period) -> None:
    """Prévient une fois chaque autre personne qui peut accorder la réouverture."""
    from . import ledgers

    people = {
        membership.pk: membership.user_id
        for place in ledgers.places(ledger.legal_entity_id)
        for membership in notifications.holders("period.reopen", place.pk)
    }
    for membership_id, user_id in people.items():
        if user_id != current().user_id:
            notifications.notify(
                membership_id,
                "accounting_period.reopening",
                period=name(period),
                reason=period.reopen_reason,
            )


def _forget_request(period) -> None:
    period.reopen_reason = ""
    period.reopen_requested_at = period.reopen_requested_by = None


def cancel_reopening(ledger_id, period_id, *, expected_version) -> Period:
    """Refusée par un collègue, ou retirée par son auteur : la période reste fermée."""
    with transaction.atomic():
        _, period = _locked(ledger_id, period_id, expected_version)
        _requested(period)
        audit.record("period.reopen_cancel", period, before={"reason": period.reopen_reason})
        _forget_request(period)
        period.version += 1
        period.save()
        common.changed()
    return period


def _requested(period) -> None:
    if not period.reopen_requested_at:
        raise Refused("Aucune réouverture n'est demandée.", code="DEMANDE_ABSENTE")


def confirm_reopening(ledger_id, period_id, *, expected_version) -> Period:
    """Une seconde personne rouvre ; les périodes suivantes sont à recontrôler (RG-PRD-03)."""
    with transaction.atomic():
        ledger, period = _locked(ledger_id, period_id, expected_version)
        _requested(period)
        if period.reopen_requested_by_id == current().user_id:
            raise Refused(
                "Vous avez demandé cette réouverture : une autre personne doit l'accorder.",
                code="AUTO_APPROBATION",
            )
        reason, author = period.reopen_reason, str(period.reopen_requested_by_id)
        _forget_request(period)
        period.status, period.closed_at, period.closed_by = Status.OPEN, None, None
        period.justifications, period.needs_review = {}, False
        period.version += 1
        period.save()
        after = _all(ledger).filter(status=Status.CLOSED, needs_review=False).exclude(pk=period.pk)
        for later in after.filter(starts_on__gte=period.starts_on):
            later.needs_review = True
            later.version += 1
            later.save()
        audit.record(
            "period.reopen",
            period,
            after={"period": name(period), "reason": reason, "requested_by": author},
        )
        _deposit(ledger)
        _publish("period_reopened", ledger, period)
        common.changed()
    return period

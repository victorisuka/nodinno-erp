"""Règles d'imputation : proposition, essai sur des pièces réelles, publication (7.1, 7.7)."""

import datetime

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Organisation
from apps.core.services import audit
from apps.socle.models import PaymentMethod, SalesFamily, Tax
from apps.socle.services.profiles import PROFILES

from ..models import (
    Account,
    Department,
    FiscalYear,
    Ledger,
    PostingRule,
    RuleLine,
    RuleVersion,
    SourceDocument,
    ThirdParty,
)
from . import accounts, common, integration, posting
from .kinds import KINDS, NATURES, proposals

Status, Source, Amount, Side = (
    RuleVersion.Status,
    RuleLine.Source,
    RuleLine.Amount,
    RuleLine.Side,
)
EXAMPLES, LOOKED_AT = 10, 300
DAY = datetime.timedelta(days=1)
TAKEN = "Une règle a déjà cette nature et ces conditions : modifiez-la."


def vat_codes() -> list[str]:
    """Taxes que le profil du pays crée lui-même ; les autres relèvent du comptable."""
    country = Organisation.objects.values_list("country", flat=True).get(
        pk=current().organisation_id
    )
    return [tax["code"] for tax in PROFILES.get((country or "").upper(), {}).get("taxes", ())]


def _start(ledger) -> datetime.date:
    found = (
        FiscalYear.objects.filter(ledger=ledger)
        .order_by("starts_on")
        .values_list("kept_from", flat=True)
        .first()
    )
    if found is None:
        raise Refused("Ouvrez d'abord le premier exercice.", code="EXERCICE_ABSENT")
    return found


# Règles proposées.


def _chart(ledger) -> dict:
    rows = accounts.with_children(
        Account.objects.filter(ledger=ledger, status=Account.Status.ACTIVE)
    )
    return {row.number: row for row in rows.filter(subdivided=False)}


def propose(ledger_id) -> dict:
    """Crée en brouillon les règles des schémas validés qui manquent, et complète les brouillons
    dont le compte manquait au plan. Ne touche à rien de ce que le comptable a choisi."""
    created = completed = 0
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        start, chart = _start(ledger), _chart(ledger)
        services = {
            row.code: row
            for row in Department.objects.filter(ledger=ledger, status=Department.Status.ACTIVE)
        }
        known = {
            (row.kind, row.family, row.tax, row.method)
            for row in PostingRule.objects.filter(ledger=ledger, establishment=None)
        }
        families = list(SalesFamily.objects.order_by("code").values_list("code", flat=True))
        vat = vat_codes()
        codes = list(Tax.objects.order_by("code").values_list("code", flat=True))
        for item in proposals(
            families, [c for c in codes if c in vat], [c for c in codes if c not in vat]
        ):
            if (item.kind, item.family, item.tax, item.method) in known:
                continue
            rule = PostingRule(
                ledger=ledger,
                kind=item.kind,
                family=item.family,
                tax=item.tax,
                method=item.method,
            )
            rule.save()
            version = RuleVersion(rule=rule, valid_from=start, edited_by_id=current().user_id)
            version.save()
            for position, line in enumerate(item.lines, start=1):
                numbers = line.account.split("/")
                number = next((n for n in numbers if n in chart), numbers[0])
                RuleLine(
                    rule_version=version,
                    position=position,
                    side=line.side,
                    source=Source.METHOD if line.method else Source.FIXED,
                    account=chart.get(number),
                    wanted="" if number in chart else number,
                    amount=line.amount,
                    department=services.get(line.department),
                ).save()
            created += 1
        waiting = RuleLine.objects.filter(
            rule_version__rule__ledger=ledger, rule_version__status=Status.DRAFT, account=None
        ).exclude(wanted="")
        for line in waiting:
            if line.wanted in chart:
                line.account, line.wanted = chart[line.wanted], ""
                line.save()
                completed += 1
        audit.record("posting_rule.propose", ledger, after={"created": created})
        common.changed()
    return {"created": created, "completed": completed}


# Brouillon.


def _conditions(ledger, kind, data) -> dict:
    allowed = kind.conditions
    values = {name: (data.get(name) or "").strip() for name in ("family", "tax", "method")}
    for name, value in values.items():
        if value and name not in allowed:
            raise Refused(f"« {kind.label} » n'a pas cette condition.", code="CONDITION_INVALIDE")
    known = {
        "family": lambda v: (
            v in NATURES if kind.natures else SalesFamily.objects.filter(code=v).exists()
        ),
        "tax": lambda v: Tax.objects.filter(code=v).exists(),
        "method": lambda v: v in PaymentMethod.Kind.values,
    }
    for name, value in values.items():
        if value and not known[name](value):
            raise Refused(f"Condition inconnue : {value}.", code="CONDITION_INVALIDE")
    if kind.code == "treasury" and not values["method"]:
        raise Refused("Choisissez le moyen de paiement.", code="CONDITION_INVALIDE")
    site = data.get("establishment_id")
    if site:
        from . import ledgers

        if not ledgers.places(ledger.legal_entity_id).filter(pk=site).exists():
            raise Refused("Établissement inconnu.", code="CONDITION_INVALIDE")
    return {**values, "establishment_id": site}


def _line(ledger, kind, rank, data) -> RuleLine:
    def refuse(message, code="REGLE_INCOMPLETE"):
        raise Refused(f"Ligne {rank} : {message}", code=code)

    source = data.get("source") or Source.FIXED
    amount = data.get("amount") or Amount.MAIN
    if source == Source.METHOD and not kind.uses_method:
        refuse("cette nature n'a pas de moyen de paiement.")
    if amount == Amount.COUNTER and not kind.uses_counter:
        refuse("cette nature n'a qu'un montant.")
    line = RuleLine(position=rank, side=data["side"], source=source, amount=amount)
    if source == Source.METHOD:
        return line
    if not data.get("account_id"):
        refuse("choisissez un compte.")
    line.account = Account.objects.get(pk=data["account_id"], ledger=ledger)
    accounts.check_postable(line.account)
    if data.get("third_party_id"):
        line.third_party = ThirdParty.objects.get(pk=data["third_party_id"], ledger=ledger)
        if line.third_party.account_id != line.account.pk:
            refuse(f"choisissez un tiers du compte {line.account.number}.")
    if data.get("department_id"):
        line.department = Department.objects.get(pk=data["department_id"], ledger=ledger)
    if line.account.number[0] not in "67":
        line.department = None
    elif line.department is None:
        refuse("choisissez un service.", "AXE_OBLIGATOIRE")
    return line


def _rows(ledger, kind, rows) -> list[RuleLine]:
    """Chaque ligne porte tout le montant : autant de débits que de crédits. Aucune ligne : le
    fait n'a pas d'effet comptable."""
    lines = [_line(ledger, kind, rank, row) for rank, row in enumerate(rows, start=1)]
    if kind.single:
        if len(lines) != 1:
            raise Refused("Cette règle donne un seul compte.", code="REGLE_INCOMPLETE")
        return lines
    debits = sum(line.side == Side.DEBIT for line in lines)
    if debits * 2 != len(lines):
        raise Refused(
            "Chaque ligne porte tout le montant : il faut autant de débits que de crédits.",
            code="ECRITURE_DESEQUILIBREE",
        )
    return lines


def _write(version, lines) -> None:
    version.status, version.edited_by_id = Status.DRAFT, current().user_id
    version.save()
    version.lines.all().delete()
    for line in lines:
        line.rule_version = version
        line.save()


def _name(rule) -> str:
    details = ", ".join(filter(None, (rule.family, rule.tax, rule.method)))
    return f"{KINDS[rule.kind].label}{f' ({details})' if details else ''}"


def create(ledger_id, *, kind, valid_from=None, lines=(), **conditions) -> PostingRule:
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        if kind not in KINDS:
            raise Refused("Nature de fait inconnue.", code="CONDITION_INVALIDE")
        found = KINDS[kind]
        rule = PostingRule(ledger=ledger, kind=kind, **_conditions(ledger, found, conditions))
        common.save(rule, TAKEN)
        version = RuleVersion(rule=rule, valid_from=valid_from or _start(ledger))
        _write(version, _rows(ledger, found, lines))
        audit.record("posting_rule.create", rule, after={"rule": _name(rule)})
        common.changed()
    return rule


def _rule(ledger, rule_id) -> PostingRule:
    return PostingRule.objects.select_for_update().get(pk=rule_id, ledger=ledger)


def _draft(rule) -> RuleVersion | None:
    return rule.versions.filter(status__in=RuleVersion.DRAFTS).first()


def _latest(rule) -> RuleVersion | None:
    return rule.versions.filter(status__in=RuleVersion.LIVE).order_by("-valid_from").first()


def save(ledger_id, rule_id, *, expected_version, valid_from, lines) -> PostingRule:
    """Modifie le brouillon, ou prépare la version suivante d'une règle publiée (RG-IMA-03).
    `expected_version` : celle du brouillon, ou zéro quand il n'y en a pas."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        rule = _rule(ledger, rule_id)
        version, last = _draft(rule), _latest(rule)
        if version is None:
            number = last.number + 1 if last else 1
            version = RuleVersion(rule=rule, number=number, version=0)
        common.check_version(version, expected_version)
        if last and valid_from <= last.valid_from:
            raise Refused(
                f"La version en vigueur commence le {last.valid_from:%d/%m/%Y} : la suivante "
                "commence après.",
                code="DATE_INVALIDE",
            )
        version.valid_from = valid_from
        version.version += 1
        _write(version, _rows(ledger, KINDS[rule.kind], lines))
        audit.record(
            "posting_rule.edit", rule, after={"rule": _name(rule), "version": version.number}
        )
        common.changed()
    return rule


def remove(ledger_id, rule_id, *, expected_version) -> None:
    """Retire le brouillon ; la règle avec lui si elle n'a jamais été publiée."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        rule = _rule(ledger, rule_id)
        version = _draft(rule)
        if version is None:
            raise Refused(
                "Une règle publiée ne se supprime pas : préparez une nouvelle version.",
                code="REGLE_PUBLIEE",
            )
        common.check_version(version, expected_version)
        audit.record("posting_rule.delete", rule, before={"rule": _name(rule)})
        version.lines.all().delete()
        version.delete()
        if not rule.versions.exists():
            rule.delete()
        common.changed()


# Essai.


def _complete(ledger, version) -> None:
    for line in version.lines.select_related("account"):
        if line.source == Source.METHOD:
            continue
        if line.account is None:
            wanted = f" {line.wanted}, absent du plan ou subdivisé" if line.wanted else ""
            raise Refused(
                f"Ligne {line.position} : choisissez un compte{wanted}.", code="REGLE_INCOMPLETE"
            )
        accounts.check_postable(line.account)
        if line.account.number[0] in "67" and line.department_id is None:
            raise Refused(f"Ligne {line.position} : choisissez un service.", code="AXE_OBLIGATOIRE")


def _family(rules, element) -> str:
    try:
        return rules.family_of(element)
    except Refused:
        return ""  # Famille encore sans nature : la pièce le dira elle-même.


def _concerns(rules, rule, fact) -> bool:
    if rule.establishment_id and str(rule.establishment_id) != fact.establishment_id:
        return False
    if rule.kind == "treasury":
        return any(e.method == rule.method and not e.account for e in fact.elements)
    if KINDS[rule.kind].single:
        return False  # Un écart ne se connaît qu'en écrivant la pièce.
    return any(
        e.kind == rule.kind
        and (not rule.family or rule.family == _family(rules, e))
        and (not rule.tax or rule.tax == e.tax)
        and (not rule.method or rule.method == e.method)
        for e in fact.elements
    )


def _attempt(rules, fact) -> dict:
    try:
        made = posting.compute(
            rules, fact.elements, establishment_id=fact.establishment_id, day=fact.day
        )
        return {"lines": posting.shown(made.rows), "message": ""}
    except Refused as error:
        return {"lines": [], "message": str(error.detail)}


def _examples(ledger, version) -> list[dict]:
    """Les dernières pièces concernées : résultat actuel, puis avec la règle à l'essai."""
    now, then = posting.Rules(ledger), posting.Rules(ledger, trial=version)
    found = []
    rows = SourceDocument.objects.filter(ledger=ledger).select_related("event")
    for document in rows.order_by("-event__occurred_at")[:LOOKED_AT]:
        try:
            fact = integration.translate(document.event)
        except Refused:
            continue
        if not _concerns(now, version.rule, fact):
            continue
        before, after = _attempt(now, fact), _attempt(then, fact)
        found.append(
            {
                "document_id": document.pk,
                "label": document.label,
                "day": document.day,
                "before": before,
                "after": after,
                "changed": before != after,
            }
        )
        if len(found) == EXAMPLES:
            break
    return found


def _under_draft(ledger, rule_id) -> tuple[PostingRule, RuleVersion]:
    rule = _rule(ledger, rule_id)
    version = _draft(rule)
    if version is None:
        raise Refused("Cette règle n'a pas de brouillon.", code="REGLE_PUBLIEE")
    return rule, version


def test(ledger_id, rule_id) -> list[dict]:
    """Compare l'ancien et le nouveau résultat sur des pièces réelles ; rien n'est écrit."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        _, version = _under_draft(ledger, rule_id)
        _complete(ledger, version)
        examples = _examples(ledger, version)
        if version.status != Status.TESTED:
            version.status = Status.TESTED
            version.version += 1
            version.save()
            common.changed()
    return examples


# Publication.


def publish(ledger_id, rule_id) -> PostingRule:
    """Une autre personne que l'auteur publie (18.5). La version d'avant garde ses pièces."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        rule, version = _under_draft(ledger, rule_id)
        if version.status != Status.TESTED:
            raise Refused("Essayez la règle avant de la publier.", code="REGLE_NON_TESTEE")
        if version.edited_by_id == current().user_id:
            raise Refused(
                "Vous avez écrit cette règle : une autre personne la publie.",
                code="AUTO_APPROBATION",
            )
        _complete(ledger, version)
        last = _latest(rule)
        if last:
            if version.valid_from <= last.valid_from:
                raise Refused(
                    "Cette version commence avant celle qu'elle remplace.", code="DATE_INVALIDE"
                )
            last.status, last.valid_to = Status.REPLACED, version.valid_from - DAY
            last.version += 1
            last.save()
        version.status = Status.PUBLISHED
        version.published_at, version.published_by_id = timezone.now(), current().user_id
        version.version += 1
        version.save()
        audit.record(
            "posting_rule.publish",
            rule,
            after={
                "rule": _name(rule),
                "version": version.number,
                "valid_from": version.valid_from.isoformat(),
            },
        )
        common.changed()
    return rule


def many(ledger_id, action) -> list[dict]:
    """Tous les brouillons, l'un après l'autre : un refus n'arrête pas les suivants."""
    step, status = (test, Status.DRAFT) if action == "test" else (publish, Status.TESTED)
    report = []
    rows = PostingRule.objects.filter(ledger_id=ledger_id, versions__status=status)
    for rule in rows.order_by("kind", "family", "tax", "method"):
        message = ""
        try:
            step(ledger_id, rule.pk)
        except Refused as error:
            message = str(error.detail)
        report.append({"id": rule.pk, "name": _name(rule), "message": message})
    return report


def missing(ledger) -> int:
    """Règles encore à publier avant que tout se compte seul."""
    if ledger is None or ledger.status != Ledger.Status.ACTIVE:
        return 0
    return RuleVersion.objects.filter(rule__ledger=ledger, status__in=RuleVersion.DRAFTS).count()

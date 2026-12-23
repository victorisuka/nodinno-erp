"""Dossier comptable d'une entité juridique : ouverture et activation (section 4.1)."""

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, LegalEntity
from apps.core.services import audit, modules

from ..models import Account, FiscalYear, Journal, Ledger
from . import common, departments, journals, periods

Status = Ledger.Status


def of(establishment_id) -> Ledger | None:
    """Le dossier de la société de cet établissement (RG-ACC-06)."""
    return (
        Ledger.objects.select_related("legal_entity")
        .filter(
            legal_entity__in=Establishment.objects.filter(pk=establishment_id).values(
                "legal_entity"
            )
        )
        .first()
    )


def required(establishment_id) -> Ledger:
    ledger = of(establishment_id)
    if ledger is None:
        raise Refused("Cette société n'a pas encore de dossier comptable.", code="DOSSIER_ABSENT")
    return ledger


def places(entity_id):
    """Établissements dont les pièces entrent dans le dossier."""
    return Establishment.objects.filter(legal_entity_id=entity_id).exclude(
        status__in=[Establishment.Status.CLOSED, Establishment.Status.DRAFT]
    )


def covered(entity_id) -> list[Establishment]:
    """Établissements dont les pièces arrivent : le module y est actif."""
    situation = modules.situation()
    return [
        place
        for place in places(entity_id).order_by("name")
        if situation.state(place.pk, "accounting") == modules.State.ACTIVE
    ]


def without_module(entity_id) -> list[str]:
    """La comptabilité couvre toute la société : ceux dont les pièces n'arriveront pas."""
    situation = modules.situation()
    return [
        place.name
        for place in places(entity_id).order_by("name")
        if situation.state(place.pk, "accounting") != modules.State.ACTIVE
    ]


def _calendar_year(entity) -> bool:
    return (entity.fiscal_year_start_month, entity.fiscal_year_start_day) == (1, 1)


def open_ledger(establishment_id) -> Ledger:
    with transaction.atomic():
        entity_id = Establishment.objects.values_list("legal_entity_id", flat=True).get(
            pk=establishment_id
        )
        entity = LegalEntity.objects.select_for_update().get(pk=entity_id)
        if entity.status != LegalEntity.Status.ACTIVE:
            raise Refused("L'entité juridique de l'établissement est archivée.")
        if Ledger.objects.filter(legal_entity=entity).exists():
            raise Refused("Cette société a déjà un dossier comptable.", code="DOSSIER_EXISTANT")
        if not _calendar_year(entity):  # AUDCIF, article 7 (section 5.1).
            raise Refused(
                "Sous le référentiel OHADA, l'exercice commence le 1er janvier : corrigez le "
                "début d'exercice de l'entité juridique.",
                code="DEBUT_EXERCICE",
            )
        ledger = Ledger(legal_entity=entity)
        ledger.save()
        journals.defaults(ledger)
        departments.defaults(ledger)
        audit.record("ledger.open", ledger, after={"entity": entity.legal_name})
        common.changed()
    return ledger


def currency(ledger) -> str:
    return ledger.currency or ledger.legal_entity.accounting_currency


def checks(ledger) -> list[dict]:
    """Ce qui manque avant de passer à « actif » : [{code, blocking, detail}]."""
    found = []

    def missing(code, blocking, detail=""):
        found.append({"code": code, "blocking": blocking, "detail": detail})

    if not Account.objects.filter(ledger=ledger, status=Account.Status.ACTIVE).exists():
        missing("PLAN_VIDE", True)
    if not FiscalYear.objects.filter(ledger=ledger).exists():
        missing("EXERCICE_ABSENT", True)
    if not Journal.objects.filter(
        ledger=ledger, status=Journal.Status.ACTIVE, type__in=Journal.TREASURY
    ).exists():
        missing("SANS_TRESORERIE", False)
    if names := without_module(ledger.legal_entity_id):
        missing("ETABLISSEMENT_SANS_MODULE", False, ", ".join(names))
    return found


def activate(ledger_id, *, expected_version) -> Ledger:
    """Fige la monnaie et ouvre les mois échus. Un dossier actif ne redevient pas brouillon."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        common.check_version(ledger, expected_version)
        if ledger.status == Status.ACTIVE:
            raise Refused("Ce dossier est déjà actif.", code="DOSSIER_ACTIF")
        if any(check["blocking"] for check in checks(ledger)):
            raise Refused(
                "Il manque le plan de comptes ou le premier exercice.", code="DOSSIER_INCOMPLET"
            )
        # Verrouillée : la monnaie ne change pas pendant qu'on la fige.
        entity = LegalEntity.objects.select_for_update().get(pk=ledger.legal_entity_id)
        ledger.currency = entity.accounting_currency
        ledger.status = Status.ACTIVE
        ledger.activated_at = timezone.now()
        ledger.activated_by_id = current().user_id
        ledger.version += 1
        ledger.save()
        audit.record("ledger.activate", ledger, after={"currency": ledger.currency})
        periods.open_due(ledger)
        common.changed()
        organisation_id = str(ledger.organisation_id)
        transaction.on_commit(lambda: _catch_up(organisation_id))
    return ledger


def _catch_up(organisation_id) -> None:
    """Les pièces déjà émises depuis le début de l'exercice tenu ici, hors de la requête."""
    from ..tasks import catch_up_documents

    catch_up_documents.delay(organisation_id=organisation_id)


def guard(entity, changes) -> None:
    """Le CORE demande avant de modifier une entité : son dossier en dépend."""
    start = {"fiscal_year_start_month", "fiscal_year_start_day"} & set(changes)
    money = changes.get("accounting_currency", entity.accounting_currency)
    if not start and money == entity.accounting_currency:
        return
    ledger = Ledger.objects.filter(legal_entity=entity).first()
    if ledger is None:
        return
    if any(changes[name] != 1 for name in start):
        raise Refused(
            "Un dossier comptable OHADA est ouvert : l'exercice commence le 1er janvier.",
            code="DEBUT_EXERCICE",
        )
    if ledger.status == Status.ACTIVE and money != ledger.currency:
        raise Refused(
            "La monnaie légale ne change plus : le dossier comptable est actif.",
            code="MONNAIE_FIGEE",
        )

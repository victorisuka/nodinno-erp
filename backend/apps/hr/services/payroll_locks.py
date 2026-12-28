"""Ce qu'une période de paie en contrôle ou clôturée interdit (7.2, 11.2 et 11.3)."""

from apps.core.errors_identity import Refused

from ..models import PayrollPeriod

CLOSE = "payroll_period.close"
Status = PayrollPeriod.Status
FINAL = (Status.CLOSED, Status.EXPORTED)


def _across(entity_id, first, last):
    return PayrollPeriod.objects.filter(
        legal_entity=entity_id, starts_on__lte=last, ends_on__gte=first
    )


def guard(rights, establishment_id, entity_id, first, last=None) -> None:
    """En contrôle, seul le responsable RH écrit encore ; après la clôture aussi, et son écriture
    passe en régularisation. Sans verrou : ce qui s'écrit pendant une clôture est relu à la
    suivante (`payroll.MARGIN`)."""
    states = {row.status for row in _across(entity_id, first, last or first)} - {Status.OPEN}
    if not states or rights.has(CLOSE, establishment_id):
        return
    if states & set(FINAL):
        raise Refused(
            "Cette période de paie est clôturée : le service RH enregistre la correction, qui "
            "passe dans la période suivante.",
            code="PERIODE_CLOTUREE",
        )
    raise Refused(
        "Cette période de paie est en contrôle : adressez-vous au service RH.",
        code="PERIODE_EN_CONTROLE",
    )


def closed(entity_id, first, last=None) -> bool:
    return _across(entity_id, first, last or first).filter(status__in=FINAL).exists()


def refuse_closed(entity_id, day) -> None:
    """RG-CTR-03 : un avenant ne prend pas effet dans une période déjà transmise."""
    rows = PayrollPeriod.objects.filter(legal_entity=entity_id, status__in=FINAL)
    if rows.filter(ends_on__gte=day).exists():
        raise Refused(
            "Cette date tombe dans une période de paie clôturée : choisissez une date d'effet "
            "suivante, et saisissez la différence comme élément de paie.",
            code="PERIODE_CLOTUREE",
        )

"""Textes d'accord : rédigés et validés par l'organisation, publiés, puis figés (5.1, RG-ACC-06).

Le module n'en fournit aucun : tant qu'un usage n'a pas de texte publié pour la société de
l'hôtel, aucun accord ne se recueille.
"""

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, LegalEntity
from apps.core.services import audit, events
from apps.core.services.legal_entities import VersionConflict
from apps.socle.services import languages

from ..models import ConsentText, TextSender

STATES = ["brouillon", "presente", "remplace", "retire"]


def changed() -> None:
    events.emit("crm.changed")


def entities(rights) -> list[LegalEntity]:
    """Sociétés que la personne peut citer : elle y règle le CRM d'au moins un établissement."""
    allowed = {
        entity
        for pk, entity in Establishment.objects.values_list("pk", "legal_entity_id")
        if rights.has("crm_config.manage", pk)
    }
    rows = LegalEntity.objects.filter(pk__in=allowed, status=LegalEntity.Status.ACTIVE)
    return list(rows.order_by("legal_name"))


def _senders(text, legal_entity_ids, rights) -> None:
    allowed = {row.pk for row in entities(rights)}
    wanted = set(legal_entity_ids)
    kept = set(text.senders.values_list("legal_entity_id", flat=True))
    if not wanted:
        raise Refused("Choisissez au moins une société.", code="SOCIETE_OBLIGATOIRE")
    if (wanted ^ kept) - allowed:
        raise Refused("Vous ne réglez pas le CRM de cette société.", code="SOCIETE_INTERDITE")
    text.senders.exclude(legal_entity_id__in=wanted).delete()
    for pk in wanted - kept:
        TextSender.objects.create(text=text, legal_entity_id=pk)


def _body(value) -> str:
    value = (value or "").strip()
    if not value:
        raise Refused("Le texte est obligatoire.", code="TEXTE_OBLIGATOIRE")
    return value


def _snapshot(text) -> dict:
    return {
        "purpose": text.purpose,
        "language": text.language,
        "version": text.version,
        "body": text.body,
        "senders": sorted(str(s.legal_entity_id) for s in text.senders.all()),
    }


def create(rights, *, purpose, language, body, legal_entity_ids) -> ConsentText:
    with transaction.atomic():
        text = ConsentText.objects.create(purpose=purpose, language=language, body=_body(body))
        _senders(text, legal_entity_ids, rights)
        audit.record("consent_text.create", text, after=_snapshot(text))
        changed()
    return text


def _locked(pk, expected) -> ConsentText:
    text = ConsentText.objects.select_for_update().get(pk=pk)
    if text.revision != expected:
        raise VersionConflict
    return text


def _draft(pk, expected) -> ConsentText:
    text = _locked(pk, expected)
    if text.published_at:
        raise Refused(
            "Un texte publié ne change plus : écrivez-en un nouveau.", code="TEXTE_PUBLIE"
        )
    return text


def update(rights, pk, *, expected_revision, body, legal_entity_ids) -> ConsentText:
    with transaction.atomic():
        text = _draft(pk, expected_revision)
        before = _snapshot(text)
        text.body = _body(body)
        text.revision += 1
        text.save()
        _senders(text, legal_entity_ids, rights)
        audit.record("consent_text.edit", text, before=before, after=_snapshot(text))
        changed()
    return text


def _permitted(rights, text) -> None:
    """Publier ou retirer engage toutes les sociétés citées."""
    allowed = {row.pk for row in entities(rights)}
    if set(text.senders.values_list("legal_entity_id", flat=True)) - allowed:
        raise Refused("Vous ne réglez pas le CRM de cette société.", code="SOCIETE_INTERDITE")


def remove(rights, pk, *, expected_revision) -> None:
    with transaction.atomic():
        text = _draft(pk, expected_revision)
        _permitted(rights, text)
        audit.record("consent_text.delete", text, before=_snapshot(text))
        text.delete()
        changed()


def publish(rights, pk, *, expected_revision, user_id) -> ConsentText:
    """La version suivante devient le texte présenté ; les accords passés gardent la leur."""
    with transaction.atomic():
        text = _draft(pk, expected_revision)
        _permitted(rights, text)
        same = ConsentText.objects.filter(purpose=text.purpose, language=text.language)
        list(same.select_for_update().values_list("pk", flat=True))
        text.version = (same.aggregate(last=Max("version"))["last"] or 0) + 1
        text.published_at, text.published_by_id = timezone.now(), user_id
        text.revision += 1
        text.save()
        audit.record("consent_text.publish", text, after=_snapshot(text))
        changed()
    return text


def withdraw(rights, pk, *, expected_revision) -> ConsentText:
    """Ce texte ne se présente plus. Le précédent ne revient pas : il faut en publier un autre."""
    with transaction.atomic():
        text = _locked(pk, expected_revision)
        if not text.published_at or text.withdrawn_at:
            raise Refused("Ce texte n'est pas présenté.", code="TEXTE_NON_PUBLIE")
        _permitted(rights, text)
        text.withdrawn_at = timezone.now()
        text.revision += 1
        text.save()
        audit.record("consent_text.withdraw", text, after={"version": text.version})
        changed()
    return text


def presented(legal_entity_id) -> dict:
    """{(usage, langue): texte présenté} pour cette société : le dernier publié, sauf retiré."""
    rows = (
        ConsentText.objects.filter(
            published_at__isnull=False, senders__legal_entity_id=legal_entity_id
        )
        .prefetch_related("senders")
        .order_by("version")
    )
    latest = {(row.purpose, row.language): row for row in rows}
    return {key: row for key, row in latest.items() if row.withdrawn_at is None}


def for_client(legal_entity_id, language, fallback) -> dict:
    """{usage: texte} dans la langue du client ; à défaut, dans celle de l'établissement."""
    shown = presented(legal_entity_id)
    found = {}
    for wanted in (languages.code(fallback), language):
        found.update({purpose: row for (purpose, code), row in shown.items() if code == wanted})
    return found

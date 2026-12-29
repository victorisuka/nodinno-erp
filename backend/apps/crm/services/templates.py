"""Modèles de messages : un brouillon, puis des versions publiées qui ne changent plus (7.4)."""

from django.db import transaction
from django.db.models import Max

from apps.core.errors_identity import Refused
from apps.core.models import StoredFile
from apps.core.services import audit, events, files, images
from apps.core.services.legal_entities import VersionConflict

from ..models import MailImage, MailTemplate, MailTemplateVersion
from . import letters

MANAGE = "campaign_template.manage"
Status = MailTemplate.Status
WIDTH = (1200, 1600)
MAX_IMAGE = 300 * 1024


def _named(name, *, but=None) -> str:
    name = " ".join(name.split())
    if not name:
        raise Refused("Donnez un nom au modèle.", code="NOM_OBLIGATOIRE")
    twins = MailTemplate.objects.filter(name__iexact=name, status=Status.ACTIVE)
    if twins.exclude(pk=but).exists():
        raise Refused("Un modèle porte déjà ce nom.", code="NOM_EXISTANT")
    return name


def _changed(row, action, **after) -> None:
    audit.record(f"campaign_template.{action}", row, after=after)
    events.emit("crm.changed")


def _open(pk, version) -> MailTemplate:
    row = MailTemplate.objects.select_for_update().get(pk=pk)
    if row.status != Status.ACTIVE:
        raise Refused("Un modèle archivé ne change plus.", code="MODELE_ARCHIVE")
    if row.version != version:
        raise VersionConflict
    return row


def create(*, name, purpose, contents, channel="email") -> MailTemplate:
    with transaction.atomic():
        row = MailTemplate.objects.create(
            name=_named(name), purpose=purpose, channel=channel, draft=letters.kept(contents)
        )
        _changed(row, "create", name=row.name, purpose=purpose)
    return row


def update(pk, *, version, name, contents) -> MailTemplate:
    with transaction.atomic():
        row = _open(pk, version)
        row.name, row.draft = _named(name, but=pk), letters.kept(contents)
        row.version += 1
        row.save()
        _changed(row, "edit", name=row.name)
    return row


def publish(pk, *, version, user_id) -> MailTemplate:
    """Une campagne part toujours d'un texte publié et relu par les contrôles."""
    with transaction.atomic():
        row = _open(pk, version)
        contents = letters.checked(row.draft, row.channel)
        last = row.versions.aggregate(n=Max("number"))["n"] or 0
        MailTemplateVersion.objects.create(
            template=row, number=last + 1, contents=contents, author_id=user_id
        )
        row.version += 1
        row.save()
        _changed(row, "publish", name=row.name, number=last + 1)
    return row


def archive(pk, *, version) -> MailTemplate:
    with transaction.atomic():
        row = _open(pk, version)
        row.status = Status.ARCHIVED
        row.version += 1
        row.save()
        _changed(row, "archive", name=row.name)
    return row


def latest(row) -> MailTemplateVersion | None:
    return row.versions.order_by("-number").first()


def add_image(content, *, name) -> MailImage:
    """Redessinée et allégée ; trop lourde, elle est refusée (7.4)."""
    body = images.clean(content, size=WIDTH, kind="JPEG")
    if len(body) > MAX_IMAGE:
        raise Refused(
            f"Cette image est trop lourde : {MAX_IMAGE // 1024} Ko au plus une fois allégée.",
            code="IMAGE_TROP_LOURDE",
        )
    with transaction.atomic():
        stored: StoredFile = files.store(body, name="image.jpg", content_type="image/jpeg")
        return MailImage.objects.create(file=stored, name=name[:100], size=len(body))

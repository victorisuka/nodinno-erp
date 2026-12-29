"""Questionnaires : composer, répondre sans compte, lire les résultats (9.1, 9.2).

Une réponse vient d'un lien personnel, valable trente jours et une seule fois, ou du QR code affiché
dans l'établissement : sans envoi, donc sans accord préalable, et anonyme si le client le veut.
"""

import datetime

from django.conf import settings
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.db.models.functions import TruncMonth
from django.utils import timezone

from apps.core.context import lookup, tenant_context
from apps.core.errors_identity import InvalidLink, Refused
from apps.core.models import Organisation
from apps.core.services import audit, events, notifications
from apps.core.services.legal_entities import VersionConflict
from apps.core.services.tokens import digest, new_token
from apps.socle.services import languages

from .. import pdf
from ..models import Campaign, Complaint, Message, Review, Survey, SurveyInvitation, SurveyResponse
from . import complaints, letters, links

VIEW, MANAGE = "guest_review.view", "guest_review.manage"
Status = Survey.Status
LIFE = datetime.timedelta(days=30)
THEMES = 3
LOW = 6  # Une note de 0 à 6 avec un commentaire se propose comme réclamation (9.4).
HIGH = 9
WEAK = 30  # Sous trente réponses, « échantillon faible ».


def _changed(row, action, **after) -> None:
    audit.record(f"survey.{action}", row, after={"name": row.name, **after})
    events.emit("crm.changed")


def _values(data) -> dict:
    name = " ".join(data["name"].split())
    if not name:
        raise Refused("Donnez un nom au questionnaire.", code="NOM_OBLIGATOIRE")
    url = data.get("review_url", "").strip()
    if url and not letters.link_ok(url):
        raise Refused(
            "Un lien commence par https:// et mène à un site public.", code="LIEN_INVALIDE"
        )
    themes = [{code: t.get(code, "").strip() for code in ("fr", "en")} for t in data["themes"]]
    return {"name": name, "review_url": url, "themes": themes}


def create(establishment_id, data) -> Survey:
    token, token_hash = new_token()
    with transaction.atomic():
        row = Survey.objects.create(
            establishment_id=establishment_id,
            variant=data["variant"],
            token=token,
            token_hash=token_hash,
            **_values(data),
        )
        _changed(row, "create", variant=row.variant)
    return row


def _locked(pk, version) -> Survey:
    row = Survey.objects.select_for_update().get(pk=pk)
    if row.version != version:
        raise VersionConflict
    return row


def update(pk, *, version, data) -> Survey:
    """Actif, seuls son nom et le lien d'avis changent encore."""
    with transaction.atomic():
        row, values = _locked(pk, version), _values(data)
        if row.status == Status.ARCHIVED or (
            row.status == Status.ACTIVE and values["themes"] != row.themes
        ):
            raise Refused(
                "Ce questionnaire a servi : ses questions ne changent plus. Copiez-le.",
                code="QUESTIONNAIRE_FIGE",
            )
        for field, value in values.items():
            setattr(row, field, value)
        row.version += 1
        row.save()
        _changed(row, "edit")
    return row


def copy(pk) -> Survey:
    row = Survey.objects.get(pk=pk)
    return create(
        row.establishment_id,
        {
            "name": row.name,
            "variant": row.variant,
            "themes": row.themes,
            "review_url": row.review_url,
        },
    )


def activate(pk, *, version) -> Survey:
    with transaction.atomic():
        row = _locked(pk, version)
        if row.status != Status.DRAFT:
            raise Refused("Ce questionnaire a déjà servi.", code="QUESTIONNAIRE_FIGE")
        language = languages.code(row.establishment.language)
        if len(row.themes) != THEMES or not all(theme[language] for theme in row.themes):
            raise Refused(
                "Écrivez les trois thèmes dans la langue de l'établissement.",
                code="THEMES_OBLIGATOIRES",
            )
        row.status = Status.ACTIVE
        row.version += 1
        row.save()
        _changed(row, "activate")
    return row


def archive(pk, *, version) -> Survey:
    """Son QR code se ferme. Les liens déjà envoyés restent bons jusqu'à leur terme."""
    with transaction.atomic():
        row = _locked(pk, version)
        if Campaign.objects.filter(survey=row, status__in=Campaign.LIVE).exists():
            raise Refused(
                "Un message automatique utilise ce questionnaire. Arrêtez-le d'abord.",
                code="QUESTIONNAIRE_UTILISE",
            )
        if row.status == Status.DRAFT:
            _changed(row, "delete")
            row.delete()
            return None
        row.status = Status.ARCHIVED
        row.version += 1
        row.save()
        _changed(row, "archive")
    return row


def address(token, language) -> str:
    suffix = "?lang=en" if language == languages.ENGLISH else ""
    return f"{settings.FRONTEND_URL}/questionnaire/{token}{suffix}"


def invite(message, survey, language) -> str:
    """L'adresse personnelle ; un nouvel essai d'envoi remplace le lien, jamais reçu."""
    token, token_hash = new_token()
    SurveyInvitation.objects.update_or_create(
        message=message,
        defaults={
            "survey": survey,
            "customer_id": message.customer_id,
            "token_hash": token_hash,
            "expires_at": timezone.now() + LIFE,
        },
    )
    return address(token, language)


# Côté client, sans session.


def _find(token) -> tuple:
    """(organisation, invitation, questionnaire) : l'un des deux derniers est vide."""
    token_hash = digest(token)
    with lookup("token", token_hash):
        invitation = SurveyInvitation.unscoped.filter(token_hash=token_hash).first()
        survey = Survey.unscoped.filter(token_hash=token_hash).first()
    found = invitation or survey
    if found is None or (invitation and invitation.expires_at <= timezone.now()):
        raise InvalidLink
    return found.organisation_id, invitation, survey


def _open(organisation_id, invitation, survey) -> Survey:
    if Organisation.objects.get(pk=organisation_id).status not in links.RUNNING:
        raise InvalidLink
    pk = invitation.survey_id if invitation else survey.pk
    row = Survey.objects.select_related("establishment").get(pk=pk)
    if not invitation and row.status != Status.ACTIVE:
        raise InvalidLink
    if not links.serving(row.establishment):
        raise InvalidLink
    return row


def labels(survey, language) -> list[str]:
    fallback = languages.code(survey.establishment.language)
    return [theme.get(language) or theme[fallback] for theme in survey.themes]


def public_view(token, language) -> dict:
    organisation_id, invitation, survey = _find(token)
    with tenant_context(organisation_id=organisation_id):
        row = _open(organisation_id, invitation, survey)
        if invitation and invitation.opened_at is None:
            SurveyInvitation.objects.filter(pk=invitation.pk, opened_at=None).update(
                opened_at=timezone.now()
            )
        return {
            "hotel": row.establishment.name,
            "variant": row.variant,
            "themes": labels(row, language),
            "personal": invitation is not None,
            "answered": bool(invitation and invitation.answered_at),
        }


def answer(token, *, score, notes, comment="", signature="", language) -> dict:
    """Garde la réponse. L'invitation à publier est la même pour tous, quelle que soit la note."""
    organisation_id, invitation, survey = _find(token)
    with tenant_context(organisation_id=organisation_id), transaction.atomic():
        row = _open(organisation_id, invitation, survey)
        if invitation:
            invitation = SurveyInvitation.objects.select_for_update().get(pk=invitation.pk)
            if invitation.answered_at:
                raise Refused("Vous avez déjà répondu. Merci !", code="DEJA_REPONDU")
            invitation.answered_at = timezone.now()
            invitation.save(update_fields=["answered_at", "updated_at"])
        first, second, third = notes
        found = SurveyResponse.objects.create(
            survey=row,
            invitation=invitation,
            customer_id=invitation.customer_id if invitation else None,
            score=score,
            first=first,
            second=second,
            third=third,
            comment=comment.strip(),
            signature="" if invitation else signature.strip(),
            language=language,
        )
        if to_propose(found):
            notifications.notify_holders(MANAGE, row.establishment_id, "review.low", score=score)
        events.emit("crm.changed")
        return {"review_url": row.review_url}


# Lire.


def to_propose(row) -> bool:
    return row.score <= LOW and bool(row.comment) and row.complaint_id is None


def listing(establishment_id, *, survey_id=None, low=False):
    rows = SurveyResponse.objects.filter(survey__establishment=establishment_id)
    if survey_id:
        rows = rows.filter(survey=survey_id)
    if low:
        rows = rows.filter(score__lte=LOW)
    return rows.select_related("survey__establishment", "customer", "complaint").order_by(
        "-created_at", "-pk"
    )


SCORES = {
    "count": Count("pk"),
    "promoters": Count("pk", filter=Q(score__gte=HIGH)),
    "detractors": Count("pk", filter=Q(score__lte=LOW)),
}


def nps(found) -> int | None:
    """% de 9 et 10 moins % de 0 à 6, arrondi une seule fois."""
    if not found["count"]:
        return None
    return round(100 * (found["promoters"] - found["detractors"]) / found["count"])


def results(survey, *, months) -> dict:
    """Mesures (9.2) : une réponse masquée reste comptée (RG-AVI-01)."""
    since = timezone.now() - datetime.timedelta(days=30 * months)
    rows = survey.responses.filter(created_at__gte=since)
    found = rows.aggregate(
        **SCORES,
        **{f"avg_{name}": Avg(name) for name in ("first", "second", "third")},
        **{f"n_{name}": Count(name) for name in ("first", "second", "third")},
    )
    sent = Message.objects.filter(
        campaign__survey=survey,
        sent_at__gte=since,
        status__in=[Message.Status.SENT, Message.Status.DELIVERED],
    )
    delivered = sent.count()
    # Les réponses à ces envois-là : le QR code n'entre pas dans un taux de réponse.
    answered = SurveyInvitation.objects.filter(message__in=sent, answered_at__isnull=False).count()
    by_month = (
        rows.annotate(month=TruncMonth("created_at")).values("month").annotate(**SCORES)
    ).order_by("month")
    average = {name: found[f"avg_{name}"] for name in ("first", "second", "third")}
    return {
        "count": found["count"],
        "weak": found["count"] < WEAK,
        "score": nps(found),
        "promoters": found["promoters"],
        "detractors": found["detractors"],
        "delivered": delivered,
        "answered": answered,
        "themes": [
            {
                "label": label,
                "average": round(average[name], 1) if average[name] is not None else None,
                "count": found[f"n_{name}"],
            }
            for label, name in zip(
                labels(survey, languages.code(survey.establishment.language)),
                ("first", "second", "third"),
                strict=True,
            )
        ],
        "months": [
            {"month": row["month"].date(), "count": row["count"], "score": nps(row)}
            for row in by_month
        ],
    }


def lately(establishment_id, *, since) -> dict:
    """Pour le tableau de bord : le score du moment, et ce qui attend quelqu'un."""
    rows = SurveyResponse.objects.filter(survey__establishment=establishment_id)
    found = rows.filter(created_at__gte=since).aggregate(**SCORES)
    low = rows.filter(score__lte=LOW, complaint=None, hidden_at=None).exclude(comment="")
    public = Review.objects.filter(establishment=establishment_id, answer="", hidden_at=None)
    return {
        "count": found["count"],
        "weak": found["count"] < WEAK,
        "score": nps(found),
        "to_read": low.filter(created_at__gte=since).count(),
        "to_answer": public.count(),
    }


def poster(pk) -> tuple[str, bytes]:
    row = Survey.objects.select_related("establishment").get(pk=pk)
    if row.status != Status.ACTIVE:
        raise Refused("Activez d'abord ce questionnaire.", code="QUESTIONNAIRE_INACTIF")
    codes = [code for code in ("fr", "en") if all(theme[code] for theme in row.themes)]
    made = pdf.render_poster(
        row.establishment.name, row.name, [(code, address(row.token, code)) for code in codes]
    )
    return "questionnaire.pdf", made


def usable(establishment_id) -> list:
    rows = Survey.objects.filter(establishment=establishment_id, status=Status.ACTIVE)
    return list(rows.order_by("name"))


# Agir : la même chose pour une réponse et pour un avis public.


def hide(model, pk, *, reason):
    """Un propos injurieux quitte les écrans ; la note reste comptée (RG-AVI-01)."""
    from apps.core.context import current

    reason = reason.strip()
    if not reason:
        raise Refused("Donnez le motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        row = model.objects.select_for_update().get(pk=pk)
        if row.hidden_at:
            raise Refused("Cet avis est déjà masqué.", code="AVIS_MASQUE")
        row.hidden_at, row.hidden_by_id = timezone.now(), current().user_id
        row.hidden_reason = reason
        row.save()
        audit.record("guest_review.hide", row, after={"reason": reason})
        events.emit("crm.changed")
    return row


def complain(model, pk, *, establishment_id, origin, body, place, who) -> Complaint:
    """Le responsable confirme : l'avis devient un dossier (9.4). Un seul par avis."""
    with transaction.atomic():
        row = model.objects.select_for_update().get(pk=pk)
        if row.complaint_id:
            raise Refused("Une réclamation est déjà ouverte.", code="RECLAMATION_EXISTANTE")
        found = complaints.create(
            establishment_id,
            description=body[:1000],
            place=place,
            customer_id=row.customer_id,
            contact_name="" if row.customer_id else who[:100],
            origin=origin,
            present=False,
            source_module="crm",
            source_ref=str(row.pk),
        )
        row.complaint = found
        row.save(update_fields=["complaint", "updated_at"])
    return found


# Vie de la fiche client.


def merged(keep, drop) -> None:
    for model in (SurveyInvitation, SurveyResponse):
        model.objects.filter(customer=drop).update(customer=keep)


def anonymised(customer) -> None:
    """La note reste au bilan ; ce qui pourrait la nommer s'efface."""
    SurveyInvitation.objects.filter(customer=customer).update(customer=None)
    SurveyResponse.objects.filter(customer=customer).update(customer=None, comment="", signature="")

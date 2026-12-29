"""Réclamations : ouvrir, confier, répondre, résoudre (spécifications du CRM, 9.4 à 9.7).

Chaque dossier a une échéance, puis un responsable. Sans prise en charge à temps, il monte à la
direction. Les messages et le journal d'audit portent des numéros, jamais le texte du client.
"""

import re
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Case, F, Q, When
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, User
from apps.core.services import (
    approvals,
    audit,
    domain_events,
    events,
    files,
    mail,
    modules,
    notifications,
    parameters,
    sequences,
    uploads,
)
from apps.core.services.legal_entities import VersionConflict
from apps.pms.services import history as hotel
from apps.socle.services import customers, languages, money

from ..models import Complaint, ComplaintGesture, ComplaintPhoto, ComplaintStep

VIEW, CREATE, HANDLE, CLOSE, DIRECT = (
    f"complaint.{action}" for action in ("view", "create", "handle", "close", "direct")
)
APPROVE = "complaint_gesture.approve"
SEQUENCE = KIND = "complaint"
APPROVAL = "complaint_gesture"
THRESHOLD = "crm.gesture_approval_from"
MAX_PHOTOS = 5
SILENCE = timedelta(days=7)  # RG-REC-03.
MORNING = range(6, 12)
CHANNELS = ["de_vive_voix", "telephone", "email", "courrier"]
SOURCES = ["pms", "pos", "events"]
Status, Priority, Step = Complaint.Status, Complaint.Priority, ComplaintStep.Kind
Gesture = ComplaintGesture.Status


# Délais (9.5).


def working_days(start, count):
    """Même heure, `count` jours ouvrés plus tard ; samedi et dimanche ne comptent pas."""
    while count:
        start += timedelta(days=1)
        count -= start.weekday() < 5
    return start


def limits(establishment_id, priority, since) -> dict:
    """Prise en charge et réponse attendues avant."""

    def value(what):
        return parameters.get(f"crm.complaint_{priority}_{what}", establishment_id)

    if priority == Priority.LOW:
        zone = ZoneInfo(
            Establishment.objects.values_list("timezone", flat=True).get(pk=establishment_id)
        )
        local = since.astimezone(zone)
        return {
            "accept_due_at": working_days(local, value("accept_days")),
            "reply_due_at": working_days(local, value("reply_days")),
        }
    return {
        "accept_due_at": since + timedelta(minutes=value("accept_minutes")),
        "reply_due_at": since + timedelta(hours=value("reply_hours")),
    }


def proposed(*, present, danger=False, blocking=False, reserved=False) -> str:
    if danger or reserved:
        return Priority.CRITICAL
    if not present:
        return Priority.LOW
    return Priority.HIGH if blocking else Priority.NORMAL


# Lire.


def readable(rights, user_id, establishment_id):
    """Qui traite voit tout ; les autres, ce qu'ils ont ouvert. La personne mise en cause ne voit
    pas le dossier qui la concerne (RG-REC-04)."""
    rows = Complaint.objects.filter(establishment_id=establishment_id).exclude(implicated=user_id)
    if not rights.has(HANDLE, establishment_id):
        rows = rows.filter(opened_by=user_id)
    return rows


def due_at(row):
    """L'échéance qui court ; aucune une fois la réponse donnée."""
    if row.status == Status.OPEN:
        return row.accept_due_at
    return row.reply_due_at if row.status == Status.TAKEN else None


NEXT_DUE = Case(
    When(status=Status.OPEN, then=F("accept_due_at")),
    When(status=Status.TAKEN, then=F("reply_due_at")),
)


def late(rows, now=None):
    return rows.annotate(due=NEXT_DUE).filter(due__lt=now or timezone.now())


def listing(rows, *, state="live", mine=False, customer_id=None, search="", user_id=None):
    if state == "live":
        rows = rows.filter(status__in=Complaint.LIVE)
    elif state == "late":
        rows = late(rows)
    elif state:
        rows = rows.exclude(status__in=Complaint.LIVE)
    if mine:
        rows = rows.filter(owner=user_id)
    if customer_id:
        rows = rows.filter(customer=customers.resolve(customer_id))
    if search.strip():
        rows = rows.filter(
            Q(number__icontains=search.strip())
            | Q(place__icontains=search.strip())
            | Q(contact_name__icontains=search.strip())
            | Q(customer__in=customers.search(search, include_archived=True))
        )
    return (
        rows.annotate(due=NEXT_DUE)
        .select_related("customer", "owner")
        .order_by(F("due").asc(nulls_last=True), "-created_at", "pk")
    )


def pending(establishment_id) -> list[str]:
    found = Complaint.objects.filter(
        establishment_id=establishment_id, status__in=Complaint.LIVE
    ).count()
    return [f"{found} réclamation(s) en cours"] if found else []


def open_for(customer, establishment_id):
    """La plus ancienne encore ouverte, pour l'accueil (11.3)."""
    return (
        Complaint.objects.filter(
            customer=customer, establishment_id=establishment_id, status__in=Complaint.LIVE
        )
        .order_by("created_at")
        .first()
    )


# Écrire.


def _needed(value, message, code="TEXTE_OBLIGATOIRE") -> str:
    value = (value or "").strip()
    if not value:
        raise Refused(message, code=code)
    return value


def _step(row, kind, body="", detail="", author=True) -> None:
    ComplaintStep.objects.create(
        complaint=row,
        kind=kind,
        body=body,
        detail=detail,
        author_id=current().user_id if author else None,
    )


def _saved(row, action, **after) -> None:
    row.version += 1
    row.save()
    audit.record(f"complaint.{action}", row, after={"number": row.number, **after})
    events.emit("crm.changed")


def _tell(row, permissions, kind, users=()) -> None:
    """Jamais la personne mise en cause, ni celle qui vient d'agir."""
    skipped, told = {row.implicated_id, current().user_id}, set()
    for permission in permissions:
        for member in notifications.holders(permission, row.establishment_id):
            told.add((member.user_id, member.pk))
    if users:
        for member in notifications.holders(HANDLE, row.establishment_id):
            if member.user_id in users:
                told.add((member.user_id, member.pk))
    for user_id, membership_id in told:
        if user_id not in skipped:
            notifications.notify(membership_id, f"complaint.{kind}", number=row.number)


def _publish(row, what) -> None:
    domain_events.publish(
        f"crm.complaint_{what}",
        {
            "complaint_id": str(row.pk),
            "number": row.number,
            "establishment_id": str(row.establishment_id),
            "priority": row.priority,
            "source_module": row.source_module,
            "source_ref": row.source_ref,
        },
        producer="crm",
    )


def _who(customer_id, contact_name) -> dict:
    customer = customers.resolve(customer_id) if customer_id else None
    if customer is not None and customer.walk_in_establishment_id:
        customer = None  # Le client de passage n'est personne.
    name = (contact_name or "").strip()
    if customer is None and not name:
        raise Refused(
            "Dites de qui il s'agit : sa fiche, ou son nom et sa chambre.", code="CLIENT_A_PRECISER"
        )
    return {"customer": customer, "contact_name": "" if customer else name}


def create(
    establishment_id,
    *,
    description,
    place,
    customer_id=None,
    contact_name="",
    origin=Complaint.Origin.SPOKEN,
    category="",
    present=True,
    danger=False,
    blocking=False,
    reserved=False,
    source_module="",
    source_ref="",
) -> Complaint:
    now = timezone.now()
    priority = proposed(present=present, danger=danger, blocking=blocking, reserved=reserved)
    with transaction.atomic():
        row = Complaint.objects.create(
            establishment_id=establishment_id,
            description=_needed(description, "Dites ce qui ne va pas."),
            place=_needed(place, "Dites où cela s'est passé."),
            **_who(customer_id, contact_name),
            number=sequences.take(establishment_id, SEQUENCE)[0],
            origin=origin,
            category=category,
            present=present,
            reserved=reserved,
            priority=priority,
            opened_by_id=current().user_id,
            clock_at=now,
            **limits(establishment_id, priority, now),
            source_module=source_module,
            source_ref=source_ref,
        )
        _step(row, Step.OPENED, detail=priority)
        audit.record("complaint.create", row, after={"number": row.number, "priority": priority})
        events.emit("crm.changed")
        critical = priority == Priority.CRITICAL
        _tell(row, [HANDLE, DIRECT] if critical else [HANDLE], "critical" if critical else "opened")
        _publish(row, "opened")
    return row


def _held(pk, version, *, among=Complaint.LIVE) -> Complaint:
    """Le dossier verrouillé, si l'écran était à jour et si la personne peut le traiter."""
    row = Complaint.objects.select_for_update().get(pk=pk)
    if row.implicated_id is not None and row.implicated_id == current().user_id:
        raise Refused("Ce dossier vous met en cause.", code="PERSONNE_MISE_EN_CAUSE")
    if version is not None and row.version != version:
        raise VersionConflict
    if row.status not in among:
        raise Refused("Ce dossier n'est plus à ce stade.", code="RECLAMATION_CLOSE")
    return row


def _owned(row) -> None:
    if row.owner_id is None:
        raise Refused("Prenez d'abord le dossier en charge.", code="RECLAMATION_SANS_RESPONSABLE")


def assign(pk, *, version, owner_id=None) -> Complaint:
    """Se charger du dossier, ou le confier à une personne qui traite les réclamations."""
    with transaction.atomic():
        row = _held(pk, version)
        owner_id = owner_id or current().user_id
        able = {m.user_id for m in notifications.holders(HANDLE, row.establishment_id)}
        if owner_id not in able or owner_id == row.implicated_id:
            raise Refused(
                "Cette personne ne peut pas traiter ce dossier.", code="RESPONSABLE_REFUSE"
            )
        if owner_id == row.owner_id:
            raise Refused("Cette personne a déjà le dossier.", code="DEJA_RESPONSABLE")
        row.owner_id = owner_id
        if row.status == Status.OPEN:
            row.status, row.taken_at = Status.TAKEN, timezone.now()
        _saved(row, "assign", owner=str(owner_id))
        _step(row, Step.TAKEN)
        _tell(row, (), "assigned", users=[owner_id])
    return row


def edit(
    pk,
    *,
    version,
    category,
    priority,
    place,
    reserved,
    customer_id=None,
    contact_name="",
    implicated_id=None,
    directs=False,
) -> Complaint:
    """Complète le dossier. La parole du client, elle, ne se réécrit pas."""
    with transaction.atomic():
        row = _held(pk, version)
        if row.reserved and not reserved and not directs:
            raise Refused(
                "Seule la direction lève la réserve sur ce dossier.", code="REPONSE_RESERVEE"
            )
        if reserved and not row.reserved:
            priority = Priority.CRITICAL
        elif reserved and priority != Priority.CRITICAL:
            raise Refused("Un dossier réservé reste critique.", code="PRIORITE_IMPOSEE")
        if implicated_id and implicated_id == row.owner_id:
            raise Refused(
                "Cette personne a le dossier : confiez-le d'abord à quelqu'un d'autre.",
                code="PERSONNE_MISE_EN_CAUSE",
            )
        if implicated_id and implicated_id != row.implicated_id:
            staff = {m.user_id for m in notifications.holders(CREATE, row.establishment_id)}
            if implicated_id not in staff:
                raise Refused("Cette personne n'a pas de compte ici.", code="PERSONNE_INCONNUE")
        rose = priority == Priority.CRITICAL and row.priority != Priority.CRITICAL
        if priority != row.priority:
            for field, value in limits(row.establishment_id, priority, row.clock_at).items():
                setattr(row, field, value)
            row.late_warned_at = row.late_escalated_at = None
        for field, value in _who(customer_id, contact_name).items():
            setattr(row, field, value)
        row.place = _needed(place, "Dites où cela s'est passé.")
        row.category, row.priority, row.reserved = category, priority, reserved
        row.implicated_id = implicated_id
        _saved(row, "edit", priority=priority, category=category, reserved=reserved)
        _step(row, Step.EDITED, detail=priority)
        if rose:
            _tell(row, [HANDLE, DIRECT], "critical")
    return row


def act(pk, *, version, body) -> Complaint:
    with transaction.atomic():
        row = _held(pk, version)
        _owned(row)
        _step(row, Step.ACTION, _needed(body, "Dites ce qui a été fait."))
        _saved(row, "action")
    return row


def _quotes(text, user) -> bool:
    """Le nom ou le prénom d'une personne, en mot entier."""
    words = [w for w in (user.first_name, user.last_name) if len(w.strip()) > 2]
    return any(re.search(rf"\b{re.escape(w.strip())}\b", text, re.IGNORECASE) for w in words)


def reply(pk, *, version, channel, body, directs=False) -> Complaint:
    """Réponse au client. Par e-mail, l'application l'envoie ; sinon, elle en garde la trace."""
    body = _needed(body, "Écrivez ce que vous répondez au client.")
    with transaction.atomic():
        row = _held(pk, version)
        _owned(row)
        if row.reserved and not directs:
            raise Refused("La direction répond elle-même à ce dossier.", code="REPONSE_RESERVEE")
        if row.implicated_id and _quotes(body, User.objects.get(pk=row.implicated_id)):
            raise Refused(
                "Ne citez pas le nom d'un employé dans la réponse au client.", code="EMPLOYE_CITE"
            )
        now = timezone.now()
        if row.in_time is None:
            row.in_time = now <= row.reply_due_at
        row.replied_at, row.status = now, Status.ANSWERED
        _saved(row, "reply", channel=channel)
        _step(row, Step.REPLY, body, channel)
        if channel == "email":
            _send(row, body)
    return row


def _send(row, body) -> None:
    email = customers.email_of(row.customer) if row.customer_id else ""
    if not email:
        raise Refused("Ce client n'a pas d'adresse e-mail.", code="CONTACT_INJOIGNABLE")
    house = row.establishment
    language = languages.of(row.customer, house)
    subject = languages.say(language, f"{house.name} : votre dossier", f"{house.name}: your case")
    mail.message(email, f"{subject} {row.number}", f"{body}\n\n{house.name}\n")


def resolve(pk, *, version, category, cause) -> Complaint:
    """RG-REC-02 : une cause, une action et une réponse."""
    with transaction.atomic():
        row = _held(pk, version)
        done = row.steps.filter(kind__in=[Step.ACTION, Step.GESTURE, Step.REPAIR]).exists()
        cause = (cause or "").strip()
        missing = [
            name
            for name, there in (
                ("la cause", cause and category),
                ("une action", done),
                ("la réponse au client", row.status == Status.ANSWERED),
            )
            if not there
        ]
        if missing:
            raise Refused(f"Il manque {', '.join(missing)}.", code="RECLAMATION_INCOMPLETE")
        if row.gestures.filter(status=Gesture.PENDING).exists():
            raise Refused("Un geste commercial attend un accord.", code="GESTE_EN_ATTENTE")
        row.category, row.cause = category, cause
        row.status, row.resolved_at = Status.RESOLVED, timezone.now()
        _saved(row, "resolve", category=category)
        _step(row, Step.RESOLVED, cause)
    return row


def _end(row, detail="", author=True) -> None:
    row.status, row.closed_at = Status.CLOSED, timezone.now()
    _saved(row, "close", detail=detail)
    _step(row, Step.CLOSED, detail=detail, author=author)
    _publish(row, "closed")


def close(pk, *, version) -> Complaint:
    with transaction.atomic():
        row = _held(pk, version, among=[Status.RESOLVED])
        _end(row)
    return row


def reopen(pk, *, version, reason) -> Complaint:
    """Le client réagit : même numéro, mêmes délais, repris depuis maintenant (RG-REC-03)."""
    reason = _needed(reason, "Dites ce que le client a répondu.")
    with transaction.atomic():
        row = _held(pk, version, among=[Status.ANSWERED, Status.RESOLVED, Status.CLOSED])
        if row.customer_id and customers.resolve(row.customer_id).status == "anonymise":
            raise Refused("Les données de ce client sont effacées.", code="CLIENT_INACTIF")
        able = {m.user_id for m in notifications.holders(HANDLE, row.establishment_id)}
        now = timezone.now()
        # Parti, l'ancien responsable ne reprend rien : le dossier en attend un autre.
        kept = row.owner_id in able
        row.status = Status.TAKEN if kept else Status.OPEN
        row.owner_id = row.owner_id if kept else None
        row.clock_at, row.reopened = now, row.reopened + 1
        for field, value in limits(row.establishment_id, row.priority, now).items():
            setattr(row, field, value)
        row.replied_at = row.resolved_at = row.closed_at = None
        row.escalated_at = row.late_warned_at = row.late_escalated_at = None
        _saved(row, "reopen")
        _step(row, Step.REOPENED, reason)
        _tell(row, [HANDLE], "reopened")
    return row


def _escalate(row, detail="", body="", author=True, kind="escalated") -> None:
    row.escalated_at = row.escalated_at or timezone.now()
    _saved(row, "escalate", detail=detail)
    _step(row, Step.ESCALATED, body, detail, author)
    _tell(row, [DIRECT] if author else [HANDLE, DIRECT], kind)
    _publish(row, "escalated")


def escalate(pk, *, version, reason) -> Complaint:
    reason = _needed(reason, "Dites pourquoi la direction doit s'en occuper.")
    with transaction.atomic():
        row = _held(pk, version)
        _escalate(row, body=reason)
    return row


def add_photo(pk, content) -> ComplaintPhoto:
    body, content_type, extension = uploads.checked(content)
    if content_type != "image/jpeg":
        raise Refused("Choisissez une photo (JPEG ou PNG).", code="FICHIER_INVALIDE")
    with transaction.atomic():
        row = _held(pk, None)
        if row.photos.count() >= MAX_PHOTOS:
            raise Refused(
                f"Un dossier porte au plus {MAX_PHOTOS} photos.", code="TROP_DE_DOCUMENTS"
            )
        stored = files.store(body, name=f"{row.number}.{extension}", content_type=content_type)
        photo = ComplaintPhoto.objects.create(
            complaint=row, file=stored, added_by_id=current().user_id
        )
        events.emit("crm.changed")
    return photo


# Gestes commerciaux (9.6) : le dossier les demande, un autre module les réalise.


def ask_gesture(pk, *, version, kind, amount, reason) -> Complaint:
    reason = _needed(reason, "Dites pourquoi ce geste.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        row = _held(pk, version)
        _owned(row)
        if row.gestures.filter(status=Gesture.PENDING).exists():
            raise Refused("Un autre geste attend déjà un accord.", code="GESTE_EN_ATTENTE")
        currency = approvals.currency_of(row.establishment_id)
        amount = money.quantize(Decimal(amount), currency)
        if amount <= 0:
            raise Refused("Donnez la valeur du geste.", code="MONTANT_INVALIDE")
        asks = amount > Decimal(parameters.get(THRESHOLD, row.establishment_id))
        ComplaintGesture.objects.create(
            complaint=row,
            kind=kind,
            amount=amount,
            currency=currency,
            reason=reason,
            status=Gesture.PENDING if asks else Gesture.GRANTED,
            requested_by_id=current().user_id,
        )
        _saved(row, "gesture", kind=kind, amount=str(amount), currency=currency)
        _step(row, Step.GESTURE, reason, Gesture.PENDING if asks else Gesture.GRANTED)
        if asks:
            approvals.submit(
                APPROVAL,
                establishment_id=row.establishment_id,
                object_id=row.pk,
                reference=row.number,
                amount=amount,
                currency=currency,
                # La personne mise en cause n'accorde rien non plus (RG-REC-04).
                authors=[u for u in (current().user_id, row.implicated_id) if u],
                version=row.gestures.count(),
            )
    return row


def decided(approval) -> None:
    """Réponse du circuit, dans sa transaction."""
    row = Complaint.objects.select_for_update().get(pk=approval.object_id)
    gesture = row.gestures.filter(status=Gesture.PENDING).first()
    if gesture is None:
        return
    agreed = approval.status == approvals.Status.APPROVED
    gesture.status = Gesture.GRANTED if agreed else Gesture.REFUSED
    gesture.save(update_fields=["status", "updated_at"])
    _saved(row, "gesture_decided", agreed=agreed)
    _step(row, Step.GESTURE, detail=gesture.status)
    _tell(row, (), "gesture_decided", users=[row.owner_id])


def end_gesture(gesture_id, *, reference="", dropped=False) -> Complaint:
    """Fait dans le module concerné, sous cette référence ; ou abandonné."""
    with transaction.atomic():
        found = ComplaintGesture.objects.get(pk=gesture_id)
        row = _held(found.complaint_id, None, among=Status.values)
        gesture = ComplaintGesture.objects.select_for_update().get(pk=gesture_id)
        wanted = [Gesture.PENDING, Gesture.GRANTED] if dropped else [Gesture.GRANTED]
        if gesture.status not in wanted:
            raise Refused("Ce geste n'est pas accordé, ou il est déjà fait.", code="GESTE_CLOS")
        if dropped and gesture.status == Gesture.PENDING:
            approvals.cancel(APPROVAL, row.pk)
        if not dropped:
            gesture.reference = _needed(
                reference,
                "Donnez la référence où le geste a été fait : facture, avoir ou réservation.",
                "REFERENCE_OBLIGATOIRE",
            )
            gesture.done_by_id = current().user_id
        gesture.status = Gesture.DROPPED if dropped else Gesture.DONE
        gesture.save()
        _saved(row, "gesture_ended", status=gesture.status, reference=gesture.reference)
        _step(row, Step.GESTURE, detail=gesture.status)
    return row


# Maintenance : facultative, et jamais un nom de client dans la demande.


def repairs_here(establishment_id) -> bool:
    return modules.situation().state(establishment_id, "maintenance") == modules.State.ACTIVE


def repair(pk, *, version, description, location_id, family_id, blocking=False) -> Complaint:
    from apps.maintenance.services import requests

    with transaction.atomic():
        row = _held(pk, version)
        if not repairs_here(row.establishment_id):
            raise Refused("La maintenance n'est pas active ici.", code="MODULE_INACTIF")
        if row.repair_ref:
            raise Refused("Une demande de maintenance existe déjà.", code="DEMANDE_EXISTANTE")
        made = requests.create(
            row.establishment_id,
            description=description,
            family_id=family_id,
            location_id=location_id,
            is_blocking=blocking,
            source_module="crm",
            source_ref=str(row.pk),
        )
        row.repair_ref = made.number
        _saved(row, "repair", request=made.number)
        _step(row, Step.REPAIR, detail=made.number)
    return row


def on_repaired(event) -> None:
    """La panne est résolue : le responsable du dossier le sait (10)."""
    if event.payload.get("source_module") != "crm":
        return
    with transaction.atomic():
        row = Complaint.objects.select_for_update().filter(pk=event.payload["source_ref"]).first()
        if row is None or row.status not in Complaint.LIVE:
            return
        if row.steps.filter(kind=Step.REPAIR, detail="resolue").exists():
            return
        _saved(row, "repaired", request=row.repair_ref)
        _step(row, Step.REPAIR, detail="resolue", author=False)
        _tell(row, (), "repaired", users=[row.owner_id])


# Le temps qui passe.


def follow(now=None) -> int:
    """Chaque minute : dossiers sans responsable, réponses en retard, clôtures, départs."""
    now = now or timezone.now()
    return _overdue(now) + _silent(now) + _leaving(now)


def _overdue(now) -> int:
    count = 0
    waiting = Complaint.objects.filter(status__in=[Status.OPEN, Status.TAKEN])
    for pk in late(waiting, now).values_list("pk", flat=True):
        with transaction.atomic():
            row = Complaint.objects.select_for_update(skip_locked=True).filter(pk=pk).first()
            if row is None or not _active(row.establishment_id) or due_at(row) is None:
                continue
            if row.status == Status.OPEN and row.escalated_at is None:
                _escalate(row, "prise_en_charge", author=False, kind="unassigned")
                count += 1
            if row.reply_due_at >= now:
                continue
            if row.late_warned_at is None:
                # D'abord la relation client, puis la direction si rien ne bouge (14.3).
                row.late_warned_at = now
                row.save(update_fields=["late_warned_at", "updated_at"])
                _tell(row, [HANDLE], "late")
                count += 1
            elif row.late_escalated_at is None and now >= row.late_warned_at + (
                row.accept_due_at - row.clock_at
            ):
                row.late_escalated_at = now
                _escalate(row, "reponse", author=False, kind="late")
                count += 1
    return count


def _active(establishment_id) -> bool:
    return modules.situation().state(establishment_id, "crm") == modules.State.ACTIVE


def _silent(now) -> int:
    rows = Complaint.objects.filter(status=Status.RESOLVED, resolved_at__lte=now - SILENCE)
    count = 0
    for pk in rows.values_list("pk", flat=True):
        with transaction.atomic():
            row = rows.select_for_update(skip_locked=True).filter(pk=pk).first()
            if row is not None:
                _end(row, "sans_nouvelle", author=False)
                count += 1
    return count


def _leaving(now) -> int:
    """Le matin d'un départ, la réception sait qu'une réclamation reste ouverte (14.3)."""
    count = 0
    rows = Complaint.objects.filter(status__in=Complaint.LIVE, customer__isnull=False)
    places = Establishment.objects.filter(pk__in=rows.values("establishment"))
    for place in places:
        local = now.astimezone(ZoneInfo(place.timezone))
        if local.hour not in MORNING or not _active(place.pk):
            continue
        rooms = {
            customer_id: room for customer_id, _, room in hotel.leaving(place.pk, local.date())
        }
        here = rows.filter(establishment=place, customer__in=rooms)
        for row in here.exclude(departure_warned_on=local.date()):
            with transaction.atomic():
                for member in notifications.holders("stay.check_out", place.pk):
                    if member.user_id != row.implicated_id:
                        notifications.notify(
                            member.pk,
                            "complaint.departure",
                            number=row.number,
                            room=rooms[row.customer_id] or "",
                        )
                row.departure_warned_on = local.date()
                row.save(update_fields=["departure_warned_on", "updated_at"])
            count += 1
    return count


# Fusion et anonymisation, dans la transaction du Socle.


def merged(keep, drop) -> None:
    Complaint.objects.filter(customer=drop).update(customer=keep)


def anonymised(customer) -> None:
    """Les textes et les photos s'effacent ; le dossier reste, clos, pour les chiffres."""
    rows = Complaint.objects.filter(customer=customer)
    for row in rows.exclude(status=Status.CLOSED).select_for_update(of=("self",)):
        if row.gestures.filter(status=Gesture.PENDING).exists():
            approvals.cancel(APPROVAL, row.pk)
            row.gestures.filter(status=Gesture.PENDING).update(status=Gesture.DROPPED)
        _end(row, "anonymisation", author=False)
    rows.update(description="", contact_name="", cause="")
    ComplaintStep.objects.filter(complaint__in=rows).exclude(body="").update(body="")
    ComplaintGesture.objects.filter(complaint__in=rows).update(reason="")
    for photo in ComplaintPhoto.objects.filter(complaint__in=rows).select_related("file"):
        stored = photo.file
        photo.delete()
        files.remove(stored)

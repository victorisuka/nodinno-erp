"""Formations et certifications : catalogue, exigences, séances, certificats, matrice (8.1)."""

import datetime

from django.db import transaction
from django.db.models import Exists, OuterRef, Q

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, uploads
from apps.socle.models import Currency

from ..models import (
    Assignment,
    Certificate,
    Department,
    Employee,
    ListStatus,
    Position,
    Shift,
    Training,
    TrainingAttendee,
    TrainingRequirement,
    TrainingSession,
)
from . import common, contracts, scope

VIEW, MANAGE = "training.view", "training.manage"
Status, Effect = TrainingSession.Status, TrainingRequirement.Effect
VALID, SOON, EXPIRED, MISSING = STATES = ["valable", "bientot", "expiree", "manquante"]
NAME_TAKEN = "Une formation active porte déjà ce nom."
DAY = datetime.timedelta(days=1)


# Catalogue.


def _length(valid_months):
    if valid_months is not None and not 0 < valid_months <= 600:
        raise Refused("La validité est un nombre de mois.", code="VALEUR_INVALIDE")
    return valid_months


def create(*, name, valid_months=None) -> Training:
    with transaction.atomic():
        row = Training(
            name=common.needed(name, "Donnez un nom à cette formation."),
            valid_months=_length(valid_months),
        )
        common.save(row, NAME_TAKEN)
        audit.record("training.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def update(pk, *, expected_version, name, valid_months, archived=False) -> Training:
    """Une nouvelle durée ne vaut que pour les certificats à venir."""
    with transaction.atomic():
        row = common.locked(Training, pk, expected_version)
        changes = {
            "name": common.needed(name, "Donnez un nom à cette formation."),
            "valid_months": _length(valid_months),
            "status": ListStatus.ARCHIVED if archived else ListStatus.ACTIVE,
        }
        common.apply(row, changes, action="training.edit", message=NAME_TAKEN)
    return row


def set_requirements(rights, pk, *, expected_version, rows) -> Training:
    """Remplace les exigences : chacune vise une fonction, ou un service que la personne gère."""
    with transaction.atomic():
        training = common.locked(Training, pk, expected_version)
        mine = set(scope.departments(rights, MANAGE).values_list("pk", flat=True))
        kept = training.requirements.exclude(Q(department=None) | Q(department__in=mine))
        wanted = {}
        for row in rows:
            position, department = row.get("position_id"), row.get("department_id")
            if (position is None) == (department is None):
                raise Refused("Choisissez une fonction ou un service.", code="CIBLE_INVALIDE")
            if department and department not in mine:
                raise Department.DoesNotExist
            if position and not Position.objects.filter(pk=position).exists():
                raise Position.DoesNotExist
            wanted[position, department] = row["effect"]
        before = _requirements(training)
        training.requirements.exclude(pk__in=kept.values("pk")).delete()
        TrainingRequirement.objects.bulk_create(
            TrainingRequirement(
                organisation_id=current().organisation_id,
                training=training,
                position_id=position,
                department_id=department,
                effect=effect,
            )
            for (position, department), effect in wanted.items()
        )
        training.version += 1
        training.save(update_fields=["version", "updated_at"])
        after = _requirements(training)
        audit.record("training.require", training, before=before, after=after)
        common.changed()
    return training


def _requirements(training) -> dict:
    return {
        str(row.position_id or row.department_id): row.effect for row in training.requirements.all()
    }


class Needs:
    """Exigences actives, lues une fois."""

    def __init__(self):
        rows = TrainingRequirement.objects.filter(training__status=ListStatus.ACTIVE)
        self.rows = list(rows.select_related("training"))

    def of(self, position_id, department_id) -> dict:
        """{formation : effet le plus fort} pour un poste."""
        found = {}
        for row in self.rows:
            if row.position_id == position_id or row.department_id == department_id:
                if found.get(row.training) != Effect.BLOCK:
                    found[row.training] = row.effect
        return found


class Held:
    """Certificats de plusieurs personnes, lus une fois."""

    def __init__(self, employee_ids):
        self.rows = {}
        rows = Certificate.objects.filter(employee__in=employee_ids, withdrawn_reason="")
        for row in rows:
            self.rows.setdefault((row.employee_id, row.training_id), []).append(row)

    def on(self, employee_id, training_id, day) -> bool:
        return any(
            row.issued_on <= day and (row.expires_on is None or day <= row.expires_on)
            for row in self.rows.get((employee_id, training_id), ())
        )


# Certificats.


def newest(rows) -> list[Certificate]:
    """Le certificat qui compte, par personne et par formation : celui qui dure le plus."""
    best = {}
    for row in rows:
        key = (row.employee_id, row.training_id)
        known = best.get(key)
        if known is None or (row.expires_on or datetime.date.max, row.issued_on) > (
            known.expires_on or datetime.date.max,
            known.issued_on,
        ):
            best[key] = row
    return list(best.values())


def of_person(employee) -> list[Certificate]:
    """Le certificat qui compte pour chaque formation."""
    rows = employee.certificates.filter(withdrawn_reason="").select_related("training")
    return sorted(newest(rows), key=lambda row: row.training.name)


def state(certificate, day, horizon) -> str:
    if certificate is None:
        return MISSING
    end = certificate.expires_on
    if end is None or end > day + horizon * DAY:
        return VALID
    return SOON if end >= day else EXPIRED


def _add(employee, training, *, issued_on, issuer, expires_on=None, file=None, session=None):
    if issued_on > common.today():
        raise Refused("La date du certificat est à venir.", code="DATE_INVALIDE")
    if expires_on is None and training.valid_months:
        expires_on = contracts.add_months(issued_on, training.valid_months) - DAY
    if expires_on and expires_on < issued_on:
        raise Refused("La fin de validité précède la date du certificat.", code="PERIODE_INVALIDE")
    row = Certificate.objects.create(
        employee=employee,
        training=training,
        session=session,
        issued_on=issued_on,
        expires_on=expires_on,
        issuer=issuer,
        file=file,
        added_by_id=current().user_id,
    )
    audit.record("certificate.add", row, after=audit.snapshot(row))
    return row


def _store(content, employee):
    if content is None:
        return None
    body, content_type, extension = uploads.checked(content)
    name = f"certificat-{employee.number}.{extension}"
    return files.store(body, name=name, content_type=content_type)


def _active(pk) -> Training:
    row = Training.objects.filter(pk=pk, status=ListStatus.ACTIVE).first()
    if row is None:
        raise Refused("Formation inconnue ou archivée.", code="ELEMENT_INCONNU")
    return row


def certify(employee_id, *, training_id, issued_on, issuer, expires_on=None, content=None):
    issuer = common.needed(issuer, "Indiquez l'organisme.", "ORGANISME_OBLIGATOIRE")
    with transaction.atomic():
        employee = common.open_file(employee_id)
        row = _add(
            employee,
            _active(training_id),
            issued_on=issued_on,
            issuer=issuer,
            expires_on=expires_on,
            file=_store(content, employee),
        )
        common.changed()
    return row


def attach(pk, *, content) -> Certificate:
    with transaction.atomic():
        row = common.locked(Certificate, pk)
        common.open_file(row.employee_id)
        if row.file_id or row.withdrawn_reason:
            raise Refused("Ce certificat ne se modifie plus.", code="CERTIFICAT_FIGE")
        row.file = _store(content, row.employee)
        row.save()
        audit.record("certificate.attach", row)
        common.changed()
    return row


def withdraw(pk, *, reason) -> Certificate:
    """Saisi par erreur ou retiré par l'organisme : il reste au dossier, sans compter."""
    reason = common.needed(reason, "Dites pourquoi ce certificat ne vaut plus.", "MOTIF_REQUIS")
    with transaction.atomic():
        row = common.locked(Certificate, pk)
        common.open_file(row.employee_id)
        if row.withdrawn_reason:
            raise Refused("Ce certificat est déjà retiré.", code="CERTIFICAT_FIGE")
        row.withdrawn_reason = reason
        row.save()
        audit.record("certificate.withdraw", row, after={"reason": reason})
        common.changed()
    return row


# Séances.


def _session_values(values) -> dict:
    cost, currency = values.get("cost"), common.text(values.get("currency")).upper()
    if cost is not None:
        if cost < 0:
            raise Refused("Le coût n'est pas négatif.", code="VALEUR_INVALIDE")
        if not Currency.objects.filter(code=currency).exists():
            raise Refused("Choisissez la devise du coût.", code="DEVISE_INCONNUE")
    return {
        "held_on": values["held_on"],
        "trainer": common.needed(
            values["trainer"], "Indiquez le formateur ou l'organisme.", "ORGANISME_OBLIGATOIRE"
        ),
        "place": common.text(values.get("place")),
        "cost": cost,
        "currency": currency if cost is not None else "",
    }


def _people(rights, session, employee_ids) -> None:
    """Remplace les participants ; ceux d'un autre établissement restent s'ils y étaient."""
    wanted, known = set(employee_ids), {p.employee_id: p for p in session.people.all()}
    new = wanted - set(known)
    allowed = scope.employees(rights, MANAGE).filter(pk__in=new, status=ListStatus.ACTIVE)
    if set(allowed.values_list("pk", flat=True)) != new:
        raise Employee.DoesNotExist
    session.people.exclude(employee__in=wanted).delete()
    TrainingAttendee.objects.bulk_create(
        TrainingAttendee(organisation_id=current().organisation_id, session=session, employee_id=pk)
        for pk in new
    )


def plan(rights, establishment_id, *, training_id, employee_ids=(), **values) -> TrainingSession:
    with transaction.atomic():
        row = TrainingSession.objects.create(
            training=_active(training_id),
            establishment_id=establishment_id,
            **_session_values(values),
        )
        _people(rights, row, employee_ids)
        audit.record("training_session.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def _planned(establishment_id, pk, expected_version) -> TrainingSession:
    TrainingSession.objects.get(pk=pk, establishment=establishment_id)
    row = common.locked(TrainingSession, pk, expected_version)
    if row.status != Status.PLANNED:
        raise Refused("Cette séance est close.", code="SEANCE_CLOSE")
    return row


def replan(rights, establishment_id, pk, *, expected_version, employee_ids, **values):
    with transaction.atomic():
        row = _planned(establishment_id, pk, expected_version)
        _people(rights, row, employee_ids)
        common.apply(
            row, _session_values(values), action="training_session.edit", message="Séance invalide."
        )
    return row


def cancel(establishment_id, pk, *, expected_version) -> TrainingSession:
    with transaction.atomic():
        row = _planned(establishment_id, pk, expected_version)
        common.apply(
            row, {"status": Status.CANCELLED}, action="training_session.cancel", message=""
        )
    return row


def hold(establishment_id, pk, *, expected_version, present_ids) -> TrainingSession:
    """Présences notées : chaque présent reçoit son certificat, daté du jour de la séance."""
    with transaction.atomic():
        row = _planned(establishment_id, pk, expected_version)
        if row.held_on > common.today():
            raise Refused("La séance n'a pas encore eu lieu.", code="DATE_INVALIDE")
        people = list(row.people.select_related("employee"))
        present = set(present_ids)
        if not people or not present <= {p.employee_id for p in people}:
            raise Refused(
                "Indiquez qui était présent parmi les inscrits.", code="PRESENCE_INVALIDE"
            )
        for person in people:
            person.present = person.employee_id in present
            person.save()
            if person.present:
                _add(
                    person.employee,
                    row.training,
                    issued_on=row.held_on,
                    issuer=row.trainer,
                    session=row,
                )
        common.apply(row, {"status": Status.HELD}, action="training_session.hold", message="")
    return row


# Matrice des compétences.


def matrix(rights, establishment_id, *, day, horizon, department_id=None, working=False) -> dict:
    """Salariés × formations ce jour. `working` : seulement ceux qui ont un créneau publié."""
    posts = Assignment.objects.filter(
        employee__in=scope.employees(rights, VIEW).filter(status=ListStatus.ACTIVE).values("pk"),
        establishment=establishment_id,
        department__in=scope.departments(rights, VIEW).values("pk"),
        starts_on__lte=day,
    ).filter(Q(ends_on__isnull=True) | Q(ends_on__gte=day))
    if department_id:
        posts = posts.filter(department=department_id)
    if working:
        shift = Shift.objects.filter(employee=OuterRef("employee"), in_force=True, work_date=day)
        posts = posts.filter(Exists(shift))
    people, needs = {}, Needs()
    order = ("employee__last_name", "employee__first_name", "-is_main")
    for post in posts.select_related("employee", "department", "position").order_by(*order):
        person = people.setdefault(
            post.employee_id,
            {
                "employee_id": post.employee_id,
                "employee": str(post.employee),
                "department": post.department.name,
                "position": post.position.name,
                "needs": {},
            },
        )
        person["needs"] |= {
            t.pk: e for t, e in needs.of(post.position_id, post.department_id).items()
        }
    held = {
        (row.employee_id, row.training_id): row
        for row in newest(
            Certificate.objects.filter(employee__in=people, withdrawn_reason="", issued_on__lte=day)
        )
    }
    trainings = list(Training.objects.filter(status=ListStatus.ACTIVE).order_by("name"))
    for pk, person in people.items():
        person["cells"] = []
        for training in trainings:
            row = held.get((pk, training.pk))
            if row is None and training.pk not in person["needs"]:
                continue
            person["cells"].append(
                {
                    "training_id": training.pk,
                    "state": state(row, day, horizon),
                    "expires_on": row and row.expires_on,
                    "required": training.pk in person["needs"],
                }
            )
    return {"day": day, "trainings": trainings, "people": list(people.values())}

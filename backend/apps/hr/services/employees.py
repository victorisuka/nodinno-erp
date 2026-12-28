"""Dossier du salarié et annuaire (EF-HR-01)."""

from django.db import transaction
from django.db.models import Q

from apps.core.errors_identity import Refused
from apps.core.services import audit, files, images
from apps.socle.services import customers

from ..models import Assignment, Contract, Department, Employee, EmployeeCounter, ListStatus
from . import assignments, common, leaving, private, scope

NUMBER_TAKEN = "Ce matricule est déjà pris."


class Duplicate(Exception):
    """Un dossier porte déjà ce nom : le salarié réembauché garde le sien (RG-SAL-04)."""

    def __init__(self, candidates):
        super().__init__("Doublon probable")
        self.candidates = candidates


# Lecture.


def search(rights, *, q="", status=ListStatus.ACTIVE, place=None, department=None, position=None):
    """Annuaire : par nom, matricule ou téléphone ; par établissement, service ou fonction."""
    rows = scope.employees(rights).filter(status=status)
    seen = scope.assignments(rights)
    if status == ListStatus.ACTIVE:
        seen = scope.live(seen, common.today())
    if place or department or position:
        if place:
            seen = seen.filter(establishment_id=place)
        if department:
            seen = seen.filter(department_id=department)
        if position:
            seen = seen.filter(position_id=position)
        rows = rows.filter(pk__in=seen.values("employee_id"))
    q = q.strip()
    if q:
        found = Q(number__icontains=q)
        # « Ilunga Marie » trouve « Marie Ilunga » : chaque mot compte, dans n'importe quel ordre.
        words = [w for w in map(customers.simplify, q.split()) if w]
        if words:
            by_name = Q()
            for word in words:
                by_name &= Q(search_text__contains=word)
            found |= by_name
        digits = "".join(c for c in q if c.isdigit()).lstrip("0")
        if len(digits) >= 4:
            found |= Q(phone__contains=digits)
        rows = rows.filter(found)
    return rows.order_by("last_name", "first_name", "number")


def places(rights, employees) -> dict:
    """Affectation à montrer pour chacun, parmi celles que la personne peut voir."""
    grouped = {}
    rows = scope.assignments(rights).filter(employee_id__in=[e.pk for e in employees])
    for row in rows.select_related("department", "position", "establishment"):
        grouped.setdefault(row.employee_id, []).append(row)
    day = common.today()
    return {pk: assignments.pick(found, day) for pk, found in grouped.items()}


def history(rights, employee) -> list[Assignment]:
    rows = scope.assignments(rights).filter(employee=employee)
    return list(
        rows.select_related("department", "position", "establishment").order_by(
            "-starts_on", "-is_main"
        )
    )


# Écriture.


def _names(first_name, last_name) -> dict:
    first = common.needed(first_name, "Indiquez le prénom.")
    last = common.needed(last_name, "Indiquez le nom.")
    return {
        "first_name": first,
        "last_name": last,
        "search_text": customers.simplify(f"{first} {last}"),
    }


def _phone(value) -> str:
    return customers.normalise_phone(value) if common.text(value) else ""


def duplicates(names, birth_date=None) -> list[dict]:
    """Même nom, dans un sens ou dans l'autre, sauf si les deux dates de naissance diffèrent."""
    other_way = customers.simplify(f"{names['last_name']} {names['first_name']}")
    found = []
    rows = Employee.objects.filter(search_text__in={names["search_text"], other_way})
    for row in rows.order_by("number")[:20]:
        known = private.birth_date(row.pk)
        same = bool(birth_date and known and known == birth_date.isoformat())
        if birth_date and known and not same:
            continue
        found.append(
            {
                "id": row.pk,
                "number": row.number,
                "name": str(row),
                "archived": row.status == ListStatus.ARCHIVED,
                "same_birth_date": same,
            }
        )
    return found


def _next_number() -> str:
    counter, _ = EmployeeCounter.objects.select_for_update().get_or_create()
    while True:
        counter.last_number += 1
        number = f"S{counter.last_number:05d}"
        if not Employee.objects.filter(number=number).exists():
            break  # L'hôtel a pu saisir ce matricule lui-même.
    counter.save(update_fields=["last_number", "updated_at"])
    return number


def create(
    rights,
    *,
    first_name,
    last_name,
    assignment,
    number="",
    phone="",
    birth_date=None,
    force=False,
) -> Employee:
    """Le dossier naît avec sa première affectation : personne n'existe sans service."""
    with transaction.atomic():
        names = _names(first_name, last_name)
        if not force:
            found = duplicates(names, birth_date)
            if found:
                raise Duplicate(found)
        employee = Employee(
            number=common.text(number) or _next_number(), phone=_phone(phone), **names
        )
        common.save(employee, NUMBER_TAKEN, "MATRICULE_EXISTANT")
        audit.record(
            "employee.create", employee, after={"number": employee.number, "name": str(employee)}
        )
        if birth_date is not None:
            private.write(employee.pk, expected_version=0, birth_date=birth_date)
        assignments.add(employee, rights, code="employee.create", **assignment)
    return employee


def update(employee_id, *, expected_version, first_name, last_name, phone="") -> Employee:
    with transaction.atomic():
        employee = common.open_file(employee_id, expected_version)
        before, had = str(employee), employee.phone
        for field, value in {**_names(first_name, last_name), "phone": _phone(phone)}.items():
            setattr(employee, field, value)
        employee.version += 1
        employee.save()
        # Le téléphone d'une personne n'a pas à rester dans le journal.
        audit.record(
            "employee.edit",
            employee,
            before={"name": before},
            after={"name": str(employee), "phone_changed": had != employee.phone},
        )
        common.changed()
    return employee


def set_archived(employee_id, *, expected_version, archived) -> Employee:
    """On n'archive qu'une personne qui ne travaille plus et ne dirige plus aucun service."""
    with transaction.atomic():
        employee = common.locked(Employee, employee_id, expected_version)
        if archived:
            leaving.refuse(employee_id)
            if scope.live(employee.assignments.all(), common.today()).exists():
                raise Refused(
                    "Terminez d'abord les affectations de ce salarié.", code="AFFECTATION_EN_COURS"
                )
            coming = employee.contracts.filter(signed_on__isnull=False).exclude(
                status__in=(Contract.Status.ENDED, Contract.Status.ABANDONED)
            )
            if coming.exists():
                raise Refused("Terminez d'abord le contrat de ce salarié.", code="CONTRAT_EN_COURS")
            led = Department.objects.filter(manager=employee, status=ListStatus.ACTIVE).first()
            if led:
                raise Refused(
                    f"Ce salarié dirige encore le service « {led} ».", code="CHEF_DE_SERVICE"
                )
            if employee.bank_accounts.filter(status="en_attente").exists():
                raise Refused(
                    "Un changement de compte de paiement attend une réponse.",
                    code="PROPOSITION_EN_ATTENTE",
                )
        common.apply(
            employee,
            {"status": ListStatus.ARCHIVED if archived else ListStatus.ACTIVE},
            action="employee.archive" if archived else "employee.reactivate",
            message=NUMBER_TAKEN,
        )
    return employee


def set_photo(employee_id, content: bytes | None) -> Employee:
    """Photo facultative, redessinée et chiffrée ; vide : retirée."""
    image = None
    if content is not None:
        image = images.clean(content, size=(600, 600), kind="JPEG", label="La photo", code="PHOTO")
    with transaction.atomic():
        employee = common.open_file(employee_id)
        old = employee.photo
        employee.photo = (
            files.store(image, name=f"photo-{employee.number}.jpg", content_type="image/jpeg")
            if image
            else None
        )
        employee.version += 1
        employee.save()
        if old:
            files.remove(old)
        audit.record("employee.photo", employee, after={"photo": bool(image)})
        common.changed()
    return employee

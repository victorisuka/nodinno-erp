"""Tablette de pointage : appareils, codes personnels et pointages (5.1, 15.1 et 15.3).

Personne n'est connecté sur la tablette. Sa clé donne l'organisation ; le matricule et le code
personnel donnent la personne, et n'ouvrent rien d'autre que le pointage.
"""

import base64
import datetime
import json
import secrets
import uuid

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.contrib.auth.hashers import check_password, make_password
from django.core import signing
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.dateparse import parse_datetime

from apps.core.context import current, lookup
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Organisation
from apps.core.services import audit, files, identity, modules, notifications, parameters, tokens

from ..models import (
    ClockAttempt,
    ClockCode,
    ClockTerminal,
    Employee,
    ListStatus,
    Shift,
    TimeEntry,
)
from . import assignments, attendance, common, scope, timesheets

Status, Kind = ClockTerminal.Status, TimeEntry.Kind
PHOTO = "hr.clock_photo"
RUNNING = (Organisation.Status.ACTIVE, Organisation.Status.SETUP)
CODE_LIFE = datetime.timedelta(minutes=15)
PROVISIONAL_LIFE = datetime.timedelta(days=7)
SEEN_EVERY = datetime.timedelta(minutes=1)
SAME = datetime.timedelta(minutes=1)  # Deux pointages identiques n'en font qu'un (RG-PTG-02).
LOCK = datetime.timedelta(minutes=5)
MAX_FAILURES, TICKET_LIFE, BATCH = 5, 120, 10
LENGTHS = range(4, 9)
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # Sans I, L, O, 0 ni 1, confondus à la lecture.
SALT = "nodinno.hr.clock"
OAEP = padding.OAEP(
    mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None
)
REVOKED, UNKNOWN = "TERMINAL_REVOQUE", "TERMINAL_INCONNU"
DUPLICATE = "Une tablette porte déjà ce nom."
# Ce qui peut suivre ; le premier est le grand bouton de l'écran.
NEXT = {
    "dehors": (Kind.ARRIVAL,),
    "present": (Kind.DEPARTURE, Kind.PAUSE),
    "pause": (Kind.RESUME, Kind.DEPARTURE),
}

STATES = list(NEXT)


# Appareils (écran E232).


def _new_code(terminal) -> str:
    code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    terminal.pairing_hash = tokens.digest(code)
    terminal.pairing_expires_at = timezone.now() + CODE_LIFE
    return f"{code[:4]}-{code[4:]}"


def create_terminal(establishment_id, *, name) -> tuple[ClockTerminal, str]:
    """Le code en clair n'est renvoyé qu'ici ; il vaut quinze minutes et une seule fois."""
    with transaction.atomic():
        row = ClockTerminal(
            establishment_id=establishment_id,
            name=common.needed(name, "Donnez un nom à la tablette."),
        )
        code = _new_code(row)
        common.save(row, DUPLICATE)
        audit.record("clock_terminal.create", row, after={"name": row.name})
        common.changed()
    return row, code


def _usable(pk) -> ClockTerminal:
    row = common.locked(ClockTerminal, pk)
    if row.status == Status.REVOKED:
        raise Refused("Cette tablette est révoquée : déclarez-en une autre.", code=REVOKED)
    return row


def renew(pk) -> tuple[ClockTerminal, str]:
    """Tablette changée ou remise à zéro : l'ancienne clé vaut jusqu'à l'échange du code."""
    with transaction.atomic():
        row = _usable(pk)
        code = _new_code(row)
        row.save()
        audit.record("clock_terminal.new_code", row, after={"name": row.name})
    return row, code


def revoke(pk, *, reason="") -> ClockTerminal:
    """Définitif. Des pointages encore sur la tablette seraient perdus : il faut un motif."""
    reason = common.text(reason)
    with transaction.atomic():
        row = _usable(pk)
        waiting = row.pending_entries
        if waiting and not reason:
            raise Refused(
                f"{waiting} pointage(s) attendent encore sur cette tablette : indiquez pourquoi la "
                "retirer quand même.",
                code="FILE_NON_VIDE",
            )
        row.pairing_hash, row.pairing_expires_at, row.pending_entries = "", None, 0
        row.status = Status.REVOKED
        row.version += 1
        row.save()
        audit.record(
            "clock_terminal.revoke", row, after={"entries_left": waiting, "reason": reason}
        )
        common.changed()
    return row


# Côté tablette.


def _found(token) -> ClockTerminal | None:
    digest = tokens.digest(token)
    with lookup("token", digest):
        return ClockTerminal.unscoped.filter(key_hash=digest).first()


def organisation_of(key) -> uuid.UUID:
    """Organisation de l'appareil, avant tout contexte."""
    row = _found(key) if key else None
    if row is None:
        raise Refused("Cet appareil n'est pas déclaré.", code=UNKNOWN)
    return row.organisation_id


def organisation_of_code(code) -> uuid.UUID:
    digest = tokens.digest(_normal(code))
    with lookup("token", digest):
        row = ClockTerminal.unscoped.filter(
            pairing_hash=digest, pairing_expires_at__gt=timezone.now()
        ).first()
    if row is None:
        raise _wrong_pairing()
    return row.organisation_id


def _wrong_pairing() -> Refused:
    return Refused("Ce code est faux, déjà utilisé ou expiré.", code="CODE_INVALIDE")


def _normal(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def _check_place(establishment_id) -> None:
    organisation = Organisation.objects.get(pk=current().organisation_id)
    place = Establishment.objects.get(pk=establishment_id)
    if (
        organisation.status not in RUNNING
        or place.status != Establishment.Status.ACTIVE
        or modules.situation(fresh=True).state(place.pk, "hr") != modules.State.ACTIVE
    ):
        raise Refused("Le pointage n'est pas ouvert dans cet établissement.", code="MODULE_INACTIF")


def pair(code) -> tuple[ClockTerminal, str]:
    """Échange le code contre la clé de l'appareil, renvoyée une seule fois."""
    with transaction.atomic():
        row = (
            ClockTerminal.objects.select_for_update()
            .filter(
                pairing_hash=tokens.digest(_normal(code)), pairing_expires_at__gt=timezone.now()
            )
            .exclude(status=Status.REVOKED)
            .first()
        )
        if row is None:
            raise _wrong_pairing()
        _check_place(row.establishment_id)
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        key, row.key_hash = tokens.new_token()
        row.private_key_encrypted = common.seal({"pem": pem.decode()})
        row.pairing_hash, row.pairing_expires_at = "", None
        row.status, row.last_seen_at = Status.ACTIVE, timezone.now()
        row.pending_entries = 0
        row.version += 1
        row.save()
        audit.record("clock_terminal.pair", row, after={"name": row.name})
        common.changed()
    return row, key


def _private(terminal):
    pem = common.unseal(terminal.private_key_encrypted)["pem"]
    return serialization.load_pem_private_key(pem.encode(), password=None)


def public_key(terminal) -> str:
    """Pour chiffrer sans réseau ; au format attendu par le navigateur."""
    found = _private(terminal).public_key()
    raw = found.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return base64.b64encode(raw).decode()


def identify(key, pending=None) -> ClockTerminal:
    """Tablette d'après sa clé, dans le contexte de son organisation."""
    row = (
        ClockTerminal.objects.select_related("establishment")
        .filter(key_hash=tokens.digest(key))
        .first()
    )
    if row is None:
        raise Refused("Cet appareil n'est pas déclaré.", code=UNKNOWN)
    if row.status == Status.REVOKED:
        raise Refused("Cette tablette est révoquée.", code=REVOKED)
    _check_place(row.establishment_id)
    now, changes = timezone.now(), {}
    if row.last_seen_at is None or now - row.last_seen_at > SEEN_EVERY:
        changes["last_seen_at"] = now
    if pending is not None and pending != row.pending_entries:
        changes["pending_entries"] = pending
    if changes:
        ClockTerminal.objects.filter(pk=row.pk).update(**changes)
    return row


# Codes personnels.


def _digest(code: str) -> str:
    """Liée au secret du serveur : une copie de la base seule ne permet pas d'essayer les codes."""
    return salted_hmac(SALT, code, algorithm="sha256").hexdigest()


def _acceptable(code) -> str:
    if not (code.isascii() and code.isdigit() and len(code) in LENGTHS):
        raise Refused("Le code compte de 4 à 8 chiffres.", code="CODE_POINTAGE_INVALIDE")
    steps = {int(b) - int(a) for a, b in zip(code, code[1:], strict=False)}
    if steps in ({0}, {1}, {-1}):  # 0000, 1234, 4321.
        raise Refused("Ce code est trop facile à deviner.", code="CODE_TROP_SIMPLE")
    return code


def _set(employee, code, action, provisional=None) -> ClockCode:
    row, _ = ClockCode.objects.update_or_create(
        employee=employee,
        defaults={
            "code_hash": make_password(_digest(code)),
            "set_at": timezone.now(),
            "provisional_until": provisional,
        },
    )
    ClockAttempt.objects.filter(employee=employee).delete()
    audit.record(action, employee)
    common.changed()
    return row


def give(employee_id) -> tuple[ClockCode, str]:
    """Code provisoire, montré une seule fois : la personne choisit le sien en pointant. Ainsi,
    personne d'autre ne connaît le code qui sert (15.3)."""
    while True:
        code = f"{secrets.randbelow(10**6):06d}"
        try:
            _acceptable(code)
        except Refused:
            continue
        break
    with transaction.atomic():
        employee = common.open_file(employee_id)
        row = _set(employee, code, "clock_code.give", timezone.now() + PROVISIONAL_LIFE)
    return row, code


def remove(employee_id) -> None:
    with transaction.atomic():
        employee = common.locked(Employee, employee_id)
        if ClockCode.objects.filter(employee=employee).delete()[0]:
            audit.record("clock_code.remove", employee)
            common.changed()


def define(employee, *, user, password, code) -> ClockCode:
    """Depuis « Mon espace ». Le mot de passe est redemandé ; appeler par `counted`."""
    identity.authenticate(user, password)
    with transaction.atomic():
        return _set(common.open_file(employee.pk), _acceptable(code), "clock_code.define")


def situation(employee) -> str:
    """Aucun, provisoire, expiré ou choisi ; jamais le code."""
    row = ClockCode.objects.filter(employee=employee).first()
    if row is None:
        return "aucun"
    if row.provisional_until is None:
        return "choisi"
    return "provisoire" if row.provisional_until > timezone.now() else "expire"


CODE_STATES = ["aucun", "provisoire", "expire", "choisi"]
WRONG = "MATRICULE_OU_CODE"
BLOCKED = "CODE_BLOQUE"


def _numbered(value) -> Employee | None:
    """Matricule entier, ou ses seuls chiffres au pavé : « 2 » pour S00002, s'il n'y en a qu'un."""
    text, rows = common.text(value), Employee.objects.filter(status=ListStatus.ACTIVE)
    exact = rows.filter(number__iexact=text).first()
    if exact or not (text.isascii() and text.isdigit() and text.strip("0")):
        return exact
    found = list(rows.filter(number__iregex=rf"^[^0-9]*0*{text.lstrip('0')}$")[:2])
    return found[0] if len(found) == 1 else None


def verify(terminal, number, code) -> tuple[Employee | None, ClockCode | None, Refused | None]:
    """Le refus est renvoyé, pas levé : l'échec compté ne doit pas être annulé avec lui."""
    wrong = Refused("Matricule ou code incorrect.", code=WRONG)
    held = ClockCode.objects.select_related("employee").filter(employee=_numbered(number)).first()
    if held is None:
        make_password(_digest(code))  # Même durée : un matricule inconnu ne se devine pas.
        return None, None, wrong
    ClockAttempt.objects.get_or_create(employee=held.employee, terminal=terminal)
    attempt = ClockAttempt.objects.select_for_update().get(
        employee=held.employee, terminal=terminal
    )
    now = timezone.now()
    blocked = attempt.locked_until is not None and attempt.locked_until > now
    if not blocked:
        valid = check_password(_digest(code), held.code_hash)
        if valid and held.provisional_until and held.provisional_until <= now:
            refusal = "Ce code provisoire a expiré : demandez-en un autre au service RH."
            return None, None, Refused(refusal, code="CODE_EXPIRE")
        if valid:
            if attempt.failed_count or attempt.locked_until:
                attempt.failed_count, attempt.locked_until = 0, None
                attempt.save()
            return held.employee, held, None
        attempt.failed_count, attempt.locked_until = attempt.failed_count + 1, None
        if attempt.failed_count >= MAX_FAILURES:
            attempt.failed_count, attempt.locked_until, blocked = 0, now + LOCK, True
            audit.record("clock_code.lock", held.employee, after={"terminal": terminal.name})
        attempt.save()
    if blocked:
        text = "Trop d'essais : ce code est bloqué 5 minutes sur cette tablette."
        return None, None, Refused(text, code=BLOCKED)
    return None, None, wrong


def choose(employee, held, code) -> None:
    """Au premier usage, la personne remplace le code provisoire par le sien."""
    if held.provisional_until is None:
        raise Refused("Changez votre code depuis « Mon espace ».", code="CODE_DEJA_CHOISI")
    if check_password(_digest(code), held.code_hash):
        raise Refused("Choisissez un autre code que le code provisoire.", code="CODE_TROP_SIMPLE")
    with transaction.atomic():
        _set(employee, _acceptable(code), "clock_code.define")


# Pointer.


def ticket(terminal, employee) -> str:
    """Évite de redemander le code entre l'affichage du nom et le bouton."""
    return signing.dumps({"t": str(terminal.pk), "e": str(employee.pk)}, salt=SALT)


def holder(terminal, value) -> Employee:
    try:
        found = signing.loads(value, salt=SALT, max_age=TICKET_LIFE)
    except signing.BadSignature:
        found = {}
    row = None
    if found.get("t") == str(terminal.pk):
        row = Employee.objects.filter(pk=found["e"], status=ListStatus.ACTIVE).first()
    if row is None:
        raise Refused("Trop de temps a passé : saisissez de nouveau votre code.", code="A_REFAIRE")
    return row


def photo(terminal, employee) -> str:
    """Si l'établissement le choisit, pour qu'un collègue ne pointe pas à sa place (5.1)."""
    if employee.photo is None or not parameters.get(PHOTO, terminal.establishment_id):
        return ""
    data = base64.b64encode(files.read(employee.photo)).decode()
    return f"data:{employee.photo.content_type};base64,{data}"


def shown(terminal, employee) -> dict:
    where, presence = attendance.state(employee.pk)
    return {
        "name": str(employee),
        "photo": photo(terminal, employee),
        "state": where,
        "since": presence and presence.start,
        "options": list(NEXT[where]),
        "ticket": ticket(terminal, employee),
    }


def punch(terminal, employee, *, kind, key) -> TimeEntry:
    """Au clic, à l'heure du serveur."""
    now = timezone.now()
    with transaction.atomic():
        common.locked(Employee, employee.pk)
        known = _known(employee, key, kind, now)
        if known:
            return known
        if kind not in NEXT[attendance.state(employee.pk, now)[0]]:
            raise Refused(
                "Votre situation a changé entre-temps : recommencez.", code="POINTAGE_IMPOSSIBLE"
            )
        return _write(terminal, employee, kind=kind, key=key, at=now, received_at=now)


def _known(employee, key, kind, at) -> TimeEntry | None:
    """Déjà reçu, ou le même geste à moins d'une minute."""
    rows = TimeEntry.objects.filter(employee=employee)
    found = rows.filter(idempotency_key=key).first()
    if found is None:
        near = rows.filter(
            kind=kind, method=TimeEntry.Method.TERMINAL, at__gt=at - SAME, at__lt=at + SAME
        )
        found = near.filter(corrections=None).order_by("at").first()
    return found


def _write(terminal, employee, **values) -> TimeEntry:
    row = TimeEntry.objects.create(
        employee=employee,
        establishment_id=terminal.establishment_id,
        terminal=terminal,
        method=TimeEntry.Method.TERMINAL,
        kind=values.pop("kind"),
        idempotency_key=values.pop("key"),
        **values,
    )
    timesheets.follow(row)
    if row.kind == Kind.ARRIVAL:
        _tell_elsewhere(terminal, row)
    common.changed()
    return row


def _tell_elsewhere(terminal, entry) -> None:
    """Pointé dans un établissement où la personne n'est ni affectée ni prévue : accepté, et
    signalé aux deux chefs (15.1)."""
    day, place = common.today(), terminal.establishment
    rows = entry.employee.assignments.select_related("department__manager")
    here = scope.live(rows, day).filter(starts_on__lte=day, establishment=place).exists()
    planned = Shift.objects.filter(
        employee=entry.employee_id,
        in_force=True,
        schedule__department__establishment=place,
        starts_at__lt=entry.at + attendance.MAX_EARLY,
        ends_at__gt=entry.at,
    )
    if here or planned.exists():
        return
    told = timesheets.answerers(place.pk)
    home = assignments.pick(rows, day)
    if home and home.department.manager and home.department.manager.membership_id:
        told.add(home.department.manager.membership_id)
    for member in told:
        notifications.notify(
            member,
            "employee.clock_elsewhere",
            name=str(entry.employee),
            establishment=place.name,
        )


# Retour du réseau (15.1).


def _open(private, row) -> dict | None:
    try:
        found = json.loads(private.decrypt(base64.b64decode(row["sealed"]), OAEP))
        at = parse_datetime(found["t"])
        # L'identifiant est aussi à l'intérieur : une ligne ne se rejoue pas sous un autre.
        if found["i"] != str(row["id"]) or found["k"] not in Kind.values or timezone.is_naive(at):
            return None
        return {"number": str(found["n"]), "code": str(found["c"]), "kind": found["k"], "at": at}
    except ValueError, KeyError, TypeError, AttributeError:
        return None


RECEIVED, REFUSED, WAITING = RESULTS = ["recu", "refuse", "attend"]


def receive(terminal, *, sent_at, entries) -> list[dict]:
    """Pointages faits sans réseau, dans l'ordre. L'heure de l'appareil n'est pas crue : son écart
    avec le serveur, mesuré à l'envoi, corrige chaque ligne et reste inscrit."""
    now, private = timezone.now(), _private(terminal)
    drift = now - sent_at
    done = []
    for row in entries:
        known = TimeEntry.objects.filter(idempotency_key=row["id"]).exists()
        found = None if known else _open(private, row)
        status = RECEIVED if known else REFUSED
        if found and found["kind"] != Kind.CANCEL:
            status = _receive_one(terminal, row["id"], found, drift, now)
        done.append({"id": row["id"], "status": status})
    return done


def _receive_one(terminal, key, found, drift, now) -> str:
    employee, _, refusal = verify(terminal, found["number"], found["code"])
    if refusal is not None:
        # Bloqué cinq minutes : la tablette renverra. Tout autre refus est définitif.
        if refusal.detail.code == BLOCKED:
            return WAITING
        _tell_refused(terminal, found)
        return REFUSED
    at = min(found["at"] + drift, now)
    with transaction.atomic():
        common.locked(Employee, employee.pk)
        if _known(employee, key, found["kind"], at) is None:
            _write(
                terminal,
                employee,
                kind=found["kind"],
                key=key,
                at=at,
                received_at=now,
                device_at=found["at"],
                drift_seconds=int(drift.total_seconds()),
                offline=True,
            )
    return RECEIVED


def _tell_refused(terminal, found) -> None:
    """Aucune heure n'est inventée : le chef de la personne vérifie et corrige."""
    employee = _numbered(found["number"])
    if employee is None:
        return
    audit.record(
        "time_entry.refuse",
        employee,
        after={"terminal": terminal.name, "device_at": found["at"].isoformat()},
    )
    home = assignments.pick(
        employee.assignments.select_related("department__manager"), common.today()
    )
    timesheets.tell_chief(
        home.department,
        employee,
        "clock_refused",
        name=str(employee),
    )

"""Reprise d'anciens accords : chacun avec sa date et son origine, sinon refusé (5.2, 15.1)."""

import datetime

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, csv_files
from apps.socle.models import Customer, CustomerContact

from ..models import Channel, ConsentEvent, Decision, Method, Purpose
from . import consents, contacts

MAX_BYTES = 2 * 1024 * 1024
MAX_LINES = 5000
HEADERS = {
    "contact": ("contact", "e-mail", "email", "téléphone", "telephone"),
    "channel": ("canal",),
    "purpose": ("usage",),
    "date": ("date", "date de l'accord"),
    "origin": ("origine", "origine de l'accord", "source"),
}
STATUSES = READY, ERROR = "a_reprendre", "refuse"
CODE = "IMPORT_INVALIDE"


def _date(raw) -> datetime.date:
    for pattern in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise Refused(f"Date illisible : {raw or 'vide'}.")


def _event(cells, establishment, user_id) -> ConsentEvent:
    day, today = _date(cells["date"]), timezone.localdate()
    if day > today:
        raise Refused("La date de l'accord est dans l'avenir.")
    if not cells["origin"]:
        raise Refused("L'origine de l'accord manque.")
    channel, purpose = cells["channel"].lower(), cells["purpose"].lower()
    if channel not in Channel.values:
        raise Refused(f"Canal inconnu : {cells['channel'] or 'vide'}.")
    if purpose not in Purpose.values:
        raise Refused(f"Usage inconnu : {cells['purpose'] or 'vide'}.")
    value = contacts.normalised(cells["contact"])
    kind = contacts.EMAIL if "@" in value else contacts.PHONE
    if channel not in contacts.CHANNELS[kind]:
        raise Refused("Ce canal ne correspond pas à ce contact.")
    owners = list(
        CustomerContact.objects.filter(
            channel=kind, value=value, customer__status=Customer.Status.ACTIVE
        ).values_list("customer_id", flat=True)
    )
    if len(owners) != 1:
        raise Refused(
            "Aucun client actif ne porte ce contact."
            if not owners
            else "Plusieurs clients portent ce contact."
        )
    customer = contacts.reachable(owners[0])
    hashed = contacts.digest(value)
    # Une opposition vaut contre tout import, quelle que soit la société (RG-ACC-05).
    if consents.opposed([hashed], channel=channel, purpose=purpose):
        raise Refused("Ce contact est dans la liste d'opposition.")
    key = consents.Key(hashed, channel, purpose, establishment.legal_entity_id)
    zone = timezone.get_current_timezone()
    given = datetime.datetime.combine(day, datetime.time.min, tzinfo=zone)
    known = consents.latest(contacts.family(customer), contact_hash=hashed).get(key)
    if known is not None and known.occurred_at >= given:
        raise Refused("Une décision plus récente est déjà enregistrée.")
    return ConsentEvent.objects.create(
        customer=customer,
        contact_hash=hashed,
        channel=channel,
        purpose=purpose,
        legal_entity_id=establishment.legal_entity_id,
        decision=Decision.GRANTED,
        method=Method.IMPORT,
        establishment=establishment,
        collected_by_id=user_id,
        note=cells["origin"][:200],
        occurred_at=given,
    )


def _lines(content) -> list[tuple[int, dict]]:
    if len(content) > MAX_BYTES:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code=CODE)
    rows = csv_files.rows(content)
    columns = csv_files.columns(rows[0], HEADERS) if rows else {}
    missing = [HEADERS[name][0] for name in HEADERS if name not in columns]
    if missing:
        raise Refused(f"Colonnes manquantes : {', '.join(missing)}.", code=CODE)
    lines = [
        (
            number,
            {name: row[rank].strip() if rank < len(row) else "" for name, rank in columns.items()},
        )
        for number, row in enumerate(rows[1:], start=2)
        if any(cell.strip() for cell in row)
    ]
    if not lines or len(lines) > MAX_LINES:
        raise Refused(f"Le fichier doit contenir de 1 à {MAX_LINES} accords.", code=CODE)
    return lines


class _Simulated(Exception):
    pass


def run(content, *, establishment_id, user_id, confirm=False) -> list[dict]:
    """[{"line", "contact", "status", "message"}]. Sans `confirm`, rien n'est gardé."""
    report = []
    try:
        with transaction.atomic():
            establishment = Establishment.objects.get(pk=establishment_id)
            for number, cells in _lines(content):
                status, message = READY, ""
                try:
                    with transaction.atomic():
                        _event(cells, establishment, user_id)
                except Refused as error:
                    status, message = ERROR, str(error.detail)
                report.append(
                    {
                        "line": number,
                        "contact": cells["contact"],
                        "status": status,
                        "message": message,
                    }
                )
            if not confirm:
                raise _Simulated
            taken = sum(row["status"] == READY for row in report)
            audit.record("contact_consent.import", establishment, after={"taken": taken})
    except _Simulated:
        pass
    return report

"""Avis publiés sur Internet : saisis ou importés d'un fichier (9.3).

Nodinno ne lit aucune plateforme en version 1. Un avis ne se rattache à un client que si la personne
qui le saisit en est certaine ; un import ne rattache donc rien.
"""

import datetime
import hashlib
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, F
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, csv_files, events
from apps.socle.services import customers

from ..models import Review
from . import letters

SCALES = [5, 10]
MAX_BYTES, MAX_LINES = 2 * 1024 * 1024, 2000
CODE = "IMPORT_INVALIDE"
NEW, KNOWN, ERROR = STATUSES = ["a_ajouter", "deja_connu", "refuse"]
HEADERS = {
    "platform": ("plateforme", "site"),
    "published_on": ("date",),
    "rating": ("note",),
    "scale": ("sur", "échelle", "echelle"),
    "body": ("texte", "avis", "commentaire"),
    "url": ("lien",),
    "author": ("auteur",),
    "answer": ("réponse", "reponse"),
}
REQUIRED = ("platform", "published_on", "rating")


def negative(row) -> bool:
    """Le même seuil que le questionnaire : six sur dix, ou moins."""
    return bool(row.body) and row.complaint_id is None and row.rating * 10 <= 6 * row.scale


def _digest(values) -> str:
    said = [
        values["platform"].casefold(),
        values["published_on"].isoformat(),
        f"{values['rating']:.1f}/{values['scale']}",
        values["author"].casefold(),
        " ".join(values["body"].split()),
        values["url"],
    ]
    return hashlib.sha256("\x1f".join(said).encode()).hexdigest()


def _checked(data) -> dict:
    values = {
        "platform": " ".join(data["platform"].split()),
        "published_on": data["published_on"],
        "rating": data["rating"],
        "scale": data["scale"],
        "author": " ".join(data.get("author", "").split()),
        "body": data.get("body", "").strip(),
        "url": data.get("url", "").strip(),
    }
    if not values["platform"]:
        raise Refused("Dites sur quelle plateforme.", code="PLATEFORME_OBLIGATOIRE")
    if values["published_on"] > timezone.localdate():
        raise Refused("La date de l'avis est dans l'avenir.", code="DATE_IMPOSSIBLE")
    if values["scale"] not in SCALES or not 0 <= values["rating"] <= values["scale"]:
        raise Refused("La note va de 0 à 5, ou de 0 à 10.", code="NOTE_INVALIDE")
    if values["url"] and not letters.link_ok(values["url"]):
        raise Refused(
            "Un lien commence par https:// et mène à un site public.", code="LIEN_INVALIDE"
        )
    return {**values, "digest": _digest(values)}


def _add(establishment_id, values, **more) -> Review:
    return Review.objects.create(
        establishment_id=establishment_id, added_by_id=current().user_id, **values, **more
    )


def create(establishment_id, data) -> Review:
    values = _checked(data)
    customer = customers.resolve(data["customer_id"]) if data.get("customer_id") else None
    try:
        with transaction.atomic():
            row = _add(establishment_id, values, customer=customer)
            audit.record("guest_review.create", row, after={"platform": row.platform})
            events.emit("crm.changed")
    except IntegrityError:
        raise Refused("Cet avis est déjà enregistré.", code="AVIS_EXISTANT") from None
    return row


def answer(pk, *, body, answered_on) -> Review:
    """La réponse publiée par l'hôtel, notée ici ; Nodinno ne la publie pas."""
    body = body.strip()
    if not body:
        raise Refused("Écrivez la réponse publiée.", code="TEXTE_OBLIGATOIRE")
    if answered_on > timezone.localdate():
        raise Refused("La date de la réponse est dans l'avenir.", code="DATE_IMPOSSIBLE")
    with transaction.atomic():
        row = Review.objects.select_for_update().get(pk=pk)
        if answered_on < row.published_on:
            raise Refused("La réponse ne précède pas l'avis.", code="DATE_IMPOSSIBLE")
        row.answer, row.answered_on = body, answered_on
        row.save()
        audit.record("guest_review.answer", row, after={"answered_on": answered_on.isoformat()})
        events.emit("crm.changed")
    return row


def listing(establishment_id, *, platform="", waiting=False):
    rows = Review.objects.filter(establishment=establishment_id)
    if platform:
        rows = rows.filter(platform__iexact=platform)
    if waiting:
        rows = rows.filter(answer="", hidden_at=None)
    return rows.select_related("customer", "complaint").order_by("-published_on", "-created_at")


def summary(establishment_id) -> list[dict]:
    """Par plateforme et par échelle : une note sur 5 ne se mêle pas à une note sur 10."""
    rows = Review.objects.filter(establishment=establishment_id).order_by()
    return [
        {**row, "average": round(row["average"], 1)}
        for row in rows.values("platform", "scale")
        .annotate(count=Count("pk"), average=Avg(F("rating")))
        .order_by("platform", "scale")
    ]


# Import.


def _day(raw) -> datetime.date:
    for pattern in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise Refused(f"Date illisible : {raw or 'vide'}.")


def _number(raw, what) -> Decimal:
    try:
        return csv_files.decimal(raw).quantize(Decimal("0.1"))
    except ValueError, ArithmeticError:
        raise Refused(f"{what} illisible : {raw or 'vide'}.") from None


def _read(cells) -> dict:
    limits = {"platform": 40, "body": 4000, "url": 500, "author": 100, "answer": 4000}
    for name, longest in limits.items():
        if len(cells[name]) > longest:
            raise Refused(f"{HEADERS[name][0].capitalize()} : {longest} caractères au plus.")
    return _checked(
        {
            **cells,
            "published_on": _day(cells["published_on"]),
            "rating": _number(cells["rating"], "Note"),
            "scale": int(_number(cells["scale"], "Échelle")) if cells["scale"] else 5,
        }
    )


def _lines(content) -> list:
    if len(content) > MAX_BYTES:
        raise Refused("Fichier trop volumineux (2 Mo au plus).", code=CODE)
    rows = csv_files.rows(content)
    columns = csv_files.columns(rows[0], HEADERS) if rows else {}
    missing = [HEADERS[name][0] for name in REQUIRED if name not in columns]
    if missing:
        raise Refused(f"Colonnes manquantes : {', '.join(missing)}.", code=CODE)
    lines = [
        (
            number,
            {
                name: row[columns[name]].strip()
                if name in columns and columns[name] < len(row)
                else ""
                for name in HEADERS
            },
        )
        for number, row in enumerate(rows[1:], start=2)
        if any(cell.strip() for cell in row)
    ]
    if not lines or len(lines) > MAX_LINES:
        raise Refused(f"Le fichier doit contenir de 1 à {MAX_LINES} avis.", code=CODE)
    return lines


def load(establishment_id, content, *, confirm=False) -> list[dict]:
    """[{line, platform, status, message}]. Sans `confirm`, rien n'est gardé ; une ligne refusée
    n'empêche pas les autres."""
    report, ready = [], {}
    known = set(
        Review.objects.filter(establishment=establishment_id).values_list("digest", flat=True)
    )
    for number, cells in _lines(content):
        said = {"line": number, "platform": cells["platform"][:40], "message": ""}
        try:
            values = _read(cells)
        except Refused as error:
            report.append({**said, "status": ERROR, "message": str(error.detail)})
            continue
        if values["digest"] in known:
            report.append({**said, "status": KNOWN})
            continue
        known.add(values["digest"])
        # Sa date n'est pas dans le fichier : elle reste inconnue.
        ready[number] = (values, {"answer": cells["answer"]})
        report.append({**said, "status": NEW})
    if confirm and ready:
        with transaction.atomic():
            for values, more in ready.values():
                last = _add(establishment_id, values, **more)
            audit.record("guest_review.import", last, after={"count": len(ready)})
            events.emit("crm.changed")
    return report


def merged(keep, drop) -> None:
    Review.objects.filter(customer=drop).update(customer=keep)


def anonymised(customer) -> None:
    Review.objects.filter(customer=customer).update(customer=None, author="", body="", answer="")

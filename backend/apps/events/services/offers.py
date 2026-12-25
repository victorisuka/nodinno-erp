"""Ce qui sert à préparer un devis : prestations, forfaits, conditions du contrat (E210).

Rien n'est livré d'avance : prix, barème d'annulation et textes sont ceux de l'établissement.
"""

from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.models import SalesFamily

from ..models import LineFamily, ListStatus, Package, PackageLine, Service, Terms
from . import common

HUNDRED = Decimal(100)
SIGNATURE, BEFORE = "signature", "avant"
DEPOSIT, PERCENT = "acompte", "pourcentage"
FURTHEST = 3650


def of_place(model, establishment_id, *, archived=False):
    rows = model.objects.filter(establishment_id=establishment_id)
    return rows if archived else rows.filter(status=ListStatus.ACTIVE)


def sales_family(code) -> str:
    """La famille de vente décide des taxes : elle doit exister dans le Socle."""
    if not SalesFamily.objects.filter(code=code).exists():
        raise Refused("Choisissez une famille de vente connue.", code="FAMILLE_INCONNUE")
    return code


def archive(model, pk, *, expected_version, archived) -> None:
    status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
    with transaction.atomic():
        row = common.locked(model, pk, expected_version)
        if model is Service and archived:
            used = Package.objects.filter(lines__service=row, status=ListStatus.ACTIVE).first()
            if used:
                raise Refused(
                    f"Le forfait « {used.name} » contient cette prestation.",
                    code="ELEMENT_UTILISE",
                )
        changes = {"status": status}
        if model is Terms and archived:
            changes["is_default"] = False
        common.apply(row, changes, action=f"event_{model._meta.model_name}.status")


def _write(model, establishment_id, pk, expected_version, clean, duplicate):
    action = f"event_{model._meta.model_name}"
    if pk is None:
        row = model(establishment_id=establishment_id, **clean)
        common.save(row, duplicate)
        audit.record(
            f"{action}.create",
            row,
            after={key: common.plain(value) for key, value in clean.items()},
        )
        common.changed()
        return row
    row = common.locked(model, pk, expected_version)
    common.apply(row, clean, action=f"{action}.edit", duplicate=duplicate)
    return row


def save_service(establishment_id, pk=None, *, expected_version=None, **values) -> Service:
    with transaction.atomic():
        clean = {
            "family": LineFamily(values["family"]).value,
            "label": common.needed(
                values["label"], "Donnez un nom à la prestation.", "NOM_OBLIGATOIRE"
            ),
            "per_person": values["per_person"],
            "unit_price": values["unit_price"],
            "sales_family": sales_family(values["sales_family"]),
            "cost": values.get("cost"),
        }
        return _write(
            Service,
            establishment_id,
            pk,
            expected_version,
            clean,
            "Une prestation porte déjà ce nom.",
        )


def save_package(establishment_id, pk=None, *, name, lines, expected_version=None) -> Package:
    with transaction.atomic():
        name = common.needed(name, "Donnez un nom au forfait.", "NOM_OBLIGATOIRE")
        if not lines:
            raise Refused("Un forfait contient au moins une prestation.", code="FORFAIT_VIDE")
        known = {s.pk: s for s in of_place(Service, establishment_id)}
        if any(line["service_id"] not in known for line in lines):
            raise Refused("Prestation inconnue ou archivée.", code="ELEMENT_INCONNU")
        row = _write(
            Package,
            establishment_id,
            pk,
            expected_version,
            {"name": name},
            "Un forfait porte déjà ce nom.",
        )
        row.lines.all().delete()
        for position, line in enumerate(lines, start=1):
            PackageLine.objects.create(
                package=row,
                position=position,
                service_id=line["service_id"],
                quantity=line["quantity"],
                unit_price=line.get("unit_price"),
            )
        audit.record(
            "event_package.lines",
            row,
            after={"lines": [f"{known[x['service_id']].label} × {x['quantity']}" for x in lines]},
        )
    return row


def _schedule(rows) -> list[dict]:
    """Acomptes demandés avant l'événement ; le reste se règle après."""
    clean, days = [], None
    for row in rows:
        percent, first = Decimal(row["percent"]), row["moment"] == SIGNATURE
        ahead = None if first else row.get("days")
        if not 0 < percent <= HUNDRED:
            raise Refused("La part d'un acompte va de 0 à 100 %.", code="ECHEANCIER_INVALIDE")
        if not first and not ahead:
            raise Refused(
                "Dites combien de jours avant l'événement cet acompte est dû.",
                code="ECHEANCIER_INVALIDE",
            )
        if (first and clean) or (days is not None and ahead is not None and ahead >= days):
            raise Refused(
                "Rangez les acomptes du premier au dernier : la signature d'abord.",
                code="ECHEANCIER_INVALIDE",
            )
        days = ahead if ahead is not None else days
        clean.append(
            {"percent": f"{percent.normalize():f}", "moment": row["moment"], "days": ahead}
        )
    if sum(Decimal(row["percent"]) for row in clean) > HUNDRED:
        raise Refused("Les acomptes dépassent 100 % du devis.", code="ECHEANCIER_INVALIDE")
    return clean


def _cancellation(rows, schedule) -> list[dict]:
    """Barème : chaque tranche commence à un nombre de jours avant l'événement ; la dernière
    commence à zéro, pour qu'aucune date ne reste sans règle."""
    clean = []
    for row in rows:
        kind, percent = row["kind"], Decimal(row.get("percent") or 0)
        if kind == DEPOSIT and not schedule:
            raise Refused(
                "Le barème retient le premier acompte, mais l'échéancier n'en demande pas.",
                code="BAREME_INVALIDE",
            )
        if not 0 <= percent <= HUNDRED:
            raise Refused("Une pénalité va de 0 à 100 %.", code="BAREME_INVALIDE")
        if clean and row["from_days"] >= clean[-1]["from_days"]:
            raise Refused(
                "Rangez les tranches de la plus lointaine à la plus proche.", code="BAREME_INVALIDE"
            )
        clean.append(
            {
                "from_days": row["from_days"],
                "kind": kind,
                "percent": f"{percent.normalize():f}" if kind == PERCENT else None,
            }
        )
    if not clean or clean[-1]["from_days"] != 0:
        raise Refused(
            "Le barème d'annulation va jusqu'au jour de l'événement : ajoutez une tranche qui"
            " commence à 0 jour.",
            code="BAREME_INVALIDE",
        )
    return clean


def save_terms(establishment_id, pk=None, *, expected_version=None, **values) -> Terms:
    with transaction.atomic():
        schedule = _schedule(values["schedule"])
        others = Terms.objects.filter(establishment_id=establishment_id, is_default=True)
        # Les premières conditions sont celles des prochains devis.
        chosen = values["is_default"] or not others.exclude(pk=pk).exists()
        if chosen:
            others.exclude(pk=pk).update(is_default=False)
        clean = {
            "name": common.needed(
                values["name"], "Donnez un nom à ces conditions.", "NOM_OBLIGATOIRE"
            ),
            "is_default": chosen,
            "schedule": schedule,
            "cancellation": _cancellation(values["cancellation"], schedule),
            "rules": common.text(values.get("rules")),
            "conditions": common.text(values.get("conditions")),
        }
        return _write(
            Terms,
            establishment_id,
            pk,
            expected_version,
            clean,
            "Des conditions portent déjà ce nom.",
        )


def copy_of(terms) -> dict:
    """Ce que le devis envoyé garde : la suite des réglages ne le touche plus (RG-DVS-06)."""
    return {
        "name": terms.name,
        "schedule": terms.schedule,
        "cancellation": terms.cancellation,
        "rules": terms.rules,
        "conditions": terms.conditions,
    }

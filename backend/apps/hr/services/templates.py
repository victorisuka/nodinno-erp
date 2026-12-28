"""Modèles de documents : un texte par pays et par type, rempli à la demande (14.2).

Aucun modèle n'est fourni. Le document rempli n'est pas conservé : on l'imprime, on le signe, puis
la version signée se joint au contrat.
"""

import re

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import DocumentTemplate
from . import assignments, common, contracts, private, social

Target = DocumentTemplate.Target
MARK = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
PRIVATE = "employee.view_private"
PERSONAL = ("naissance", "adresse", "nationalite", "piece_identite", "affiliation_sociale")
GENERAL = (
    "salarie", "matricule", "employeur", "adresse_employeur", "identifiants_employeur", "date",
    "etablissement", "service", "type", "debut",
)  # fmt: skip
TERMS = (
    "fonction", "categorie", "terme", "motif", "essai", "heures", "jours", "salaire",
)  # fmt: skip
AMENDMENT = ("effet", "objet", "ancienne_fonction", "anciennes_heures", "anciens_jours")
KINDS = {
    "duree_indeterminee": "Contrat à durée indéterminée",
    "duree_determinee": "Contrat à durée déterminée",
    "journalier": "Contrat journalier",
    "stage": "Stage",
    "apprentissage": "Apprentissage",
}
ENDINGS = {
    "terme": "arrivée du terme",
    "demission": "démission",
    "licenciement": "licenciement",
    "commun_accord": "commun accord",
    "fin_essai": "fin de la période d'essai",
    "retraite": "retraite",
    "deces": "décès",
}
FREQUENCIES = {"mois": "mois", "semaine": "semaine", "jour": "jour", "heure": "heure"}


MORE = {Target.AMENDMENT: AMENDMENT, Target.END: ("fin", "motif_fin")}


def fields(target) -> tuple:
    return GENERAL + TERMS + PERSONAL + MORE.get(target, ())


def used(body) -> set[str]:
    return set(MARK.findall(body))


def save(*, target, title, body, expected_version=0) -> DocumentTemplate:
    title = common.needed(title, "Donnez un titre au document.")
    body = common.needed(body, "Écrivez le texte du modèle.", "TEXTE_OBLIGATOIRE")
    country = social.country()
    unknown = sorted(used(body) - set(fields(target)))
    if unknown:
        raise Refused(f"Champ inconnu : {{{{{unknown[0]}}}}}.", code="CHAMP_INCONNU")
    with transaction.atomic():
        row = DocumentTemplate.objects.select_for_update().filter(country=country, target=target)
        row = row.first() or DocumentTemplate(country=country, target=target, version=0)
        if row.version != expected_version:
            raise common.VersionConflict
        row.title, row.body = title, body
        row.version += 1
        common.save(row, "Ce modèle vient d'être créé par une autre personne.", "MODELE_EXISTANT")
        audit.record("hr_template.edit", row, after={"country": country, "target": target})
        common.changed()
    return row


def of(country, target) -> DocumentTemplate:
    row = DocumentTemplate.objects.filter(country=country, target=target).first()
    if row is None:
        raise Refused(
            "Aucun modèle n'est écrit pour ce document : ajoutez-le dans les réglages RH.",
            code="MODELE_MANQUANT",
        )
    return row


def _day(value) -> str:
    return value.strftime("%d/%m/%Y") if value else ""


def _number(value) -> str:
    return f"{value.normalize():f}".replace(".", ",") if value is not None else ""


def _salary(version) -> str:
    value = contracts.salary(version)
    if value is None:
        return ""
    whole, _, cents = value["amount"].partition(".")
    amount = f"{int(whole):,}".replace(",", " ") + (f",{cents}" if cents.strip("0") else "")
    return f"{amount} {value['currency']} par {FREQUENCIES[value['frequency']]}"


def _personal(employee) -> dict:
    data = private.read(employee)
    born = data["birth_date"]
    return {
        "naissance": "/".join(reversed(born.split("-"))) if born else "",
        "adresse": data["address"],
        "nationalite": data["nationality"],
        "piece_identite": " ".join(
            v for v in (data["document_type"], data["document_number"]) if v
        ),
        "affiliation_sociale": data["social_number"],
    }


def _identifiers(entity) -> str:
    return ", ".join(
        f"{item.get('type', '')} : {item.get('value', '')}"
        for item in entity.legal_identifiers
        if isinstance(item, dict)
    )


def fill(template, contract, version) -> str:
    """Texte rempli. Un champ sensible n'est lu, et journalisé, que si le
    modèle le demande."""
    asked, employee, entity = used(template.body), contract.employee, contract.legal_entity
    place = assignments.pick(
        employee.assignments.select_related("department", "establishment"), common.today()
    )
    trial = contract.trial_length
    values = {
        "salarie": str(employee),
        "matricule": employee.number,
        "employeur": f"{entity.legal_name} {entity.legal_form}".strip(),
        "adresse_employeur": entity.head_office_address,
        "identifiants_employeur": _identifiers(entity),
        "date": _day(common.today()),
        "etablissement": place.establishment.name if place else "",
        "service": place.department.name if place else "",
        "type": KINDS[contract.kind],
        "debut": _day(contract.starts_on),
        "terme": _day(contracts.last_day(contract)),
        "motif": contract.reason,
        "essai": f"{trial} {contract.trial_unit}, jusqu'au {_day(contract.trial_ends_on)}"
        if trial
        else "",
        "fonction": version.position.name,
        "categorie": version.category,
        "heures": _number(version.weekly_hours),
        "jours": _number(version.weekly_days),
        "fin": _day(contracts.last_day(contract)),
        "motif_fin": ENDINGS.get(contract.end_reason, ""),
    }
    if version.number > 1:
        before = contract.versions.select_related("position").get(number=version.number - 1)
        values |= {
            "effet": _day(version.effective_on),
            "objet": version.reason,
            "ancienne_fonction": before.position.name,
            "anciennes_heures": _number(before.weekly_hours),
            "anciens_jours": _number(before.weekly_days),
        }
    if "salaire" in asked:
        values["salaire"] = _salary(version)
    if asked & set(PERSONAL):
        values |= _personal(employee)
    # Un champ vide se remplit à la main : mieux vaut un blanc visible qu'un oubli.
    return MARK.sub(lambda m: values.get(m[1]) or "……………………", template.body)


def needs(template) -> list[str]:
    """Droits exigés par les champs du modèle, en plus de la lecture du contrat."""
    asked = used(template.body)
    found = [contracts.SALARY] if "salaire" in asked else []
    return found + ([PRIVATE] if asked & set(PERSONAL) else [])

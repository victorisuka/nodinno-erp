"""Paramètres hérités : plateforme, organisation, établissement (spécifications CORE, 3.9).

La valeur la plus proche gagne (RG-PAR-01), sauf si un niveau supérieur l'a verrouillée
(RG-PAR-02). Une règle de sécurité peut être durcie, jamais assouplie (RG-PAR-05).
"""

import hashlib
import re
from decimal import Decimal

from django.db import transaction

from .. import catalogue
from ..errors_identity import Refused
from ..manifest import ESTABLISHMENT_LEVEL, ORGANISATION_LEVEL, PLATFORM_LEVEL
from ..models import Establishment, PlatformSetting, SettingValue
from . import audit, mfa, modules

DEFAULT = "defaut"
MASK = "••••"


def definition(key):
    found = catalogue.SETTINGS.get(key)
    if found is None:
        raise Refused(f"Paramètre inconnu : {key}", code="PARAMETRE_INCONNU")
    return found


def _stricter(setting, first, second):
    return max(first, second) if setting.stricter == "higher" else min(first, second)


def _decimal(setting, value, invalid) -> None:
    """Nombre gardé en texte, sans arrondi binaire ; vide : personne ne l'a fixé."""
    if not isinstance(value, str):
        raise invalid("nombre attendu.")
    if value == "":
        return
    if not re.fullmatch(r"\d{1,14}(\.\d{1,4})?", value, re.ASCII):
        raise invalid("nombre attendu, avec un point et quatre décimales au plus.")
    if setting.minimum is not None and Decimal(value) < setting.minimum:
        raise invalid(f"au moins {setting.minimum}.")
    if setting.maximum is not None and Decimal(value) > setting.maximum:
        raise invalid(f"au plus {setting.maximum}.")


def validate(setting, value):
    """Valeur du bon type et dans les bornes (RG-PAR-03)."""

    def invalid(message):
        return Refused(f"{setting.key} : {message}", code="PARAMETRE_INVALIDE")

    if setting.type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise invalid("nombre entier attendu.")
        if setting.minimum is not None and value < setting.minimum:
            raise invalid(f"au moins {setting.minimum}.")
        if setting.maximum is not None and value > setting.maximum:
            raise invalid(f"au plus {setting.maximum}.")
    elif setting.type == "decimal":
        _decimal(setting, value, invalid)
    elif setting.type == "boolean":
        if not isinstance(value, bool):
            raise invalid("oui ou non attendu.")
    elif setting.type == "choice":
        if value not in setting.choices:
            raise invalid("valeur non proposée.")
    elif setting.type in ("text", "secret"):
        if not isinstance(value, str):
            raise invalid("texte attendu.")
        if setting.maximum is not None and len(value) > setting.maximum:
            raise invalid(f"{setting.maximum} caractères au plus.")
    return value


def _stored(setting, value):
    """Un secret est chiffré et jamais réaffiché ; on garde son empreinte pour l'audit."""
    if setting.type != "secret":
        return value
    return {"chiffre": mfa._fernet().encrypt(value.encode()).decode()}


def _read(setting, stored):
    if setting.type != "secret":
        return stored
    return mfa._fernet().decrypt(stored["chiffre"].encode()).decode()


def _layers(establishment_id):
    keys = list(catalogue.SETTINGS)
    platform = {row.key: row for row in PlatformSetting.objects.filter(key__in=keys)}
    organisation = {
        row.key: row for row in SettingValue.objects.filter(establishment=None, key__in=keys)
    }
    layers = [(PLATFORM_LEVEL, platform), (ORGANISATION_LEVEL, organisation)]
    if establishment_id is not None:
        local = SettingValue.objects.filter(establishment_id=establishment_id, key__in=keys)
        layers.append((ESTABLISHMENT_LEVEL, {row.key: row for row in local}))
    return layers


def _resolve(setting, layers, stop_before=None):
    """Valeur effective, son origine et le niveau qui la verrouille."""
    value, origin, locked_by = setting.default, DEFAULT, None
    for level, rows in layers:
        if level == stop_before:
            break
        row = rows.get(setting.key)
        if row is None or level not in setting.levels:
            continue
        own = _read(setting, row.value)
        candidate = _stricter(setting, value, own) if setting.stricter else own
        if candidate != value or origin == DEFAULT:
            value, origin = candidate, level if candidate == own else origin
        if row.is_locked:
            locked_by = level
            break
    return value, origin, locked_by


def get(key, establishment_id=None):
    """Valeur effective d'un paramètre, dans le contexte de l'organisation."""
    setting = definition(key)
    return _resolve(setting, _layers(establishment_id))[0]


def _visible(level, establishment):
    """Paramètres du CORE et des modules souscrits (organisation) ou utilisables (lieu)."""
    now = modules.situation(fresh=True)
    for setting in catalogue.SETTINGS.values():
        if level not in setting.levels:
            continue
        if setting.module not in (catalogue.CORE, catalogue.SHARED):
            if establishment is None:
                subscription = now.subscriptions.get(setting.module)
                if subscription is None:
                    continue
            elif now.state(establishment.pk, setting.module) not in modules.LIVE:
                continue
        yield setting


def listing(level, establishment=None) -> list[dict]:
    layers = _layers(establishment.pk if establishment else None)
    own_rows = layers[-1][1]
    rows = []
    for setting in _visible(level, establishment):
        value, origin, locked_by = _resolve(setting, layers)
        own = own_rows.get(setting.key)
        secret = setting.type == "secret"
        rows.append(
            {
                "key": setting.key,
                "module": setting.module,
                "label": setting.label,
                "type": setting.type,
                "default": None if secret else setting.default,
                "minimum": setting.minimum,
                "maximum": setting.maximum,
                "choices": list(setting.choices),
                "stricter": setting.stricter,
                "levels": list(setting.levels),
                "value": (MASK if value else "") if secret else value,
                "origin": origin,
                "own": None if own is None else (MASK if secret else _read(setting, own.value)),
                "locked": bool(own and own.is_locked),
                "locked_above": locked_by is not None and locked_by != level,
            }
        )
    return rows


def _masked(setting, value):
    if value is None or setting.type != "secret":
        return value
    return f"{MASK} ({hashlib.sha256(value.encode()).hexdigest()[:8]})"


def update(level, *, values=None, locks=None, establishment=None) -> None:
    """`values` : clé -> valeur, ou None pour revenir à la valeur héritée."""
    values, locks = values or {}, locks or {}
    if level == ESTABLISHMENT_LEVEL and locks:
        raise Refused("Un verrou se pose au niveau de l'organisation.")
    allowed = {s.key for s in _visible(level, establishment)}
    with transaction.atomic():
        if establishment is not None:
            Establishment.objects.select_for_update().get(pk=establishment.pk)
        layers = _layers(establishment.pk if establishment else None)
        for key in {*values, *locks}:
            setting = definition(key)
            if key not in allowed:
                raise Refused(f"{key} ne se règle pas à ce niveau.", code="PARAMETRE_INCONNU")
            inherited, _, locked_by = _resolve(setting, layers, stop_before=level)
            if locked_by is not None:
                raise Refused(f"{key} est verrouillé par un niveau supérieur.")
            row = SettingValue.objects.filter(key=key, establishment=establishment).first()
            before = None if row is None else _masked(setting, _read(setting, row.value))
            if key in values:
                value = values[key]
                if value is None:
                    if row is not None and not locks.get(key):
                        row.delete()
                        row = None
                else:
                    validate(setting, value)
                    if setting.stricter and _stricter(setting, inherited, value) != value:
                        raise Refused(
                            f"{key} : une règle de sécurité se durcit, jamais ne s'assouplit.",
                            code="PARAMETRE_TROP_SOUPLE",
                        )
                    row = row or SettingValue(key=key, establishment=establishment)
                    row.value = _stored(setting, value)
                    row.save()
            if key in locks:
                if row is None:
                    raise Refused(f"Donnez une valeur à {key} avant de la verrouiller.")
                row.is_locked = locks[key]
                row.save()
            after = None if row is None else _masked(setting, _read(setting, row.value))
            audit.record(
                "setting.edit",
                establishment or _organisation_marker(),
                before={"key": key, "value": before},
                after={"key": key, "value": after, "locked": bool(row and row.is_locked)},
            )


def _organisation_marker():
    from ..context import current
    from ..models import Organisation

    return Organisation.objects.get(pk=current().organisation_id)


def set_platform(key, value, *, locked=False) -> None:
    """Réservé à la plateforme (commande, puis console au lot 6)."""
    setting = definition(key)
    if PLATFORM_LEVEL not in setting.levels:
        raise Refused(f"{key} ne se règle pas au niveau de la plateforme.")
    validate(setting, value)
    PlatformSetting.objects.update_or_create(
        key=key, defaults={"value": _stored(setting, value), "is_locked": locked}
    )

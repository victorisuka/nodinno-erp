"""Programme de fidélité : règles et règlement datés, établissements participants (section 8).

Aucun chiffre n'est appliqué d'office. Le brouillon part des propositions des spécifications ;
rien ne vaut avant sa publication, qui exige le règlement écrit par l'organisation.
"""

import datetime
import uuid
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, events, modules
from apps.core.services import rights as access
from apps.core.services.legal_entities import VersionConflict
from apps.events.services import account as feasts
from apps.events.services import outcome
from apps.pms.services import history as hotel
from apps.pms.services import reservations
from apps.pms.services.pricing import ROOM_FAMILY
from apps.socle.services import history as pieces

from ..models import LoyaltyAccount, LoyaltyHouse, LoyaltyProgram, LoyaltyVersion
from . import measures, tastes

MANAGE = "loyalty_program.manage"
NOTICE = datetime.timedelta(days=60)
STATES = ["brouillon", "a_venir", "actif", "termine"]
MAX_LEVELS, MAX_BENEFITS = 6, 8
EVENT_SALES = [feasts.ORIGIN]
# Pénalités d'annulation : elles ne récompensent personne.
NEVER = [reservations.PENALTY_ORIGIN, outcome.PENALTY_ORIGIN]
RULES = ("base_rate", "point_value", "families", "excluded_sources", "exclude_events")
FIELDS = (*RULES, "expiry_months", "approval_over", "levels", "terms")

# Tableau 8.2 et réglages 8.1 : des exemples à revoir avant de publier.
EXAMPLES = [
    ("Classique", "Classic", None, None, "1", [], []),
    (
        "Argent", "Silver", 10, 1000, "1.25",
        ["Départ tardif selon disponibilité", "Boisson d'accueil"],
        ["Late check-out, subject to availability", "Welcome drink"],
    ),
    (
        "Or", "Gold", 25, 3000, "1.5",
        ["Surclassement selon disponibilité", "Petit déjeuner offert"],
        ["Upgrade, subject to availability", "Free breakfast"],
    ),
]  # fmt: skip
INCLUDED = {ROOM_FAMILY, "restauration", "boissons", "blanchisserie"}


def everywhere(rights) -> None:
    """Le programme vaut pour tout le groupe : on le règle avec le droit partout."""
    if rights.scope(MANAGE) != access.EVERYWHERE:
        raise Refused(
            "Il faut le droit de régler le programme dans tous les établissements.",
            code="DROIT_INSUFFISANT",
        )


def _changed(row, action, **after) -> None:
    audit.record(f"loyalty_program.{action}", row, after=after)
    events.emit("crm.changed")


# Lire.


def one() -> LoyaltyProgram | None:
    return LoyaltyProgram.objects.first()


def published():
    return LoyaltyVersion.objects.filter(number__gt=0)


def in_force(day) -> LoyaltyVersion | None:
    """Les règles qui valent ce jour-là."""
    return published().filter(valid_from__lte=day).order_by("-valid_from", "-number").first()


def last() -> LoyaltyVersion | None:
    return published().order_by("-number").first()


def draft() -> LoyaltyVersion | None:
    return LoyaltyVersion.objects.filter(number=0).first()


def state(program, day) -> str:
    if program is None or last() is None:
        return "brouillon"
    if program.ends_on and day > program.ends_on:
        return "termine"
    return "actif" if in_force(day) else "a_venir"


def running(day) -> LoyaltyVersion | None:
    """Les règles du jour, si le programme est ouvert."""
    return in_force(day) if state(one(), day) == "actif" else None


def takes_part(establishment_id, day) -> bool:
    return any(
        row.joined_on <= day and (row.left_on is None or day <= row.left_on)
        for row in LoyaltyHouse.objects.filter(establishment=establishment_id)
    )


def level(rules, key) -> dict:
    """Un niveau de ces règles. Publier une version garde les clés déjà données."""
    return next((row for row in rules.levels if row["key"] == key), rules.levels[0])


def rank(rules, key) -> int:
    return rules.levels.index(level(rules, key))


def level_name(row, language="fr") -> str:
    return row["name"].get(language) or row["name"]["fr"]


def benefits(row, language="fr") -> list[str]:
    return row["benefits"].get(language) or row["benefits"].get("fr", [])


def terms(rules, language) -> str:
    return rules.terms.get(language) or rules.terms["fr"]


def reached(rules, nights, points) -> int:
    """Le plus haut niveau dont une des deux conditions est remplie."""
    found = 0
    for index, row in enumerate(rules.levels[1:], start=1):
        if (row["nights"] and nights >= row["nights"]) or (
            row["points"] and points >= row["points"]
        ):
            found = index
    return found


def returns(rules) -> list[dict]:
    """Ce que chaque niveau rend, en pour cent des ventes retenues (8.3)."""
    back = Decimal(rules.base_rate) * Decimal(rules.point_value) * 100
    return [
        {
            "key": row["key"],
            "percent": (back * Decimal(row["multiplier"])).quantize(Decimal("0.01")),
        }
        for row in rules.levels
    ]


# Préparer.


def _start() -> dict:
    """Le brouillon neuf : la version en cours, ou les exemples des spécifications."""
    kept = last()
    if kept:
        return {name: getattr(kept, name) for name in FIELDS}
    return {
        "base_rate": Decimal(1),
        "point_value": Decimal("0.05"),
        "families": [code for code in pieces.families() if code in INCLUDED],
        "excluded_sources": ["plateforme"],
        "exclude_events": True,
        "expiry_months": 24,
        "approval_over": 500,
        "levels": [
            {
                "key": str(uuid.uuid4()),
                "name": {"fr": french, "en": english},
                "nights": nights,
                "points": points,
                "multiplier": multiplier,
                "benefits": {"fr": gives, "en": given},
                "upgrade": french == "Or",
            }
            for french, english, nights, points, multiplier, gives, given in EXAMPLES
        ],
        "terms": {"fr": "", "en": ""},
    }


def prepare(rights, *, name="") -> LoyaltyVersion:
    """Ouvre le brouillon, ou rend celui qui existe."""
    everywhere(rights)
    with transaction.atomic():
        program, _ = LoyaltyProgram.objects.select_for_update().get_or_create(
            defaults={"name": name.strip() or "Programme de fidélité"}
        )
        found = draft()
        if found is None:
            found = LoyaltyVersion.objects.create(
                program=program, currency=pieces.base_currency(), **_start()
            )
            _changed(program, "prepare")
    return found


def _lines(rows) -> list[str]:
    return [line for line in (" ".join(row.split()) for row in rows) if line]


def _levels(rows) -> list[dict]:
    """Forme gardée ; une clé inconnue est remplacée par une neuve."""
    known = {row["key"] for version in LoyaltyVersion.objects.all() for row in version.levels}
    return [
        {
            "key": row["key"] if row.get("key") in known else str(uuid.uuid4()),
            "name": {code: " ".join(row["name"].get(code, "").split()) for code in ("fr", "en")},
            # Le premier niveau vient avec l'adhésion.
            "nights": row.get("nights") or None if index else None,
            "points": row.get("points") or None if index else None,
            "multiplier": f"{Decimal(row['multiplier']).normalize():f}",
            "benefits": {code: _lines(row["benefits"].get(code, [])) for code in ("fr", "en")},
            # Montrer à la réception les chambres libres pour un surclassement (RG-FID-10).
            "upgrade": bool(row.get("upgrade")),
        }
        for index, row in enumerate(rows)
    ]


def _open(version) -> LoyaltyVersion:
    found = LoyaltyVersion.objects.select_for_update().filter(number=0).first()
    if found is None:
        raise Refused("Il n'y a pas de brouillon.", code="BROUILLON_ABSENT")
    if found.revision != version:
        raise VersionConflict
    return found


def save(rights, *, version, name, data) -> LoyaltyVersion:
    everywhere(rights)
    with transaction.atomic():
        program = LoyaltyProgram.objects.select_for_update().get()
        row = _open(version)
        if name.strip():
            program.name = " ".join(name.split())
            program.save(update_fields=["name", "updated_at"])
        data = {**data, "levels": _levels(data["levels"])}
        data["terms"] = {code: data["terms"].get(code, "").strip() for code in ("fr", "en")}
        for field in FIELDS:
            setattr(row, field, data[field])
        row.currency = pieces.base_currency()
        row.revision += 1
        row.save()
        _changed(program, "edit")
    return row


def discard(rights, *, version) -> None:
    everywhere(rights)
    with transaction.atomic():
        row = _open(version)
        row.delete()
        _changed(row.program, "discard")


def _incomplete(message):
    raise Refused(message, code="PROGRAMME_INCOMPLET")


def _check(row, before) -> None:
    if row.base_rate <= 0 or row.point_value <= 0:
        _incomplete("Donnez les points gagnés et la valeur d'un point.")
    if not row.families or set(row.families) - set(pieces.families()):
        _incomplete("Choisissez les ventes qui donnent des points.")
    if set(row.excluded_sources) - set(hotel.SOURCES):
        _incomplete("Une sorte de vente exclue n'existe plus.")
    if not 1 <= row.expiry_months <= 120:
        _incomplete("Les points expirent après 1 à 120 mois sans mouvement.")
    if not row.terms.get("fr"):
        _incomplete("Écrivez le règlement que le membre accepte.")
    _check_levels(row.levels)
    if before:
        kept = {found["key"] for found in row.levels}
        gone = [level_name(found) for found in before.levels if found["key"] not in kept]
        if gone:
            _incomplete(
                f"Le niveau « {gone[0]} » a des membres : renommez-le ou changez ses conditions, "
                "sans le retirer."
            )


def _check_levels(rows) -> None:
    if not 1 <= len(rows) <= MAX_LEVELS:
        _incomplete(f"Un programme compte de un à {MAX_LEVELS} niveaux.")
    if len({row["key"] for row in rows}) != len(rows):
        _incomplete("Deux niveaux sont confondus : supprimez-en un.")
    floor = {"nights": 0, "points": 0}
    before = Decimal(1)
    for index, row in enumerate(rows):
        name = row["name"]["fr"]
        if not name:
            _incomplete("Chaque niveau porte un nom.")
        if any(len(found) > MAX_BENEFITS for found in row["benefits"].values()):
            _incomplete(f"Un niveau donne {MAX_BENEFITS} avantages au plus.")
        if index and not (row["nights"] or row["points"]):
            _incomplete(f"Dites comment on atteint le niveau « {name} ».")
        for what in floor:
            if row[what]:
                if row[what] <= floor[what]:
                    _incomplete(f"Le niveau « {name} » doit demander plus que le précédent.")
                floor[what] = row[what]
        if not before <= Decimal(row["multiplier"]) <= 10:
            _incomplete(f"Le niveau « {name} » rapporte au moins autant que le précédent.")
        before = Decimal(row["multiplier"])


def lessened(row, before) -> bool:
    """Moins favorable que `before` sur un point au moins (RG-FID-09)."""
    if before is None:
        return False
    if (
        row.base_rate < before.base_rate
        or row.point_value < before.point_value
        or row.expiry_months < before.expiry_months
        or set(before.families) - set(row.families)
        or set(row.excluded_sources) - set(before.excluded_sources)
        or (row.exclude_events and not before.exclude_events)
    ):
        return True
    for old in before.levels:
        new = level(row, old["key"])
        harder = any(
            old[what] and (not new[what] or new[what] > old[what]) for what in ("nights", "points")
        )
        lost = set(old["benefits"]["fr"]) - set(new["benefits"]["fr"])
        lost = lost or (old.get("upgrade") and not new.get("upgrade"))
        if harder or lost or Decimal(new["multiplier"]) < Decimal(old["multiplier"]):
            return True
    return False


def publish(rights, *, version, valid_from, today) -> LoyaltyVersion:
    everywhere(rights)
    with transaction.atomic():
        program = LoyaltyProgram.objects.select_for_update().get()
        row, before = _open(version), last()
        _check(row, before)
        less = lessened(row, before) and LoyaltyAccount.objects.exclude(status="clos").exists()
        first = max(today + NOTICE if less else today, before.valid_from if before else today)
        if valid_from < first:
            raise Refused(
                f"Cette version retire un avantage : elle prend effet le {first:%d/%m/%Y} au plus "
                "tôt, 60 jours après l'annonce aux membres."
                if less
                else f"Choisissez une date à partir du {first:%d/%m/%Y}.",
                code="PREAVIS_OBLIGATOIRE" if less else "DATE_IMPOSSIBLE",
            )
        row.number = (published().aggregate(n=Max("number"))["n"] or 0) + 1
        row.valid_from, row.published_at, row.reduced = valid_from, timezone.now(), less
        row.author_id = current().user_id
        row.save()
        if less:
            _announce(program)
        _changed(program, "publish", number=row.number, valid_from=valid_from.isoformat())
    return row


def _announce(program) -> None:
    program.notice += 1
    program.save(update_fields=["notice", "updated_at"])


def end(rights, *, ends_on, today) -> LoyaltyProgram:
    """Donne une date de fin, annoncée 60 jours avant ; vide, le programme continue (10.2)."""
    everywhere(rights)
    with transaction.atomic():
        program = LoyaltyProgram.objects.select_for_update().get()
        if last() is None:
            raise Refused("Ce programme n'a jamais été publié.", code="PROGRAMME_INCOMPLET")
        if ends_on is not None:
            members = LoyaltyAccount.objects.exclude(status="clos").exists()
            first = today + NOTICE if members else today
            if ends_on < first:
                raise Refused(
                    f"Choisissez une date à partir du {first:%d/%m/%Y} : les membres sont prévenus "
                    "60 jours avant.",
                    code="PREAVIS_OBLIGATOIRE",
                )
        program.ends_on = ends_on
        program.save(update_fields=["ends_on", "updated_at"])
        if ends_on is not None:
            _announce(program)
        _changed(program, "end", ends_on=ends_on and ends_on.isoformat())
    return program


# Établissements participants.


def houses() -> list[LoyaltyHouse]:
    rows = LoyaltyHouse.objects.select_related("establishment")
    return list(rows.order_by("establishment__name", "joined_on"))


def _house(rights, establishment_id) -> None:
    if not rights.has(MANAGE, establishment_id):
        raise Refused(
            "Vous ne réglez pas le programme de cet établissement.", code="DROIT_INSUFFISANT"
        )


def join(rights, establishment_id, *, day) -> LoyaltyHouse:
    _house(rights, establishment_id)
    if modules.situation().state(establishment_id, "crm") != modules.State.ACTIVE:
        raise Refused("La relation client n'est pas active ici.", code="MODULE_INACTIF")
    if day < tastes.today(establishment_id):
        raise Refused("Un établissement ne rejoint pas le programme hier.", code="DATE_IMPOSSIBLE")
    with transaction.atomic():
        rows = LoyaltyHouse.objects.select_for_update().filter(establishment=establishment_id)
        if any(row.left_on is None or row.left_on >= day for row in rows):
            raise Refused("Cet établissement participe déjà.", code="DEJA_PARTICIPANT")
        row = LoyaltyHouse.objects.create(establishment_id=establishment_id, joined_on=day)
        _changed(row, "join", joined_on=day.isoformat())
    return row


def leave(rights, establishment_id, *, day) -> None:
    """Dernier jour où une vente d'ici donne des points ; ceux déjà gagnés restent (15.1)."""
    _house(rights, establishment_id)
    if day < tastes.today(establishment_id):
        raise Refused("Choisissez aujourd'hui ou plus tard.", code="DATE_IMPOSSIBLE")
    with transaction.atomic():
        rows = LoyaltyHouse.objects.select_for_update().filter(establishment=establishment_id)
        row = rows.filter(left_on=None).first()
        if row is None:
            raise Refused("Cet établissement ne participe pas.", code="NON_PARTICIPANT")
        _changed(row, "leave", left_on=day.isoformat())
        if row.joined_on > day:
            row.delete()
        else:
            row.left_on = day
            row.save(update_fields=["left_on", "updated_at"])


def pending(establishment_id) -> list[str]:
    """10.2 : le programme se quitte avant de désactiver le module."""
    rows = LoyaltyHouse.objects.filter(establishment=establishment_id, left_on=None)
    if rows.exists() and state(one(), tastes.today(establishment_id)) in ("actif", "a_venir"):
        return [
            "Cet établissement participe au programme de fidélité : retirez-le d'abord, "
            "à une date choisie."
        ]
    return []


# Ce que le programme coûterait.


def simulate(row, today) -> dict:
    """Douze derniers mois de ventes à des personnes connues, comme si toutes étaient membres."""
    if row is None:
        return {"establishments": 0, "sales": 0, "currency": pieces.base_currency(), "levels": []}
    places = LoyaltyHouse.objects.filter(left_on=None).values_list("establishment", flat=True)
    without = [*NEVER, *(EVENT_SALES if row.exclude_events else [])]
    sold = pieces.sold(list(places), measures.year_before(today), without=without)
    base = sum((amount for family, amount in sold.items() if family in row.families), Decimal(0))
    return {
        "establishments": len(places),
        "sales": base,
        "currency": row.currency,
        "levels": [
            {**found, "cost": (base * found["percent"] / 100).quantize(Decimal("0.01"))}
            for found in returns(row)
        ],
    }

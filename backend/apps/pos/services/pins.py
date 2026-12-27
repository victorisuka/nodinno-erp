"""Codes PIN (8.5 et 14.5) : changer de serveur sur un terminal, donner un accord.

Un PIN ne vaut que sur un terminal déclaré et n'ouvre que la salle et les commandes. La personne
choisit son nom puis saisit son code (décision C7).
"""

import datetime
from dataclasses import replace
from decimal import Decimal

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.models import Membership, User
from apps.core.services import audit, identity, notifications, parameters, rights, tokens

from ..models import Pin, PinAttempt, Terminal
from . import orders, sync, terminals

LENGTHS = range(4, 9)
MAX_FAILURES = 5
LOCK = datetime.timedelta(minutes=5)
# Au-delà, le PIN est redemandé même si l'écran n'a pas pu se verrouiller.
SESSION_LIFE = datetime.timedelta(hours=12)
# Ce qu'un PIN peut ouvrir : jamais la carte, les réglages ni les autres modules.
ALLOWED = {
    "order.view",
    "order.create",
    "order.cancel",
    "order.view_all",
    "order.set_price",
    "order.transfer",
    "preparation.execute",
    "bill.view",
    "bill.create",
    "bill.settle",
    "bill.refund",
    "bill.charge_to_room",
    "bill.charge_to_event",
    "bill.discount",
    "bill.offer",
    "table_reservation.manage",
    "table_reservation.override",
    "menu_item.view",
    "menu_item.set_availability",
}


class ServerLocked(PermissionRefused):
    default_code = "SERVEUR_VERROUILLE"
    default_detail = "Le terminal est verrouillé : saisissez votre code PIN."


def _digest(code: str) -> str:
    """Liée au secret du serveur : une copie de la base seule ne permet pas d'essayer les PIN."""
    return salted_hmac("nodinno.pos.pin", code, algorithm="sha256").hexdigest()


def _too_simple(code: str) -> bool:
    steps = {int(b) - int(a) for a, b in zip(code, code[1:], strict=False)}
    return steps in ({0}, {1}, {-1})  # 0000, 1234, 4321.


# Son propre code.


def define(membership, *, user, password, code) -> Pin:
    """Le mot de passe est redemandé : une tablette laissée ouverte ne change pas un PIN.

    À appeler par `TenantAPIView.counted` : un mot de passe faux compte comme à la connexion.
    """
    identity.authenticate(user, password)
    if not (code.isascii() and code.isdigit() and len(code) in LENGTHS):
        raise Refused("Le code PIN compte de 4 à 8 chiffres.", code="PIN_INVALIDE")
    if _too_simple(code):
        raise Refused("Ce code est trop facile à deviner.", code="PIN_TROP_SIMPLE")
    with transaction.atomic():
        pin, _ = Pin.objects.update_or_create(
            membership=membership,
            defaults={"pin_hash": make_password(_digest(code)), "set_at": timezone.now()},
        )
        _close_sessions(pin)
        pin.attempts.all().delete()
        audit.record("pin.define", pin)
    return pin


def remove(pin) -> None:
    with transaction.atomic():
        _close_sessions(pin)
        audit.record("pin.remove", pin, before={"membership_id": str(pin.membership_id)})
        pin.delete()


def _close_sessions(pin) -> None:
    for terminal in Terminal.objects.filter(server_pin=pin):
        terminals.lock(terminal)


# Personnes.


def rights_of(pin) -> rights.Rights:
    """Droits de la personne, réduits à ce qu'un PIN peut ouvrir."""
    held = rights.for_membership(pin.membership_id)
    grants = [
        replace(g, permissions={c: v for c, v in g.permissions.items() if c in ALLOWED})
        for g in held.grants
    ]
    return rights.Rights(pin.membership_id, grants)


def cancels_alone(held, establishment_id) -> bool:
    """`order.cancel` sans plafond ; à zéro, il faut l'accord d'un autre (NEEDS_APPROVAL)."""
    return (
        held.has("order.cancel", establishment_id)
        and held.limit("order.cancel", establishment_id) is None
    )


def actor(held, establishment_id, user_id) -> orders.Actor:
    """Ce que ces droits permettent en salle."""

    def has(code):
        return held.has(code, establishment_id)

    try:
        cap = held.limit("bill.discount", establishment_id)
    except KeyError:
        cap = Decimal(0)
    return orders.Actor(
        user_id=user_id,
        sees_all=has("order.view_all"),
        may_price=has("order.set_price"),
        may_cancel=cancels_alone(held, establishment_id),
        may_refund=has("bill.refund"),
        discount_cap=cap,
        may_offer=has("bill.offer"),
    )


def _usable(establishment_id) -> list[Pin]:
    """PIN des membres en activité qui ont affaire à la salle ici."""
    now = timezone.now()
    rows = [
        pin
        for pin in Pin.objects.select_related("membership")
        if pin.membership.status == Membership.Status.ACTIVE
        and (pin.membership.valid_from is None or pin.membership.valid_from <= now)
        and (pin.membership.valid_to is None or pin.membership.valid_to > now)
        and rights_of(pin).has("order.view", establishment_id)
    ]
    users = {pin.membership.user_id for pin in rows}
    active = set(
        User.objects.filter(pk__in=users, status=User.Status.ACTIVE).values_list("pk", flat=True)
    )
    return [pin for pin in rows if pin.membership.user_id in active]


def people(establishment_id) -> list[dict]:
    rows = _usable(establishment_id)
    names = orders.names(pin.membership.user_id for pin in rows)
    found = []
    for pin in rows:
        person = actor(rights_of(pin), establishment_id, pin.membership.user_id)
        found.append(
            {
                "id": pin.pk,
                "name": names.get(pin.membership.user_id, ""),
                "approves": person.may_cancel,
                "discounts": person.discount_cap is None or person.discount_cap > 0,
                "offers": person.may_offer,
                "set_at": pin.set_at,
            }
        )
    return sorted(found, key=lambda row: row["name"].lower())


def lock_seconds(establishment_id) -> int:
    return parameters.get("pos.terminal_lock_seconds", establishment_id)


# Contrôle.


def verify(terminal, pin_id, code) -> Pin:
    """Compte les échecs par terminal. À appeler par `TenantAPIView.counted`.

    La ligne reste verrouillée jusqu'à la fin de la requête : des essais simultanés se suivent.
    """
    pin = next((p for p in _usable(terminal.establishment_id) if p.pk == pin_id), None)
    if pin is None:
        raise _wrong()
    with transaction.atomic():
        PinAttempt.objects.get_or_create(pin=pin, terminal=terminal)
        attempt = PinAttempt.objects.select_for_update().get(pin=pin, terminal=terminal)
        now = timezone.now()
        blocked = attempt.locked_until is not None and attempt.locked_until > now
        valid = not blocked and check_password(_digest(code), pin.pin_hash)
        if not blocked:
            attempt.failed_count = 0 if valid else attempt.failed_count + 1
            attempt.locked_until = None
            if attempt.failed_count >= MAX_FAILURES:
                attempt.failed_count, attempt.locked_until = 0, now + LOCK
                blocked = True
                _alert(pin, terminal)
            attempt.save()
    # Hors du bloc : l'échec compté ne doit pas être annulé avec lui.
    if blocked:
        minutes = int(LOCK.total_seconds() // 60)
        raise Refused(
            f"Trop d'essais : ce code est bloqué {minutes} minutes sur ce terminal.",
            code="PIN_BLOQUE",
        )
    if not valid:
        raise _wrong()
    return pin


def _wrong():
    return Refused("Code PIN incorrect.", code="PIN_INCORRECT")


def _alert(pin, terminal) -> None:
    name = orders.names([pin.membership.user_id]).get(pin.membership.user_id, "")
    audit.record("pin.lock", pin, after={"terminal": terminal.name})
    notifications.notify_holders(
        "order.view_all",
        terminal.establishment_id,
        "pin.locked",
        name=name,
        terminal=terminal.name,
    )


def approver(terminal, pin_id, code) -> orders.Actor:
    """Responsable qui donne son accord pour une seule action (RG-SRV-04), avec ses droits."""
    pin = verify(terminal, pin_id, code)
    return actor(rights_of(pin), terminal.establishment_id, pin.membership.user_id)


def approve(terminal, pin_id, code):
    """Accord pour une annulation ; renvoie l'identité du responsable."""
    person = approver(terminal, pin_id, code)
    if not person.may_cancel:
        raise PermissionRefused("Cette personne ne peut pas donner cet accord.")
    return person.user_id


# Serveur identifié sur un terminal.


def login(terminal, pin_id, code) -> tuple[Pin, str]:
    """Le jeton n'est renvoyé qu'ici ; il remplace celui du serveur précédent."""
    pin = verify(terminal, pin_id, code)
    token, digest = tokens.new_token()
    Terminal.objects.filter(pk=terminal.pk).update(
        server_pin=pin, server_token_hash=digest, server_since=timezone.now()
    )
    sync.met(terminal, pin.membership.user_id)
    audit.record("terminal.pin_login", terminal, after={"membership_id": str(pin.membership_id)})
    return pin, token


def acting(terminal, token) -> Pin:
    """Personne qui agit sur ce terminal. Ses droits sont relus à chaque requête."""
    if (
        not terminal.server_token_hash
        or not constant_time_compare(terminal.server_token_hash, tokens.digest(token))
        or terminal.server_since < timezone.now() - SESSION_LIFE
    ):
        raise ServerLocked
    usable = _usable(terminal.establishment_id)
    pin = next((p for p in usable if p.pk == terminal.server_pin_id), None)
    if pin is None:
        raise ServerLocked
    return pin

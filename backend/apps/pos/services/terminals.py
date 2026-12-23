"""Terminaux (section 14.5) : un appareil déclaré, relié par un code à usage unique, révocable.

Le responsable crée le terminal et lit un code ; l'appareil échange ce code contre une clé
qu'il garde. La base ne contient que des empreintes. La clé seule n'ouvre rien : chaque route
exige aussi une personne connectée.
"""

import datetime
import secrets

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, tokens

from ..models import Outlet, RecordStatus, Terminal
from . import common

Status = Terminal.Status
DUPLICATE = "Un terminal porte déjà ce nom."
CODE_LIFE = datetime.timedelta(minutes=15)
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # Sans I, L, O, 0 ni 1, confondus à la lecture.
SEEN_EVERY = datetime.timedelta(minutes=1)


def _normal(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def _new_code(terminal) -> str:
    code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    terminal.pairing_hash = tokens.digest(code)
    terminal.pairing_expires_at = timezone.now() + CODE_LIFE
    return f"{code[:4]}-{code[4:]}"


def _place(establishment_id, outlet_id, register_id):
    outlet = Outlet.objects.filter(pk=outlet_id, establishment_id=establishment_id).first()
    if outlet is None:
        raise Refused("Point de vente inconnu.", code="POINT_DE_VENTE_INCONNU")
    if outlet.status != RecordStatus.ACTIVE:
        raise Refused("Ce point de vente est archivé.", code="POINT_DE_VENTE_ARCHIVE")
    if register_id and not outlet.register_links.filter(register_id=register_id).exists():
        raise Refused("Cette caisse n'est pas rattachée au point de vente.", code="CAISSE_INCONNUE")
    return outlet


def create(*, establishment_id, outlet_id, name, register_id=None) -> tuple[Terminal, str]:
    """Le code en clair n'est renvoyé qu'ici ; il vaut quinze minutes et une seule fois."""
    outlet = _place(establishment_id, outlet_id, register_id)
    with transaction.atomic():
        terminal = Terminal(
            establishment_id=establishment_id,
            outlet=outlet,
            register_id=register_id,
            name=name.strip(),
        )
        code = _new_code(terminal)
        common.save(terminal, DUPLICATE)
        audit.record(
            "terminal.create", terminal, after={"name": terminal.name, "outlet": outlet.code}
        )
    return terminal, code


def update(terminal_id, *, expected_version, **changes) -> Terminal:
    with transaction.atomic():
        terminal = common.locked(Terminal, terminal_id, expected_version)
        _refuse_revoked(terminal)
        if {"outlet_id", "register_id"} & set(changes):
            _place(
                terminal.establishment_id,
                changes.get("outlet_id", terminal.outlet_id),
                changes.get("register_id", terminal.register_id),
            )
        if "name" in changes:
            changes["name"] = changes["name"].strip()
        common.apply(terminal, changes, action="terminal.edit", duplicate=DUPLICATE)
    return Terminal.objects.select_related("outlet", "register").get(pk=terminal.pk)


def _refuse_revoked(terminal) -> None:
    if terminal.status == Status.REVOKED:
        raise Refused("Ce terminal est révoqué : déclarez-en un autre.", code="TERMINAL_REVOQUE")


def renew_code(terminal_id) -> tuple[Terminal, str]:
    """Appareil changé ou remis à zéro : la clé en place reste valable jusqu'à l'échange."""
    with transaction.atomic():
        terminal = Terminal.objects.select_for_update().get(pk=terminal_id)
        _refuse_revoked(terminal)
        code = _new_code(terminal)
        terminal.save()
        audit.record("terminal.new_code", terminal, after={"name": terminal.name})
    return terminal, code


def pair(establishment_id, code: str) -> tuple[Terminal, str]:
    """Échange le code contre la clé de l'appareil, renvoyée une seule fois."""
    with transaction.atomic():
        terminal = (
            Terminal.objects.select_for_update()
            .filter(
                establishment_id=establishment_id,
                pairing_hash=tokens.digest(_normal(code)),
                pairing_expires_at__gt=timezone.now(),
            )
            .exclude(status=Status.REVOKED)
            .first()
        )
        if terminal is None:
            raise Refused("Ce code est faux, déjà utilisé ou expiré.", code="CODE_INVALIDE")
        key, terminal.key_hash = tokens.new_token()
        terminal.pairing_hash, terminal.pairing_expires_at = "", None
        terminal.status = Status.ACTIVE
        terminal.last_seen_at = timezone.now()
        terminal.version += 1
        terminal.save()
        audit.record("terminal.pair", terminal, after={"name": terminal.name})
    return terminal, key


def identify(establishment_id, key: str) -> Terminal:
    """Terminal d'un appareil, d'après sa clé."""
    terminal = (
        Terminal.objects.select_related("outlet", "register")
        .filter(establishment_id=establishment_id, key_hash=tokens.digest(key))
        .first()
    )
    if terminal is None:
        raise Refused("Cet appareil n'est pas déclaré ici.", code="TERMINAL_INCONNU")
    _refuse_revoked(terminal)
    now = timezone.now()
    if terminal.last_seen_at is None or now - terminal.last_seen_at > SEEN_EVERY:
        Terminal.objects.filter(pk=terminal.pk).update(last_seen_at=now)
        terminal.last_seen_at = now
    return terminal


def lock(terminal) -> None:
    """Plus personne n'est identifié : le prochain serveur saisit son PIN."""
    Terminal.objects.filter(pk=terminal.pk).update(
        server_pin=None, server_token_hash="", server_since=None
    )


def revoke(terminal_id, *, reason="") -> Terminal:
    """Définitif : un appareil perdu ne redevient jamais valable avec son ancienne clé.

    Tant que sa file hors ligne n'est pas vide, il faut un motif, gardé au journal (RG-HLI-06).
    """
    from . import sync

    reason = (reason or "").strip()
    with transaction.atomic():
        terminal = Terminal.objects.select_for_update().get(pk=terminal_id)
        _refuse_revoked(terminal)
        waiting = sync.unsettled(terminal)
        if waiting and not reason:
            raise Refused(
                f"{waiting} opération(s) hors ligne de ce terminal ne sont pas traitées : "
                "indiquez pourquoi le retirer quand même.",
                code="FILE_NON_VIDE",
            )
        if waiting:
            audit.record(
                "terminal.abandon_queue", terminal, after={"operations": waiting, "reason": reason}
            )
        terminal.pending_operations = 0
        terminal.pairing_hash, terminal.pairing_expires_at = "", None
        common.apply(
            terminal, {"status": Status.REVOKED}, action="terminal.revoke", duplicate=DUPLICATE
        )
        lock(terminal)
    return terminal

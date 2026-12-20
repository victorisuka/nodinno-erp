"""Contexte d'exécution : qui agit et pour quelle organisation.

Le contexte est posé en Python (filtrage applicatif) et dans PostgreSQL (RLS), toujours
pour la durée d'une transaction, afin qu'il ne fuie pas vers la requête suivante.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID, uuid4

from django.db import connection, transaction


@dataclass(frozen=True)
class Context:
    organisation_id: UUID | None = None
    user_id: UUID | None = None


_context: ContextVar[Context] = ContextVar("context", default=Context())  # noqa: B039 (figé)
correlation_id: ContextVar[UUID] = ContextVar("correlation_id")
client_ip: ContextVar[str | None] = ContextVar("client_ip", default=None)
# Accès support en cours : chaque action l'inscrit dans l'audit (spécifications 4.4).
support_access_id: ContextVar[UUID | None] = ContextVar("support_access_id", default=None)


def current() -> Context:
    return _context.get()


def get_correlation_id() -> UUID:
    value = correlation_id.get(None)
    if value is None:
        value = uuid4()
        correlation_id.set(value)
    return value


def _apply(context: Context) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('app.organisation_id', %s, true),"
            " set_config('app.user_id', %s, true)",
            [str(context.organisation_id or ""), str(context.user_id or "")],
        )


def switch_context(*, organisation_id=None, user_id=None) -> None:
    """Change le contexte à l'intérieur d'un bloc `tenant_context`."""
    if not connection.in_atomic_block:
        raise RuntimeError("Le contexte se pose dans une transaction.")
    context = Context(organisation_id, user_id)
    _apply(context)
    _context.set(context)


def _set_lookup(name: str, value: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config(%s, %s, true)", [f"app.lookup_{name}", value])


@contextmanager
def lookup(name: str, value: str):
    """Rend visible la seule ligne d'identité qui porte cette valeur (e-mail, code, jeton).

    Sert avant que la personne soit connue : connexion, lien reçu par e-mail.
    """
    with transaction.atomic():
        _set_lookup(name, value)
        yield
        if not transaction.get_rollback():
            _set_lookup(name, "")


@contextmanager
def tenant_context(*, organisation_id=None, user_id=None):
    previous = current()
    token = _context.set(previous)
    try:
        with transaction.atomic():
            switch_context(organisation_id=organisation_id, user_id=user_id)
            yield
            # SET LOCAL survit à la libération d'un point de sauvegarde : on restaure.
            # En cas d'annulation, PostgreSQL restaure lui-même.
            if not transaction.get_rollback():
                _apply(previous)
    finally:
        _context.reset(token)


@contextmanager
def platform_context(user_id):
    """Console plateforme : lecture des organisations et identités, jamais des données métier.

    Le drapeau app.platform n'ouvre que les tables listées dans la migration 0011
    (organisations, adhésions, identités, accès support, audit de la plateforme).
    """
    with tenant_context(user_id=user_id):
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.platform', 'on', true)")
        try:
            yield
        finally:
            if not transaction.get_rollback():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('app.platform', '', true)")

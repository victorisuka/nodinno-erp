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

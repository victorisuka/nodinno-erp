"""Sessions : suivi, délai par organisation et révocation (spécifications 3.10 et 12.2).

La session elle-même reste celle de Django (cookie HttpOnly, D8). Cette table en garde une
trace consultable et révocable : une session marquée révoquée est refusée à la requête suivante,
et les écrans ouverts sont fermés par le temps réel.
"""

import hashlib
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from ..context import tenant_context
from ..models import Membership, UserSession
from . import audit, events

# Écriture de « vu à » au plus une fois par minute, pour ne pas écrire à chaque requête.
TOUCH_EVERY = timedelta(minutes=1)


def digest(session_key: str) -> str:
    return hashlib.sha256(session_key.encode()).hexdigest()


def _client(request):
    return (
        request.META.get("HTTP_USER_AGENT", "")[:300],
        request.META.get("REMOTE_ADDR") or None,
    )


def track(request, user) -> bool:
    """Enregistre ou rafraîchit la session ; False si elle a été révoquée."""
    if not request.session.session_key:
        request.session.save()
    key_hash = digest(request.session.session_key)
    now = timezone.now()
    with tenant_context(user_id=user.pk):
        row = UserSession.objects.filter(key_hash=key_hash).first()
        if row is None:
            agent, ip = _client(request)
            UserSession.objects.create(
                user=user, key_hash=key_hash, user_agent=agent, ip_address=ip, last_seen_at=now
            )
            return True
        if row.revoked_at is not None or row.user_id != user.pk:
            return False
        if now - row.last_seen_at >= TOUCH_EVERY:
            UserSession.objects.filter(pk=row.pk).update(last_seen_at=now)
    return True


def is_revoked(session_key) -> bool:
    """À appeler dans un contexte qui voit la session (la personne ou son organisation)."""
    if not session_key:
        return False
    return UserSession.objects.filter(
        key_hash=digest(session_key), revoked_at__isnull=False
    ).exists()


def is_revoked_for(user_id, session_key) -> bool:
    with tenant_context(user_id=user_id):
        return is_revoked(session_key)


def close_current(request) -> None:
    key = request.session.session_key
    if key and request.user.is_authenticated:
        with tenant_context(user_id=request.user.pk):
            UserSession.objects.filter(key_hash=digest(key), revoked_at=None).update(
                revoked_at=timezone.now()
            )


def listing(user_id, current_key=None) -> list[dict]:
    current = digest(current_key) if current_key else None
    rows = UserSession.objects.filter(user_id=user_id, revoked_at=None).order_by("-last_seen_at")
    return [
        {
            "id": row.pk,
            "user_agent": row.user_agent,
            "ip_address": row.ip_address,
            "created_at": row.created_at,
            "last_seen_at": row.last_seen_at,
            "current": row.key_hash == current,
        }
        for row in rows[:50]
    ]


def announce(user_id) -> None:
    """Prévient les écrans ouverts de la personne, dans chacune de ses organisations."""
    with tenant_context(user_id=user_id):
        memberships = list(
            Membership.unscoped.filter(user_id=user_id).values_list("organisation_id", "id")
        )
    for organisation_id, membership_id in memberships:
        with tenant_context(organisation_id=organisation_id, user_id=user_id):
            events.emit("session.revoked", events.member(membership_id))


def revoke(user_id, session_ids=None) -> int:
    """Révoque des sessions de la personne (toutes si session_ids est None)."""
    with transaction.atomic():
        queryset = UserSession.objects.filter(user_id=user_id, revoked_at=None)
        if session_ids is not None:
            queryset = queryset.filter(pk__in=session_ids)
        rows = list(queryset.select_for_update())
        for row in rows:
            row.revoked_at = timezone.now()
            row.save(update_fields=["revoked_at"])
            audit.record("session.revoke", row, before={"revoked": False}, after={"revoked": True})
    return len(rows)

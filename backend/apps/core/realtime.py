"""Connexion temps réel : /ws/v1/events?organisation=<id> (spécifications CORE, 12.8).

Le serveur choisit les groupes d'après le contexte vérifié ; le navigateur ne peut pas en
demander d'autres. L'accès est revérifié à chaque message : une personne suspendue ou retirée
est déconnectée au premier événement suivant (workflow 10.6).
"""

from urllib.parse import parse_qs
from uuid import UUID

from asgiref.sync import async_to_sync
from channels.generic.websocket import JsonWebsocketConsumer

from .context import tenant_context
from .services import events, mfa, rights, sessions

# Codes de fermeture lus par l'interface.
NOT_FOUND = 4404
FORBIDDEN = 4403


def authorise(user, organisation_id, session_key=None):
    """Adhésion active à cette organisation, ou None (mêmes règles qu'une requête d'API)."""
    from .tenant import enter_organisation

    if user is None or not user.is_authenticated or user.must_change_password:
        return None
    try:
        with tenant_context():
            access = enter_organisation(user, str(organisation_id))
            if access.support is not None:
                held = rights.for_support(access.support)
            else:
                held = rights.for_membership(access.membership.pk)
            if held.is_admin and not mfa.is_enabled(user):
                return None
            if sessions.is_revoked(session_key):  # Session fermée à distance.
                return None
            return access.key
    except Exception:  # Introuvable, suspendue : même réponse, sans détail.
        return None


class EventsConsumer(JsonWebsocketConsumer):
    def connect(self):
        raw = parse_qs(self.scope.get("query_string", b"").decode()).get("organisation", [""])[0]
        try:
            self.organisation_id = UUID(raw)
        except ValueError:
            self.organisation_id = None
        self.accept()
        membership_id = self.organisation_id and authorise(
            self.scope.get("user"), self.organisation_id, self.session_key()
        )
        if not membership_id:
            self.close(code=NOT_FOUND)
            return
        self.membership_id = membership_id
        self.joined = [events.group_for(self.organisation_id, events.ORGANISATION)]
        if not str(membership_id).startswith("support-"):
            self.joined.append(events.group_for(self.organisation_id, events.member(membership_id)))
        for group in self.joined:
            async_to_sync(self.channel_layer.group_add)(group, self.channel_name)

    def session_key(self):
        session = self.scope.get("session")
        return getattr(session, "session_key", None)

    def disconnect(self, code):
        for group in getattr(self, "joined", []):
            async_to_sync(self.channel_layer.group_discard)(group, self.channel_name)

    def receive_json(self, content, **kwargs):
        """Le navigateur n'envoie rien : ce canal est en lecture seule."""

    def event(self, message):
        key = authorise(_fresh(self.scope.get("user")), self.organisation_id, self.session_key())
        if key is None or str(key) != str(self.membership_id):
            self.send_json({"type": "access.revoked"})
            self.close(code=FORBIDDEN)
            return
        self.send_json(message["payload"])


def _fresh(user):
    """Relit l'identité : un compte désactivé ou au mot de passe réinitialisé perd l'accès."""
    from .auth_backend import IdentityBackend

    return IdentityBackend().get_user(user.pk) if user is not None and user.pk else None

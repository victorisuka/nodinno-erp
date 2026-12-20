from django.contrib.auth.backends import BaseBackend

from .context import tenant_context
from .models import User


class IdentityBackend(BaseBackend):
    """Recharge la personne de la session. La vérification du mot de passe est au service."""

    def get_user(self, user_id):
        with tenant_context(user_id=user_id):
            user = User.objects.filter(pk=user_id).first()
        return user if user and user.is_active else None

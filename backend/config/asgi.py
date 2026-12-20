import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

django_application = get_asgi_application()

from channels.routing import ProtocolTypeRouter  # noqa: E402

# Les routes WebSocket s'ajouteront ici, derrière authentification et contrôle d'origine.
application = ProtocolTypeRouter({"http": django_application})

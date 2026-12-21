"""Tests : vraie base PostgreSQL, Redis remplacé par des équivalents en mémoire."""

import os

os.environ.setdefault("DJANGO_DEBUG", "1")
# La base de test est créée et migrée par le propriétaire ; les tests passent ensuite
# sous nodinno_app (voir conftest.py).
os.environ["DJANGO_DB_ROLE"] = "owner"

from .settings import *

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
CELERY_TASK_ALWAYS_EAGER = True

# Fichiers des tests : un dossier temporaire, jamais celui du développement.
import tempfile  # noqa: E402

FILE_STORAGE_ROOT = tempfile.mkdtemp(prefix="nodinno-fichiers-")

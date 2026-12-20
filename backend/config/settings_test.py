"""Tests : vraie base PostgreSQL, Redis remplacé par des équivalents en mémoire."""

import os

os.environ.setdefault("DJANGO_DEBUG", "1")

from .settings import *

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
CELERY_TASK_ALWAYS_EAGER = True

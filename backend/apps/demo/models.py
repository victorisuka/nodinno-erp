from django.db import models

from apps.core.models import Establishment, TenantModel


class Note(TenantModel):
    """Donnée d'un établissement, conservée quand le module est désactivé (RG-MOD-05)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=60, blank=True)
    text = models.CharField(max_length=500)
    is_welcome = models.BooleanField(default=False)

    def __str__(self):
        return self.text[:40]

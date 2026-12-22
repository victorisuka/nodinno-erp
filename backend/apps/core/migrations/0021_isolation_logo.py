"""Le logo d'un établissement appartient à la même organisation."""

from django.db import migrations

from apps.core.sql import composite


class Migration(migrations.Migration):
    dependencies = [("core", "0020_logo_etablissement")]

    operations = [
        migrations.RunSQL(composite("core_establishment", "logo_id", "core_storedfile")),
    ]

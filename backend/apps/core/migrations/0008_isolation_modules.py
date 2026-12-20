"""RLS des tables de modules et clés étrangères composées (spécifications CORE, 4.2)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["core_organisationmodule", "core_establishmentmodule"]


class Migration(migrations.Migration):
    dependencies = [("core", "0007_etablissements_modules")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL(
            composite("core_establishmentmodule", "establishment_id", "core_establishment")
        ),
    ]

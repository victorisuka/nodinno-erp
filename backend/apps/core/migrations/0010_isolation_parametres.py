"""RLS des tables du lot 5 et clés étrangères composées (spécifications CORE, 4.2).

core_platformsetting ne contient que des valeurs de la plateforme, communes à tous les clients :
elle n'a pas d'organisation_id, comme le prévoit la section 13.2.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "core_settingvalue",
    "core_numbersequence",
    "core_notification",
    "core_outboxevent",
]


class Migration(migrations.Migration):
    dependencies = [("core", "0009_parametres_temps_reel")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL(
            composite("core_settingvalue", "establishment_id", "core_establishment")
            + composite("core_numbersequence", "establishment_id", "core_establishment")
            + composite("core_notification", "membership_id", "core_membership")
        ),
    ]

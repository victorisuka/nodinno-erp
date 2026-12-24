"""Retenues d'une mise hors service : RLS et clé composée."""

from django.db import migrations

from apps.core.sql import composite, isolation

HOLD = "pms_roomhold"


class Migration(migrations.Migration):
    dependencies = [("pms", "0031_retenues_de_chambre")]

    operations = [
        migrations.RunSQL(isolation(HOLD)),
        migrations.RunSQL(composite(HOLD, "block_id", "pms_roomblock")),
    ]

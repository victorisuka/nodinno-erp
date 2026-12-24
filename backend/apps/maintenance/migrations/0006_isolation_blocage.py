"""Blocage de chambre demandé par un ordre : RLS et clé composée."""

from django.db import migrations

from apps.core.sql import composite, isolation

BLOCK = "maintenance_roomblock"


class Migration(migrations.Migration):
    dependencies = [("maintenance", "0005_blocage_de_chambre")]

    operations = [
        migrations.RunSQL(isolation(BLOCK)),
        migrations.RunSQL(composite(BLOCK, "order_id", "maintenance_workorder")),
    ]

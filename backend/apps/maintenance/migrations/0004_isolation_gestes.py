"""Gestes du technicien : RLS et clé composée."""

from django.db import migrations

from apps.core.sql import composite, isolation

GESTURE = "maintenance_gesture"


class Migration(migrations.Migration):
    dependencies = [("maintenance", "0003_gestes_du_technicien")]

    operations = [
        migrations.RunSQL(isolation(GESTURE)),
        migrations.RunSQL(composite(GESTURE, "order_id", "maintenance_workorder")),
    ]

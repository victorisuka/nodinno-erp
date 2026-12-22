"""Le client nommé par une confirmation appartient à la même organisation."""

from django.db import migrations

from apps.core.sql import composite


class Migration(migrations.Migration):
    dependencies = [("pms", "0023_client_confirmation")]

    operations = [
        migrations.RunSQL(composite("pms_confirmation", "customer_id", "socle_customer")),
    ]

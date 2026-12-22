"""RLS des consignes de santé."""

from django.db import migrations

from apps.core.sql import composite, isolation


class Migration(migrations.Migration):
    dependencies = [("pms", "0021_consignes_sante")]

    operations = [
        migrations.RunSQL(isolation("pms_healthnote")),
        migrations.RunSQL(composite("pms_healthnote", "customer_id", "socle_customer")),
    ]

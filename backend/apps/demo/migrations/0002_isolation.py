from django.db import migrations

from apps.core.sql import composite, isolation


class Migration(migrations.Migration):
    dependencies = [("demo", "0001_initial"), ("core", "0008_isolation_modules")]

    operations = [
        migrations.RunSQL(
            isolation("demo_note")
            + composite("demo_note", "establishment_id", "core_establishment")
        )
    ]

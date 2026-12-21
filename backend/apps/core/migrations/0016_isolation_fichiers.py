from django.db import migrations

from apps.core.sql import isolation


class Migration(migrations.Migration):
    dependencies = [("core", "0015_fichiers")]

    operations = [migrations.RunSQL(isolation("core_storedfile"))]

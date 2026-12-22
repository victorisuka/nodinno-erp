"""Le groupe confirmé appartient à la même organisation que la confirmation."""

from django.db import migrations

from apps.core.sql import composite


class Migration(migrations.Migration):
    dependencies = [("pms", "0026_confirmation_groupe")]

    operations = [
        migrations.RunSQL(composite("pms_confirmation", "group_id", "pms_reservationgroup")),
    ]

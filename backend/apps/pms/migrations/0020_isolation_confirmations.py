"""RLS des confirmations de réservation."""

from django.db import migrations

from apps.core.sql import composite, isolation


class Migration(migrations.Migration):
    dependencies = [("pms", "0019_confirmations")]

    operations = [
        migrations.RunSQL(
            isolation("pms_confirmation")
            + composite("pms_confirmation", "reservation_id", "pms_reservation")
            + composite("pms_confirmation", "document_id", "core_storedfile")
        )
    ]

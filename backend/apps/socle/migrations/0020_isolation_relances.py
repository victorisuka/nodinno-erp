"""RLS des relances."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ("socle_reminder", "socle_reminderline", "socle_reminderpause")
KEYS = [
    ("socle_reminder", "establishment_id", "core_establishment"),
    ("socle_reminder", "customer_id", "socle_customer"),
    ("socle_reminder", "document_id", "core_storedfile"),
    ("socle_reminderline", "reminder_id", "socle_reminder"),
    ("socle_reminderline", "invoice_id", "socle_invoice"),
    ("socle_reminderpause", "invoice_id", "socle_invoice"),
]


class Migration(migrations.Migration):
    dependencies = [("socle", "0019_relances")]

    operations = [
        migrations.RunSQL("".join(isolation(table) for table in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]

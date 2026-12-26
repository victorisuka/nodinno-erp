"""Échéances, relances et suppléments : RLS et clés composées."""

from django.db import migrations

from apps.core.sql import composite, isolation

BOOKING, INVOICE = "events_booking", "socle_invoice"
TABLES = ["events_instalment", "events_depositreminder", "events_supplement"]
KEYS = [
    *((table, "booking_id", BOOKING) for table in TABLES),
    (BOOKING, "penalty_invoice_id", INVOICE),
    (BOOKING, "invoice_id", INVOICE),
]


class Migration(migrations.Migration):
    dependencies = [("events", "0005_acomptes_et_facture")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
    ]

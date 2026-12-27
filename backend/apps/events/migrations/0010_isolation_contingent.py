"""Contingent de chambres : RLS et clés composées."""

from django.db import migrations

from apps.core.sql import composite, isolation

LODGING, LINE = "events_lodging", "events_lodgingline"
KEYS = [(LODGING, "booking_id", "events_booking"), (LINE, "lodging_id", LODGING)]


class Migration(migrations.Migration):
    dependencies = [("events", "0009_contingent_de_chambres")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in (LODGING, LINE)),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
    ]

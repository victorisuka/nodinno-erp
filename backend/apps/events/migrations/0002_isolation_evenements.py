"""Événements : RLS, clés composées, et zéro chevauchement garanti par la base (RG-ESP-01)."""

from django.db import migrations

from apps.core.sql import composite, isolation

PLACE, FILE = "core_establishment", "core_storedfile"
SPACE, PART, LAYOUT, RATE, PHOTO, RESOURCE, BOOKING, SLOT, OCCUPATION, USE = TABLES = [
    f"events_{name}"
    for name in (
        "space",
        "spacepart",
        "spacelayout",
        "spacerate",
        "spacephoto",
        "resource",
        "booking",
        "slot",
        "occupation",
        "resourceuse",
    )
]
KEYS = [
    (SPACE, "establishment_id", PLACE),
    (SPACE, "plan_id", FILE),
    (PART, "composite_id", SPACE),
    (PART, "simple_id", SPACE),
    (LAYOUT, "space_id", SPACE),
    (RATE, "space_id", SPACE),
    (PHOTO, "space_id", SPACE),
    (PHOTO, "file_id", FILE),
    (RESOURCE, "establishment_id", PLACE),
    (BOOKING, "establishment_id", PLACE),
    (BOOKING, "customer_id", "socle_customer"),
    (SLOT, "establishment_id", PLACE),
    (SLOT, "booking_id", BOOKING),
    (SLOT, "space_id", SPACE),
    (OCCUPATION, "slot_id", SLOT),
    (OCCUPATION, "space_id", SPACE),
    (USE, "slot_id", SLOT),
    (USE, "resource_id", RESOURCE),
]
# Fin non comprise : un montage peut commencer à la minute où le démontage précédent finit.
EXCLUSION = f"""
CREATE EXTENSION IF NOT EXISTS btree_gist;
ALTER TABLE {OCCUPATION} ADD CONSTRAINT events_no_overlap EXCLUDE USING gist (
    organisation_id WITH =, space_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&
) WHERE (is_blocking);
"""


class Migration(migrations.Migration):
    dependencies = [("events", "0001_espaces_dossiers_creneaux")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(EXCLUSION),
    ]

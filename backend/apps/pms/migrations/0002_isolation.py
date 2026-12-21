"""RLS du parc ; périodes de type et mises hors service sans chevauchement (RG-PAR-02)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "pms_amenity",
    "pms_roomtype",
    "pms_room",
    "pms_roomtypeperiod",
    "pms_connectingroom",
    "pms_roomblock",
]
KEYS = [
    ("pms_roomtype", "establishment_id", "core_establishment"),
    ("pms_room", "establishment_id", "core_establishment"),
    ("pms_room", "room_type_id", "pms_roomtype"),
    ("pms_roomtypeperiod", "room_id", "pms_room"),
    ("pms_roomtypeperiod", "room_type_id", "pms_roomtype"),
    ("pms_connectingroom", "room_a_id", "pms_room"),
    ("pms_connectingroom", "room_b_id", "pms_room"),
    ("pms_roomblock", "room_id", "pms_room"),
]
EXCLUSIONS = """
CREATE EXTENSION IF NOT EXISTS btree_gist;
ALTER TABLE pms_roomtypeperiod ADD CONSTRAINT room_type_period_no_overlap
    EXCLUDE USING gist (
        organisation_id WITH =, room_id WITH =, daterange(valid_from, valid_to, '[)') WITH &&
    );
ALTER TABLE pms_roomblock ADD CONSTRAINT room_block_no_overlap
    EXCLUDE USING gist (
        organisation_id WITH =, room_id WITH =, daterange(start_date, end_date, '[)') WITH &&
    );
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0001_parc"), ("core", "0018_isolation_evenements")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(EXCLUSIONS),
    ]

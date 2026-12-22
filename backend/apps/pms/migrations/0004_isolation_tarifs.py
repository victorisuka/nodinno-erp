"""RLS des tarifs ; saisons et tarifs sans chevauchement (RG-TAR-01), un supplément par sorte."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "pms_bookingsource",
    "pms_rateplan",
    "pms_season",
    "pms_seasonperiod",
    "pms_rate",
    "pms_supplement",
    "pms_stayrestriction",
]
KEYS = [
    ("pms_rateplan", "establishment_id", "core_establishment"),
    ("pms_rateplan", "company_id", "socle_customer"),
    ("pms_season", "establishment_id", "core_establishment"),
    ("pms_seasonperiod", "season_id", "pms_season"),
    ("pms_seasonperiod", "establishment_id", "core_establishment"),
    ("pms_rate", "establishment_id", "core_establishment"),
    ("pms_rate", "plan_id", "pms_rateplan"),
    ("pms_rate", "room_type_id", "pms_roomtype"),
    ("pms_rate", "season_id", "pms_season"),
    ("pms_supplement", "establishment_id", "core_establishment"),
    ("pms_supplement", "room_type_id", "pms_roomtype"),
    ("pms_stayrestriction", "establishment_id", "core_establishment"),
    ("pms_stayrestriction", "plan_id", "pms_rateplan"),
    ("pms_stayrestriction", "room_type_id", "pms_roomtype"),
]
NONE = "'00000000-0000-0000-0000-000000000000'::uuid"
RULES = f"""
ALTER TABLE pms_seasonperiod ADD CONSTRAINT season_period_no_overlap
    EXCLUDE USING gist (
        organisation_id WITH =, establishment_id WITH =,
        daterange(start_date, end_date, '[]') WITH &&
    );
ALTER TABLE pms_rate ADD CONSTRAINT rate_no_overlap
    EXCLUDE USING gist (
        organisation_id WITH =, plan_id WITH =, room_type_id WITH =,
        (COALESCE(season_id, {NONE})) WITH =, (COALESCE(weekday, -1)) WITH =,
        daterange(valid_from, valid_to, '[)') WITH &&
    );
CREATE UNIQUE INDEX supplement_one_per_kind ON pms_supplement
    (organisation_id, establishment_id, kind) WHERE room_type_id IS NULL;
CREATE UNIQUE INDEX supplement_one_per_kind_and_type ON pms_supplement
    (organisation_id, establishment_id, kind, room_type_id) WHERE room_type_id IS NOT NULL;
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0003_tarifs"), ("socle", "0017_isolation_factures_partagees")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(RULES),
    ]

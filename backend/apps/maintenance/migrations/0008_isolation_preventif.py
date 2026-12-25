"""Préventif, contrôles et contrats : RLS, clés composées, rapport de contrôle figé."""

from django.db import migrations

from apps.core.sql import composite, isolation

PLACE, FILE = "core_establishment", "core_storedfile"
LOCATION, FAMILY, TEAM, EQUIPMENT, ORDER = (
    f"maintenance_{name}" for name in ("location", "family", "team", "equipment", "workorder")
)
CONTRACT, COVERED, INSPECTION, PLAN, TASK, TARGET, SKIP, REPORT, WARNING = TABLES = [
    f"maintenance_{name}"
    for name in (
        "contract",
        "contractequipment",
        "inspection",
        "plan",
        "plantask",
        "plantarget",
        "planskip",
        "inspectionreport",
        "deadlinewarning",
    )
]
KEYS = [
    (CONTRACT, "establishment_id", PLACE),
    (CONTRACT, "file_id", FILE),
    (COVERED, "contract_id", CONTRACT),
    (COVERED, "equipment_id", EQUIPMENT),
    (INSPECTION, "establishment_id", PLACE),
    (INSPECTION, "equipment_id", EQUIPMENT),
    (INSPECTION, "location_id", LOCATION),
    (PLAN, "establishment_id", PLACE),
    (PLAN, "equipment_id", EQUIPMENT),
    (PLAN, "family_id", FAMILY),
    (PLAN, "location_id", LOCATION),
    (PLAN, "team_id", TEAM),
    (PLAN, "contract_id", CONTRACT),
    (TASK, "plan_id", PLAN),
    (TARGET, "plan_id", PLAN),
    (TARGET, "equipment_id", EQUIPMENT),
    (TARGET, "location_id", LOCATION),
    (SKIP, "target_id", TARGET),
    (REPORT, "inspection_id", INSPECTION),
    (REPORT, "order_id", ORDER),
    (REPORT, "file_id", FILE),
    (ORDER, "plan_id", PLAN),
    (ORDER, "target_id", TARGET),
    (ORDER, "inspection_id", INSPECTION),
]
RULES = f"""
CREATE FUNCTION maintenance_report_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un rapport de contrôle ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER report_frozen BEFORE UPDATE OR DELETE ON {REPORT}
    FOR EACH ROW EXECUTE FUNCTION maintenance_report_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("maintenance", "0007_preventif_controles_contrats")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(RULES),
    ]

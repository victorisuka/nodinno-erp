"""Formations, matériel, arrivées et départs : RLS, clés composées, certifications figées."""

from django.db import migrations

from apps.core.sql import composite, isolation

EMPLOYEE, POSITION, DEPARTMENT, CONTRACT, FILE, PLACE = (
    "hr_employee",
    "hr_position",
    "hr_department",
    "hr_contract",
    "core_storedfile",
    "core_establishment",
)
TRAINING, REQUIREMENT, SESSION, ATTENDEE, CERTIFICATE, ITEM, STEP, JOURNEY, TASK = TABLES = [
    f"hr_{name}"
    for name in (
        "training", "trainingrequirement", "trainingsession", "trainingattendee", "certificate",
        "issueditem", "journeystep", "journey", "journeytask",
    )
]  # fmt: skip
KEYS = [
    (REQUIREMENT, "training_id", TRAINING),
    (REQUIREMENT, "position_id", POSITION),
    (REQUIREMENT, "department_id", DEPARTMENT),
    (SESSION, "training_id", TRAINING),
    (SESSION, "establishment_id", PLACE),
    (ATTENDEE, "session_id", SESSION),
    (ATTENDEE, "employee_id", EMPLOYEE),
    (CERTIFICATE, "employee_id", EMPLOYEE),
    (CERTIFICATE, "training_id", TRAINING),
    (CERTIFICATE, "session_id", SESSION),
    (CERTIFICATE, "file_id", FILE),
    (ITEM, "employee_id", EMPLOYEE),
    (STEP, "position_id", POSITION),
    (STEP, "assignee_id", EMPLOYEE),
    (JOURNEY, "employee_id", EMPLOYEE),
    (JOURNEY, "contract_id", CONTRACT),
    (TASK, "journey_id", JOURNEY),
    (TASK, "assignee_id", EMPLOYEE),
]
RULES = f"""
-- Une certification ne change pas : son fichier se joint une fois, une erreur se retire une fois.
CREATE FUNCTION hr_certificate_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['file_id', 'withdrawn_reason', 'updated_at', 'updated_by_id'];
BEGIN
    IF TG_OP = 'DELETE'
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free
        OR (OLD.file_id IS NOT NULL AND NEW.file_id IS DISTINCT FROM OLD.file_id)
        OR (OLD.withdrawn_reason <> '' AND NEW.withdrawn_reason <> OLD.withdrawn_reason) THEN
        RAISE EXCEPTION 'Une certification est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER certificate_frozen BEFORE UPDATE OR DELETE ON {CERTIFICATE}
    FOR EACH ROW EXECUTE FUNCTION hr_certificate_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0016_formations_departs")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

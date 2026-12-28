"""Planning : RLS, clés composées, versions publiées figées, jamais deux créneaux à la fois."""

from django.db import migrations

from apps.core.sql import composite, isolation

PATTERN, NEED, SCHEDULE, SHIFT, NOTICE = TABLES = [
    f"hr_{name}"
    for name in ("shiftpattern", "staffingneed", "schedule", "shift", "schedulenotice")
]
DEPARTMENT, POSITION, EMPLOYEE = "hr_department", "hr_position", "hr_employee"
KEYS = [
    (PATTERN, "establishment_id", "core_establishment"),
    (NEED, "department_id", DEPARTMENT),
    (NEED, "position_id", POSITION),
    (SCHEDULE, "department_id", DEPARTMENT),
    (SHIFT, "schedule_id", SCHEDULE),
    (SHIFT, "employee_id", EMPLOYEE),
    (SHIFT, "position_id", POSITION),
    (NOTICE, "schedule_id", SCHEDULE),
    (NOTICE, "employee_id", EMPLOYEE),
]
RULES = f"""
-- Un planning publié ne change plus : une nouvelle version le remplace (RG-PLN-03).
CREATE FUNCTION hr_schedule_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['status', 'version', 'updated_at'];
BEGIN
    IF OLD.status = 'brouillon' THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP = 'DELETE' OR OLD.status <> 'publie' OR NEW.status <> 'remplace'
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Un planning publié est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER schedule_frozen BEFORE UPDATE OR DELETE ON {SCHEDULE}
    FOR EACH ROW EXECUTE FUNCTION hr_schedule_frozen();

-- Ses créneaux non plus : ils cessent seulement d'être en vigueur.
CREATE FUNCTION hr_shift_frozen() RETURNS trigger AS $$
DECLARE
    free text[] := ARRAY['in_force', 'updated_at'];
    parent uuid := CASE WHEN TG_OP = 'INSERT' THEN NEW.schedule_id ELSE OLD.schedule_id END;
    state text;
BEGIN
    SELECT status INTO state FROM {SCHEDULE} WHERE id = parent;
    IF state = 'brouillon' THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP <> 'UPDATE' OR NEW.in_force
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Un créneau publié est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER shift_frozen BEFORE INSERT OR UPDATE OR DELETE ON {SHIFT}
    FOR EACH ROW EXECUTE FUNCTION hr_shift_frozen();

-- Une personne n'a jamais deux créneaux publiés au même moment, dans toute l'organisation.
ALTER TABLE {SHIFT} ADD CONSTRAINT hr_shift_once EXCLUDE USING gist (
    organisation_id WITH =, employee_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&
) WHERE (in_force AND employee_id IS NOT NULL);
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0005_planning")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

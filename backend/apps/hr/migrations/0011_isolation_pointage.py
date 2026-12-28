"""Pointage : RLS, clés composées, pointages figés, tablette retrouvée par sa clé."""

from django.db import migrations

from apps.core.sql import composite, isolation

TERMINAL, CODE, ATTEMPT, ENTRY, SHEET = TABLES = [
    f"hr_{name}"
    for name in ("clockterminal", "clockcode", "clockattempt", "timeentry", "timesheetday")
]
ESTABLISHMENT, EMPLOYEE = "core_establishment", "hr_employee"
KEYS = [
    (TERMINAL, "establishment_id", ESTABLISHMENT),
    (CODE, "employee_id", EMPLOYEE),
    (ATTEMPT, "employee_id", EMPLOYEE),
    (ATTEMPT, "terminal_id", TERMINAL),
    (ENTRY, "employee_id", EMPLOYEE),
    (ENTRY, "establishment_id", ESTABLISHMENT),
    (ENTRY, "terminal_id", TERMINAL),
    (ENTRY, "replaces_id", ENTRY),
    (SHEET, "employee_id", EMPLOYEE),
    (SHEET, "department_id", "hr_department"),
    (SHEET, "contract_id", "hr_contract"),
]
RULES = f"""
-- La tablette n'a pas de session : la seule ligne qui porte cette empreinte se lit.
CREATE POLICY by_token ON {TERMINAL} FOR SELECT
    USING (NULLIF(current_setting('app.lookup_token', true), '') IN (key_hash, pairing_hash));

-- Un pointage se corrige par une autre ligne (RG-PTG-01).
CREATE FUNCTION hr_timeentry_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un pointage est non modifiable'
        USING ERRCODE = 'integrity_constraint_violation';
END $$ LANGUAGE plpgsql;
CREATE TRIGGER timeentry_frozen BEFORE UPDATE OR DELETE ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION hr_timeentry_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0010_pointage")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

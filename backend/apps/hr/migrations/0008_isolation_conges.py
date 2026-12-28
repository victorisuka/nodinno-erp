"""Congés : RLS, clés composées, mouvements figés, jamais deux absences approuvées à la fois."""

from django.db import migrations

from apps.core.sql import composite, isolation

TYPE, HOLIDAY, CLOSED, REQUEST, MOVEMENT = TABLES = [
    f"hr_{name}"
    for name in ("absencetype", "holiday", "closedperiod", "leaverequest", "leavemovement")
]
ESTABLISHMENT, DEPARTMENT, EMPLOYEE = "core_establishment", "hr_department", "hr_employee"
KEYS = [
    (HOLIDAY, "establishment_id", ESTABLISHMENT),
    (CLOSED, "establishment_id", ESTABLISHMENT),
    (CLOSED, "department_id", DEPARTMENT),
    (REQUEST, "employee_id", EMPLOYEE),
    (REQUEST, "type_id", TYPE),
    (REQUEST, "department_id", DEPARTMENT),
    (MOVEMENT, "employee_id", EMPLOYEE),
    (MOVEMENT, "contract_id", "hr_contract"),
    (MOVEMENT, "request_id", REQUEST),
]
RULES = f"""
-- Un solde se corrige par un autre mouvement (RG-CGE-01).
CREATE FUNCTION hr_leavemovement_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un mouvement de congé est non modifiable'
        USING ERRCODE = 'integrity_constraint_violation';
END $$ LANGUAGE plpgsql;
CREATE TRIGGER leavemovement_frozen BEFORE UPDATE OR DELETE ON {MOVEMENT}
    FOR EACH ROW EXECUTE FUNCTION hr_leavemovement_frozen();

ALTER TABLE {REQUEST} ADD CONSTRAINT hr_leave_request_once EXCLUDE USING gist (
    organisation_id WITH =, employee_id WITH =, daterange(starts_on, ends_on, '[]') WITH &&
) WHERE (status = 'approuvee');
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0007_conges")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

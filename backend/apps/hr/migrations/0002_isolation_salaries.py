"""Salariés : RLS, clés composées, matricule figé, affectations sans chevauchement."""

from django.db import migrations

from apps.core.sql import composite, isolation

HOUSE = "core_establishment"
EMPLOYEE, PRIVATE, BANK, COUNTER, DEPARTMENT, POSITION, ASSIGNMENT = TABLES = [
    f"hr_{name}"
    for name in (
        "employee", "employeeprivate", "employeebank", "employeecounter", "department",
        "position", "assignment",
    )
]
KEYS = [
    (EMPLOYEE, "photo_id", "core_storedfile"),
    (EMPLOYEE, "membership_id", "core_membership"),
    (PRIVATE, "employee_id", EMPLOYEE),
    (BANK, "employee_id", EMPLOYEE),
    (DEPARTMENT, "establishment_id", HOUSE),
    (DEPARTMENT, "manager_id", EMPLOYEE),
    (ASSIGNMENT, "employee_id", EMPLOYEE),
    (ASSIGNMENT, "establishment_id", HOUSE),
    (ASSIGNMENT, "position_id", POSITION),
]
PERIOD = "daterange(starts_on, ends_on, '[]') WITH &&"
RULES = f"""
CREATE EXTENSION IF NOT EXISTS btree_gist;
-- Le matricule figure sur des documents remis : il ne change plus (3.1).
CREATE TRIGGER frozen_number BEFORE UPDATE ON {EMPLOYEE}
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('number');
-- L'affectation est dans l'établissement de son service.
ALTER TABLE {DEPARTMENT} ADD CONSTRAINT hr_department_place
    UNIQUE (organisation_id, establishment_id, id);
ALTER TABLE {ASSIGNMENT} ADD CONSTRAINT hr_assignment_department_fk
    FOREIGN KEY (organisation_id, establishment_id, department_id)
    REFERENCES {DEPARTMENT} (organisation_id, establishment_id, id)
    DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE {ASSIGNMENT} ADD CONSTRAINT hr_assignment_one_main EXCLUDE USING gist (
    organisation_id WITH =, employee_id WITH =, {PERIOD}
) WHERE (is_main);
ALTER TABLE {ASSIGNMENT} ADD CONSTRAINT hr_assignment_once EXCLUDE USING gist (
    organisation_id WITH =, employee_id WITH =, department_id WITH =, position_id WITH =, {PERIOD}
);
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0001_salaries")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

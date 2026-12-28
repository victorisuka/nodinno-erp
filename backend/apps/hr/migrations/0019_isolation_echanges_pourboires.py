"""Échanges, besoins calculés et pourboires : RLS, clés composées, répartition figée."""

from django.db import migrations

from apps.core.sql import composite, isolation

EMPLOYEE, POSITION, DEPARTMENT, CONTRACT, SHIFT, PLACE, ENTITY = (
    "hr_employee",
    "hr_position",
    "hr_department",
    "hr_contract",
    "hr_shift",
    "core_establishment",
    "core_legalentity",
)
STAFFING, SWAP, RULE, RULE_DEPARTMENT, RULE_WEIGHT, POOL, LINE, SHARE = TABLES = [
    f"hr_{name}"
    for name in (
        "staffingrule", "shiftswap", "tiprule", "tipruledepartment", "tipruleweight",
        "tippool", "tipline", "tipshare",
    )
]  # fmt: skip
KEYS = [
    (STAFFING, "department_id", DEPARTMENT),
    (STAFFING, "position_id", POSITION),
    (SWAP, "shift_id", SHIFT),
    (SWAP, "return_shift_id", SHIFT),
    (SWAP, "giver_id", EMPLOYEE),
    (SWAP, "taker_id", EMPLOYEE),
    (RULE, "establishment_id", PLACE),
    (RULE_DEPARTMENT, "rule_id", RULE),
    (RULE_DEPARTMENT, "department_id", DEPARTMENT),
    (RULE_WEIGHT, "rule_id", RULE),
    (RULE_WEIGHT, "position_id", POSITION),
    (POOL, "establishment_id", PLACE),
    (LINE, "pool_id", POOL),
    (LINE, "employee_id", EMPLOYEE),
    (SHARE, "pool_id", POOL),
    (SHARE, "employee_id", EMPLOYEE),
    (SHARE, "legal_entity_id", ENTITY),
    (SHARE, "contract_id", CONTRACT),
]
RULES = f"""
-- Une répartition faite ne change plus, ni ses parts, ni les encaissements qu'elle couvre.
CREATE FUNCTION hr_tip_pool_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'repartie' THEN
        RAISE EXCEPTION 'Une répartition de pourboires est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER tip_pool_frozen BEFORE UPDATE OR DELETE ON {POOL}
    FOR EACH ROW EXECUTE FUNCTION hr_tip_pool_frozen();

CREATE FUNCTION hr_tip_content_frozen() RETURNS trigger AS $$
DECLARE pool uuid := CASE WHEN TG_OP = 'INSERT' THEN NEW.pool_id ELSE OLD.pool_id END;
BEGIN
    IF EXISTS (SELECT 1 FROM {POOL} WHERE id = pool AND status = 'repartie') THEN
        RAISE EXCEPTION 'Une répartition de pourboires est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER tip_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION hr_tip_content_frozen();
CREATE TRIGGER tip_share_frozen BEFORE INSERT OR UPDATE OR DELETE ON {SHARE}
    FOR EACH ROW EXECUTE FUNCTION hr_tip_content_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0018_echanges_pourboires")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

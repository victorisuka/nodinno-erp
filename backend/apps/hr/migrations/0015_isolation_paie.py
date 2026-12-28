"""Éléments variables de paie : RLS, clés composées, périodes sans chevauchement, lignes figées."""

from django.db import migrations

from apps.core.sql import composite, isolation

ENTITY, FILE, EMPLOYEE, CONTRACT = (
    "core_legalentity",
    "core_storedfile",
    "hr_employee",
    "hr_contract",
)
PERIOD, WAIVER, RUBRIC, ENTRY, ITEM, CODE, EXPORT = TABLES = [
    f"hr_payroll{name}"
    for name in ("period", "waiver", "rubric", "entry", "item", "code", "export")
]
KEYS = [
    (PERIOD, "legal_entity_id", ENTITY),
    (WAIVER, "period_id", PERIOD),
    (WAIVER, "employee_id", EMPLOYEE),
    (ENTRY, "employee_id", EMPLOYEE),
    (ENTRY, "legal_entity_id", ENTITY),
    (ENTRY, "contract_id", CONTRACT),
    (ENTRY, "rubric_id", RUBRIC),
    (ENTRY, "file_id", FILE),
    (ITEM, "period_id", PERIOD),
    (ITEM, "fact_period_id", PERIOD),
    (ITEM, "employee_id", EMPLOYEE),
    (ITEM, "contract_id", CONTRACT),
    (CODE, "legal_entity_id", ENTITY),
    (EXPORT, "period_id", PERIOD),
    (EXPORT, "file_id", FILE),
]
RULES = f"""
ALTER TABLE {PERIOD} ADD CONSTRAINT hr_payroll_period_once EXCLUDE USING gist (
    organisation_id WITH =, legal_entity_id WITH =, daterange(starts_on, ends_on, '[]') WITH &&
);

-- Une période clôturée ne se rouvre pas ; elle devient seulement « exportée » (RG-EVP-03).
CREATE FUNCTION hr_payrollperiod_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['status', 'version', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.status IN ('ouverte', 'en_controle') AND TG_OP = 'UPDATE' THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' OR NEW.status <> 'exportee'
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Une période de paie clôturée est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER payrollperiod_frozen BEFORE UPDATE OR DELETE ON {PERIOD}
    FOR EACH ROW EXECUTE FUNCTION hr_payrollperiod_frozen();

CREATE FUNCTION hr_payrollitem_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Une ligne de paie transmise est non modifiable'
        USING ERRCODE = 'integrity_constraint_violation';
END $$ LANGUAGE plpgsql;
CREATE TRIGGER payrollitem_frozen BEFORE UPDATE OR DELETE ON {ITEM}
    FOR EACH ROW EXECUTE FUNCTION hr_payrollitem_frozen();

-- Un montant accordé garde sa valeur : on l'arrête ou on l'annule.
CREATE FUNCTION hr_payrollentry_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['status', 'ends_on', 'answer', 'version', 'updated_at',
                             'updated_by_id'];
BEGIN
    IF OLD.status = 'proposee' AND TG_OP = 'UPDATE' THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Un montant accordé est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER payrollentry_frozen BEFORE UPDATE OR DELETE ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION hr_payrollentry_frozen();

-- Le fichier peut expirer ; la trace de ce qui a été remis reste.
CREATE FUNCTION hr_payrollexport_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['file_id', 'updated_at', 'updated_by_id'];
BEGIN
    IF TG_OP = 'DELETE' OR NEW.file_id IS NOT NULL
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Un export de paie est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER payrollexport_frozen BEFORE UPDATE OR DELETE ON {EXPORT}
    FOR EACH ROW EXECUTE FUNCTION hr_payrollexport_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0014_paie")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

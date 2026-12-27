"""Contrats, documents, règles sociales : RLS, clés composées, contrats signés figés."""

from django.db import migrations

from apps.core.sql import composite, isolation

ENTITY, FILE = "core_legalentity", "core_storedfile"
CONTRACT, VERSION, SUSPENSION, DOCUMENT, RULE, TEMPLATE, NOTICE = TABLES = [
    f"hr_{name}"
    for name in (
        "contract", "contractversion", "contractsuspension", "employeedocument", "socialrule",
        "documenttemplate", "deadlinenotice",
    )
]
KEYS = [
    ("hr_assignment", "contract_id", CONTRACT),
    (CONTRACT, "employee_id", "hr_employee"),
    (CONTRACT, "legal_entity_id", ENTITY),
    (CONTRACT, "renews_id", CONTRACT),
    (VERSION, "contract_id", CONTRACT),
    (VERSION, "position_id", "hr_position"),
    (VERSION, "file_id", FILE),
    (SUSPENSION, "contract_id", CONTRACT),
    (DOCUMENT, "employee_id", "hr_employee"),
    (DOCUMENT, "file_id", FILE),
    (RULE, "legal_entity_id", ENTITY),
]
RULES = f"""
-- Un contrat signé ne change plus : seuls son état et sa fin avancent (H3, RG-CTR-02).
CREATE FUNCTION hr_contract_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['status', 'ended_on', 'end_reason', 'version', 'updated_at'];
BEGIN
    IF OLD.signed_on IS NULL THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP = 'DELETE' OR OLD.status IN ('termine', 'abandonne')
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Un contrat signé est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER contract_frozen BEFORE UPDATE OR DELETE ON {CONTRACT}
    FOR EACH ROW EXECUTE FUNCTION hr_contract_frozen();

-- Des conditions signées non plus ; la version signée s'y joint une seule fois.
CREATE FUNCTION hr_contractversion_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['file_id', 'version', 'updated_at'];
BEGIN
    IF OLD.signed_on IS NULL THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP = 'DELETE' OR OLD.file_id IS NOT NULL
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Un contrat signé est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER contractversion_frozen BEFORE UPDATE OR DELETE ON {VERSION}
    FOR EACH ROW EXECUTE FUNCTION hr_contractversion_frozen();

-- Une règle validée garde sa valeur : on la termine ou on la retire (H7).
CREATE FUNCTION hr_socialrule_frozen() RETURNS trigger AS $$
DECLARE free text[] := ARRAY['valid_to', 'withdrawn', 'updated_at'];
BEGIN
    IF TG_OP = 'DELETE' OR OLD.withdrawn
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Une règle validée est non modifiable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER socialrule_frozen BEFORE UPDATE OR DELETE ON {RULE}
    FOR EACH ROW EXECUTE FUNCTION hr_socialrule_frozen();

-- Deux contrats signés dans la même société ne se chevauchent pas, sauf accord motivé (RG-CTR-01).
ALTER TABLE {CONTRACT} ADD CONSTRAINT hr_contract_once EXCLUDE USING gist (
    organisation_id WITH =, employee_id WITH =, legal_entity_id WITH =,
    daterange(starts_on, COALESCE(ended_on, ends_on), '[]') WITH &&
) WHERE (signed_on IS NOT NULL AND NOT parallel AND status <> 'abandonne');
ALTER TABLE {RULE} ADD CONSTRAINT hr_social_rule_once EXCLUDE USING gist (
    organisation_id WITH =, country WITH =, code WITH =,
    COALESCE(legal_entity_id, '00000000-0000-0000-0000-000000000000'::uuid) WITH =,
    daterange(valid_from, valid_to, '[]') WITH &&
) WHERE (NOT withdrawn);
"""


class Migration(migrations.Migration):
    dependencies = [("hr", "0003_contrats")]
    operations = [
        *[migrations.RunSQL(isolation(table), migrations.RunSQL.noop) for table in TABLES],
        *[migrations.RunSQL(composite(*key), migrations.RunSQL.noop) for key in KEYS],
        migrations.RunSQL(RULES, migrations.RunSQL.noop),
    ]

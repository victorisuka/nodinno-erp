"""Droits du compte applicatif, Row-Level Security et champs figés.

L'ORM ne gère pas ces éléments : toute nouvelle table cliente doit ajouter les siens.
"""

from django.db import migrations

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"
USER = "NULLIF(current_setting('app.user_id', true), '')::uuid"

GRANTS = """
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nodinno_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nodinno_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO nodinno_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO nodinno_app;
REVOKE INSERT, UPDATE, DELETE ON django_migrations FROM nodinno_app;
REVOKE UPDATE, DELETE ON core_auditlog FROM nodinno_app;
"""


def rls(table: str) -> str:
    return f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
"""


def tenant_writes(table: str, column: str) -> str:
    check = f"{column} = {ORG}"
    return f"""
CREATE POLICY tenant_insert ON {table} FOR INSERT WITH CHECK ({check});
CREATE POLICY tenant_update ON {table} FOR UPDATE USING ({check}) WITH CHECK ({check});
CREATE POLICY tenant_delete ON {table} FOR DELETE USING ({check});
"""


# Sans organisation choisie, une personne ne voit que ses adhésions et leurs organisations.
POLICIES = (
    rls("core_organisation")
    + f"""
CREATE POLICY tenant_select ON core_organisation FOR SELECT USING (
    id = {ORG}
    OR ({ORG} IS NULL AND id IN (
        SELECT organisation_id FROM core_membership WHERE user_id = {USER}))
);
"""
    + tenant_writes("core_organisation", "id")
    + rls("core_membership")
    + f"""
CREATE POLICY tenant_select ON core_membership FOR SELECT USING (
    organisation_id = {ORG} OR ({ORG} IS NULL AND user_id = {USER})
);
"""
    + tenant_writes("core_membership", "organisation_id")
    + rls("core_legalentity")
    + f"""
CREATE POLICY tenant_select ON core_legalentity FOR SELECT USING (organisation_id = {ORG});
"""
    + tenant_writes("core_legalentity", "organisation_id")
    + rls("core_auditlog")
    + f"""
CREATE POLICY tenant_select ON core_auditlog FOR SELECT USING (organisation_id = {ORG});
CREATE POLICY tenant_insert ON core_auditlog FOR INSERT
    WITH CHECK (organisation_id IS NOT DISTINCT FROM {ORG});
"""
)

FROZEN = """
CREATE FUNCTION core_reject_frozen_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF to_jsonb(NEW) -> TG_ARGV[0] IS DISTINCT FROM to_jsonb(OLD) -> TG_ARGV[0] THEN
        RAISE EXCEPTION '% est non modifiable sur %', TG_ARGV[0], TG_TABLE_NAME
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER frozen_code BEFORE UPDATE ON core_organisation
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('code');
CREATE TRIGGER frozen_organisation BEFORE UPDATE ON core_membership
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('organisation_id');
CREATE TRIGGER frozen_organisation BEFORE UPDATE ON core_legalentity
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('organisation_id');
"""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    # Sans retour arrière automatique : retirer l'isolation doit être un acte explicite.
    operations = [
        migrations.RunSQL(GRANTS),
        migrations.RunSQL(POLICIES),
        migrations.RunSQL(FROZEN),
    ]

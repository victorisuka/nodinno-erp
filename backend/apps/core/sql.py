"""SQL des migrations d'isolation, partagé par le CORE et les modules (spécifications 4.2).

Toute table cliente active la RLS forcée, fige organisation_id et ne référence que des lignes
de sa propre organisation, par une clé étrangère composée (organisation_id, id).
"""

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"


def isolation(table: str) -> str:
    check = f"organisation_id = {ORG}"
    return f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_all ON {table} USING ({check}) WITH CHECK ({check});
CREATE TRIGGER frozen_organisation BEFORE UPDATE ON {table}
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('organisation_id');
"""


def composite(table: str, column: str, target: str) -> str:
    return f"""
ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_tenant_fk
    FOREIGN KEY (organisation_id, {column}) REFERENCES {target} (organisation_id, id)
    DEFERRABLE INITIALLY DEFERRED;
"""

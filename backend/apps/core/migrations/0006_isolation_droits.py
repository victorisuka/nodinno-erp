"""RLS des tables de droits et clés étrangères composées (spécifications CORE, 4.2)."""

from django.db import migrations

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"

TABLES = [
    "core_establishment",
    "core_role",
    "core_rolepermission",
    "core_rolegroup",
    "core_roleassignment",
    "core_roleassignmentestablishment",
]

# (table, colonne, table visée) : une référence ne peut pas pointer chez un autre client.
COMPOSITE_KEYS = [
    ("core_invitation", "membership_id", "core_membership"),
    ("core_establishment", "legal_entity_id", "core_legalentity"),
    ("core_establishment", "parent_id", "core_establishment"),
    ("core_rolepermission", "role_id", "core_role"),
    ("core_rolegroup", "role_id", "core_role"),
    ("core_roleassignment", "membership_id", "core_membership"),
    ("core_roleassignment", "role_id", "core_role"),
    ("core_roleassignmentestablishment", "assignment_id", "core_roleassignment"),
    ("core_roleassignmentestablishment", "establishment_id", "core_establishment"),
]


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


class Migration(migrations.Migration):
    dependencies = [("core", "0005_droits")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*k) for k in COMPOSITE_KEYS)),
    ]

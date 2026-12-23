"""RLS et clés composées des approbations ; une décision écrite ne change plus (RG-APP-07)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "core_approvalpolicy",
    "core_approvalpolicystep",
    "core_approval",
    "core_approvalstep",
    "core_approvaldecision",
    "core_approvaldelegation",
]
KEYS = [
    ("core_approvalpolicy", "establishment_id", "core_establishment"),
    ("core_approvalpolicystep", "policy_id", "core_approvalpolicy"),
    ("core_approvalpolicystep", "role_id", "core_role"),
    ("core_approval", "establishment_id", "core_establishment"),
    ("core_approvalstep", "approval_id", "core_approval"),
    ("core_approvalstep", "role_id", "core_role"),
    ("core_approvaldecision", "approval_id", "core_approval"),
    ("core_approvaldecision", "step_id", "core_approvalstep"),
    ("core_approvaldelegation", "delegator_id", "core_membership"),
    ("core_approvaldelegation", "delegate_id", "core_membership"),
]
# Ce sur quoi porte l'accord ne change plus après la soumission.
FROZEN = "".join(
    f"CREATE TRIGGER frozen_{column} BEFORE UPDATE ON {table} FOR EACH ROW"
    f" EXECUTE FUNCTION core_reject_frozen_change('{column}');\n"
    for table, columns in {
        "core_approval": ("object_id", "object_version", "amount", "currency", "authors"),
        "core_approvalstep": ("approval_id", "position", "role_id"),
    }.items()
    for column in columns
)
DECISIONS = """
CREATE FUNCTION core_approval_decision_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Une décision d''approbation ne se modifie pas.'
        USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER decision_frozen BEFORE UPDATE OR DELETE ON core_approvaldecision
    FOR EACH ROW EXECUTE FUNCTION core_approval_decision_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0022_approbations")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
        migrations.RunSQL(DECISIONS),
    ]

"""RLS des tables d'identité (spécifications CORE, 4.2).

Elles sont lues avant que l'organisation soit connue : une ligne est visible par la personne
elle-même, par l'organisation dont elle est membre, ou par qui présente la valeur exacte
(e-mail, code d'organisation, empreinte de jeton).
"""

from django.db import migrations

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"
USER = "NULLIF(current_setting('app.user_id', true), '')::uuid"


def looked_up(name: str) -> str:
    return f"NULLIF(current_setting('app.lookup_{name}', true), '')"


def members(column: str) -> str:
    return f"{column} IN (SELECT user_id FROM core_membership WHERE organisation_id = {ORG})"


def rls(table: str) -> str:
    return f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
"""


USER_ROWS = f"id = {USER} OR {members('id')}"
TOKEN_ROWS = f"user_id = {USER} OR token_hash = {looked_up('token')}"

POLICIES = (
    rls("core_user")
    + f"""
CREATE POLICY identity_select ON core_user FOR SELECT
    USING ({USER_ROWS} OR lower(email) = {looked_up('email')});
CREATE POLICY identity_insert ON core_user FOR INSERT WITH CHECK (true);
CREATE POLICY identity_update ON core_user FOR UPDATE
    USING ({USER_ROWS}) WITH CHECK ({USER_ROWS});
"""
    + rls("core_usermfa")
    + f"""
CREATE POLICY identity_all ON core_usermfa USING (user_id = {USER}) WITH CHECK (user_id = {USER});
"""
    + rls("core_passwordresettoken")
    + f"""
CREATE POLICY identity_select ON core_passwordresettoken FOR SELECT USING ({TOKEN_ROWS});
CREATE POLICY identity_insert ON core_passwordresettoken FOR INSERT
    WITH CHECK (user_id = {USER});
CREATE POLICY identity_update ON core_passwordresettoken FOR UPDATE
    USING (user_id = {USER}) WITH CHECK (user_id = {USER});
"""
    + rls("core_invitation")
    + f"""
CREATE POLICY tenant_select ON core_invitation FOR SELECT
    USING (organisation_id = {ORG} OR token_hash = {looked_up('token')});
CREATE POLICY tenant_insert ON core_invitation FOR INSERT
    WITH CHECK (organisation_id = {ORG});
CREATE POLICY tenant_update ON core_invitation FOR UPDATE
    USING (organisation_id = {ORG}) WITH CHECK (organisation_id = {ORG});
CREATE TRIGGER frozen_organisation BEFORE UPDATE ON core_invitation
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('organisation_id');

CREATE POLICY login_select ON core_organisation FOR SELECT
    USING (code = {looked_up('code')});
"""
)


class Migration(migrations.Migration):
    dependencies = [("core", "0003_identite")]

    operations = [migrations.RunSQL(POLICIES)]

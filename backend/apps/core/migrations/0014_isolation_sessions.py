"""RLS des sessions : la personne voit les siennes, son organisation celles de ses membres."""

from django.db import migrations

ORG = "NULLIF(current_setting('app.organisation_id', true), '')::uuid"
USER = "NULLIF(current_setting('app.user_id', true), '')::uuid"
PLATFORM = "current_setting('app.platform', true) = 'on'"
ROWS = (
    f"user_id = {USER} OR user_id IN "
    f"(SELECT user_id FROM core_membership WHERE organisation_id = {ORG}) OR {PLATFORM}"
)

SQL = f"""
ALTER TABLE core_usersession ENABLE ROW LEVEL SECURITY;
ALTER TABLE core_usersession FORCE ROW LEVEL SECURITY;
CREATE POLICY session_select ON core_usersession FOR SELECT USING ({ROWS});
CREATE POLICY session_insert ON core_usersession FOR INSERT WITH CHECK (user_id = {USER});
CREATE POLICY session_update ON core_usersession FOR UPDATE USING ({ROWS}) WITH CHECK ({ROWS});
REVOKE DELETE ON core_usersession FROM nodinno_app;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0013_sessions")]

    operations = [migrations.RunSQL(SQL)]

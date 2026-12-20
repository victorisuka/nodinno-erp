"""Console plateforme et accès support (spécifications CORE, 4.4 et 12.7).

Le drapeau app.platform, posé par la seule console après contrôle des droits du personnel,
ouvre les organisations, adhésions et identités, l'audit propre à la plateforme et les accès
support. Il n'ouvre aucune donnée métier : les autres tables gardent leur seule politique
d'organisation.
"""

from django.db import migrations

from apps.core.sql import isolation

PLATFORM = "current_setting('app.platform', true) = 'on'"
USER = "NULLIF(current_setting('app.user_id', true), '')::uuid"

SQL = (
    isolation("core_supportaccess")
    + f"""
CREATE POLICY platform_select ON core_supportaccess FOR SELECT USING ({PLATFORM});
CREATE POLICY platform_all ON core_organisation USING ({PLATFORM}) WITH CHECK ({PLATFORM});
CREATE POLICY platform_select ON core_membership FOR SELECT USING ({PLATFORM});
CREATE POLICY platform_select ON core_user FOR SELECT USING ({PLATFORM});
CREATE POLICY platform_update ON core_user FOR UPDATE USING ({PLATFORM}) WITH CHECK ({PLATFORM});
CREATE POLICY platform_select ON core_auditlog FOR SELECT
    USING ({PLATFORM} AND organisation_id IS NULL);

ALTER TABLE core_platformstaffpermission ENABLE ROW LEVEL SECURITY;
ALTER TABLE core_platformstaffpermission FORCE ROW LEVEL SECURITY;
CREATE POLICY own_select ON core_platformstaffpermission FOR SELECT
    USING (user_id = {USER} OR {PLATFORM});
CREATE POLICY platform_insert ON core_platformstaffpermission FOR INSERT WITH CHECK ({PLATFORM});
CREATE POLICY platform_delete ON core_platformstaffpermission FOR DELETE USING ({PLATFORM});
"""
)


class Migration(migrations.Migration):
    dependencies = [("core", "0011_console_support")]

    operations = [migrations.RunSQL(SQL)]

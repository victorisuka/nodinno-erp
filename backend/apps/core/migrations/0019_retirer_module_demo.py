"""Retrait du module fictif « demo » (décision B7, 0019).

Le CORE n'importe aucun module : ce nettoyage ne touche que des codes en texte et une table
devenue orpheline. Il passe organisation par organisation, la RLS étant forcée.
"""

from django.db import migrations

CLEAN = (
    "DELETE FROM core_establishmentmodule WHERE module_code = 'demo'",
    "DELETE FROM core_organisationmodule WHERE module_code = 'demo'",
    "DELETE FROM core_rolepermission WHERE code LIKE 'demo\\_note.%%'",
    "DELETE FROM core_settingvalue WHERE key LIKE 'demo.%%'",
    "DELETE FROM core_numbersequence WHERE document_type = 'demo_note'",
)


def remove(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.platform', 'on', true)")
        cursor.execute("SELECT id FROM core_organisation")
        organisations = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT set_config('app.platform', '', true)")
        for organisation_id in organisations:
            cursor.execute(
                "SELECT set_config('app.organisation_id', %s, true)", [str(organisation_id)]
            )
            for statement in CLEAN:
                cursor.execute(statement)
        cursor.execute("SELECT set_config('app.organisation_id', '', true)")
        cursor.execute("DELETE FROM core_platformsetting WHERE key LIKE 'demo.%%'")
        cursor.execute("DROP TABLE IF EXISTS demo_note CASCADE")
        cursor.execute(
            "DELETE FROM auth_permission WHERE content_type_id IN"
            " (SELECT id FROM django_content_type WHERE app_label = 'demo')"
        )
        cursor.execute("DELETE FROM django_content_type WHERE app_label = 'demo'")
        cursor.execute("DELETE FROM django_migrations WHERE app = 'demo'")


class Migration(migrations.Migration):
    dependencies = [("core", "0018_isolation_evenements")]

    operations = [migrations.RunPython(remove, migrations.RunPython.noop)]

"""Un dépôt de départ là où « Stock » était déjà activé quand il n'était qu'annoncé.

Le propriétaire de la base est lui aussi soumis au RLS : il n'est levé que le temps de l'ajout.
"""

from django.db import migrations

TABLES = ("core_establishmentmodule", "inventory_warehouse")
ADD = """
INSERT INTO inventory_warehouse
    (id, created_at, updated_at, organisation_id, establishment_id, name, location,
     is_default, status, version)
SELECT gen_random_uuid(), now(), now(), m.organisation_id, m.establishment_id, 'Réserve', '',
       true, 'actif', 1
FROM core_establishmentmodule m
WHERE m.module_code = 'inventory'
  AND NOT EXISTS (
      SELECT 1 FROM inventory_warehouse w WHERE w.establishment_id = m.establishment_id
  );
"""


class Migration(migrations.Migration):
    dependencies = [("inventory", "0002_isolation_stock")]

    operations = [
        migrations.RunSQL(
            [f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY" for t in TABLES]
            + [ADD]
            # Les contrôles différés s'exécutent avant de retoucher la table.
            + ["SET CONSTRAINTS ALL IMMEDIATE"]
            + [f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY" for t in TABLES]
        )
    ]

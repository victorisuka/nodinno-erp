"""Le reçu provisoire repris sur une facture émise est figé avec elle (décision 0055)."""

from importlib import import_module

from django.db import migrations

# Version en vigueur du verrou.
SHARED = import_module("apps.socle.migrations.0017_isolation_factures_partagees")
FROZEN = "NEW.part_number IS DISTINCT FROM OLD.part_number"
AFTER = SHARED.FUNCTION.replace(
    FROZEN, f"{FROZEN} OR NEW.receipt_reference IS DISTINCT FROM OLD.receipt_reference"
)


class Migration(migrations.Migration):
    dependencies = [("socle", "0026_recu_provisoire")]

    operations = [migrations.RunSQL(AFTER, SHARED.FUNCTION)]

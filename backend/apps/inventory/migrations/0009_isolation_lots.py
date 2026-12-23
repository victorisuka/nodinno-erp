"""RLS et clés composées des lots ; ce qu'un mouvement a pris ou rangé ne change plus."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["inventory_stockbatch", "inventory_stockmovementbatch"]
KEYS = [
    ("inventory_stockbatch", "item_id", "inventory_stockitem"),
    ("inventory_stockbatch", "warehouse_id", "inventory_warehouse"),
    ("inventory_stockmovementbatch", "movement_id", "inventory_stockmovement"),
    ("inventory_stockmovementbatch", "batch_id", "inventory_stockbatch"),
]
FROZEN = """
CREATE TRIGGER movement_batch_frozen BEFORE UPDATE OR DELETE ON inventory_stockmovementbatch
    FOR EACH ROW EXECUTE FUNCTION inventory_movement_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("inventory", "0008_lots_dates")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

"""RLS et clés composées du stock ; un mouvement écrit ne change plus (RG-INV-02)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "inventory_warehouse",
    "inventory_stockitem",
    "inventory_stocklevel",
    "inventory_stockmovement",
]
KEYS = [
    ("inventory_warehouse", "establishment_id", "core_establishment"),
    ("inventory_stockitem", "establishment_id", "core_establishment"),
    ("inventory_stocklevel", "item_id", "inventory_stockitem"),
    ("inventory_stocklevel", "warehouse_id", "inventory_warehouse"),
    ("inventory_stockmovement", "establishment_id", "core_establishment"),
    ("inventory_stockmovement", "item_id", "inventory_stockitem"),
    ("inventory_stockmovement", "warehouse_id", "inventory_warehouse"),
    ("inventory_stockmovement", "reverses_id", "inventory_stockmovement"),
]
FROZEN = """
CREATE FUNCTION inventory_movement_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un mouvement de stock ne se modifie pas : il se corrige par un inverse.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER movement_frozen BEFORE UPDATE OR DELETE ON inventory_stockmovement
    FOR EACH ROW EXECUTE FUNCTION inventory_movement_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("inventory", "0001_stock")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

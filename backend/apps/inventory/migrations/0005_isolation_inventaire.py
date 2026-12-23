"""RLS et clés composées des inventaires ; un inventaire clos ne change plus."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["inventory_stockcount", "inventory_stockcountline", "inventory_pendingsettlement"]
KEYS = [
    ("inventory_stockcount", "establishment_id", "core_establishment"),
    ("inventory_stockcount", "warehouse_id", "inventory_warehouse"),
    ("inventory_stockcountline", "count_id", "inventory_stockcount"),
    ("inventory_stockcountline", "item_id", "inventory_stockitem"),
    ("inventory_pendingsettlement", "establishment_id", "core_establishment"),
]
FROZEN = """
CREATE FUNCTION inventory_count_frozen() RETURNS trigger AS $$
DECLARE state text;
BEGIN
    IF TG_TABLE_NAME = 'inventory_stockcount' THEN
        state := OLD.status;
    ELSIF TG_OP = 'INSERT' THEN
        SELECT status INTO state FROM inventory_stockcount WHERE id = NEW.count_id;
    ELSE
        SELECT status INTO state FROM inventory_stockcount WHERE id = OLD.count_id;
    END IF;
    IF state IN ('valide', 'annule') THEN
        RAISE EXCEPTION 'Un inventaire clos ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER count_frozen BEFORE UPDATE OR DELETE ON inventory_stockcount
    FOR EACH ROW EXECUTE FUNCTION inventory_count_frozen();
CREATE TRIGGER count_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON inventory_stockcountline
    FOR EACH ROW EXECUTE FUNCTION inventory_count_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("inventory", "0004_inventaire")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

"""Rejoue les mouvements déjà écrits pour y noter le coût moyen qui en résultait.

Même calcul que `movements._revalue`. Le gel des mouvements et le RLS ne sont levés que pour cela.
"""

from django.db import migrations

REPLAY = """
DO $$
DECLARE
    r record;
    item uuid;
    total numeric := 0;
    average numeric;
    after_it numeric;
BEGIN
    FOR r IN
        SELECT id, item_id, kind, quantity, unit_cost, reverses_id
        FROM inventory_stockmovement ORDER BY item_id, created_at, id
    LOOP
        IF item IS DISTINCT FROM r.item_id THEN
            item := r.item_id; total := 0; average := NULL;
        END IF;
        after_it := total + r.quantity;
        IF r.unit_cost IS NOT NULL
           AND (r.kind = 'entree' OR (r.reverses_id IS NOT NULL AND r.kind <> 'transfert')) THEN
            IF r.quantity > 0 AND (total <= 0 OR average IS NULL) THEN
                average := r.unit_cost;
            ELSIF after_it > 0 THEN
                average := (total * average + r.quantity * r.unit_cost) / after_it;
            END IF;
            average := round(greatest(average, 0), 6);
        END IF;
        total := after_it;
        UPDATE inventory_stockmovement SET average_cost = average WHERE id = r.id;
    END LOOP;
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("inventory", "0006_cout_moyen_du_mouvement")]

    operations = [
        migrations.RunSQL(
            [
                "ALTER TABLE inventory_stockmovement NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE inventory_stockmovement DISABLE TRIGGER movement_frozen",
                REPLAY,
                "SET CONSTRAINTS ALL IMMEDIATE",
                "ALTER TABLE inventory_stockmovement ENABLE TRIGGER movement_frozen",
                "ALTER TABLE inventory_stockmovement FORCE ROW LEVEL SECURITY",
            ]
        )
    ]

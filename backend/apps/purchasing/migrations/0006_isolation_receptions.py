"""RLS et clés composées des réceptions ; une réception validée ne change plus de contenu."""

from django.db import migrations

from apps.core.sql import composite, isolation

RECEIPT, LINE = "purchasing_purchasereceipt", "purchasing_purchasereceiptline"
TABLES = [RECEIPT, LINE]
KEYS = [
    (RECEIPT, "establishment_id", "core_establishment"),
    (RECEIPT, "order_id", "purchasing_purchaseorder"),
    (RECEIPT, "order_version_id", "purchasing_purchaseorderversion"),
    (RECEIPT, "photo_id", "core_storedfile"),
    (LINE, "receipt_id", RECEIPT),
    (LINE, "stock_item_id", "inventory_stockitem"),
    (LINE, "warehouse_id", "inventory_warehouse"),
    (LINE, "stock_movement_id", "inventory_stockmovement"),
]
# Seule une contrepassation touche une réception validée (7.6).
FROZEN = """
CREATE FUNCTION purchasing_receipt_frozen() RETURNS trigger AS $$
DECLARE
    moving text[] := ARRAY['status', 'reversed_at', 'reversed_by_id', 'reversal_reason',
        'version', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.status = 'en_controle' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE' OR OLD.status = 'contrepassee' OR NEW.status = 'en_controle'
        OR (to_jsonb(NEW) - moving) IS DISTINCT FROM (to_jsonb(OLD) - moving) THEN
        RAISE EXCEPTION 'Une réception validée ne se modifie pas : elle se contrepasse.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER receipt_frozen BEFORE UPDATE OR DELETE ON purchasing_purchasereceipt
    FOR EACH ROW EXECUTE FUNCTION purchasing_receipt_frozen();

CREATE FUNCTION purchasing_receipt_line_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM purchasing_purchasereceipt
            WHERE id = OLD.receipt_id AND status <> 'en_controle')
        OR TG_OP <> 'DELETE' AND EXISTS (SELECT 1 FROM purchasing_purchasereceipt
            WHERE id = NEW.receipt_id AND status <> 'en_controle') THEN
        RAISE EXCEPTION 'Une réception validée ne se modifie pas : elle se contrepasse.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER receipt_line_frozen BEFORE INSERT OR UPDATE OR DELETE
    ON purchasing_purchasereceiptline
    FOR EACH ROW EXECUTE FUNCTION purchasing_receipt_line_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0005_receptions")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

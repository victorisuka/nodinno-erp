"""RLS et clés composées des commandes ; une version soumise ne change plus de contenu."""

from django.db import migrations

from apps.core.sql import composite, isolation

VERSION, LINE = "purchasing_purchaseorderversion", "purchasing_purchaseorderline"
FEE, SENDING = "purchasing_purchaseorderfee", "purchasing_purchaseordersending"
ORDER, TAX = "purchasing_purchaseorder", "purchasing_purchasetax"
DEPARTMENT = "purchasing_department"
TABLES = [TAX, DEPARTMENT, ORDER, VERSION, LINE, FEE, SENDING]
KEYS = [
    (DEPARTMENT, "establishment_id", "core_establishment"),
    (ORDER, "establishment_id", "core_establishment"),
    (ORDER, "supplier_id", "purchasing_supplier"),
    (VERSION, "order_id", ORDER),
    (VERSION, "warehouse_id", "inventory_warehouse"),
    (VERSION, "payment_term_id", "purchasing_paymentterm"),
    (VERSION, "document_id", "core_storedfile"),
    (LINE, "version_id", VERSION),
    (LINE, "stock_item_id", "inventory_stockitem"),
    (LINE, "department_id", DEPARTMENT),
    (LINE, "tax_id", TAX),
    (FEE, "version_id", VERSION),
    (FEE, "tax_id", TAX),
    (SENDING, "order_version_id", VERSION),
]
# Seul un refus rouvre une version (15.2) : son contenu est alors celui qui avait été soumis.
FROZEN = """
CREATE FUNCTION purchasing_version_frozen() RETURNS trigger AS $$
DECLARE
    moving text[] := ARRAY['status', 'approved_at', 'document_id', 'updated_at',
        'updated_by_id'];
BEGIN
    IF OLD.status = 'brouillon' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Une version soumise ne se supprime pas.' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status = 'brouillon' AND OLD.status <> 'en_approbation' THEN
        RAISE EXCEPTION 'Une version close ne se rouvre pas.' USING ERRCODE = 'check_violation';
    END IF;
    IF (to_jsonb(NEW) - moving) IS DISTINCT FROM (to_jsonb(OLD) - moving)
        OR (OLD.document_id IS NOT NULL AND NEW.document_id IS DISTINCT FROM OLD.document_id)
        OR (OLD.approved_at IS NOT NULL AND NEW.approved_at IS DISTINCT FROM OLD.approved_at) THEN
        RAISE EXCEPTION 'Une version soumise ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER version_frozen BEFORE UPDATE OR DELETE ON purchasing_purchaseorderversion
    FOR EACH ROW EXECUTE FUNCTION purchasing_version_frozen();

CREATE FUNCTION purchasing_content_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM purchasing_purchaseorderversion
            WHERE id = OLD.version_id AND status <> 'brouillon')
        OR TG_OP <> 'DELETE' AND EXISTS (SELECT 1 FROM purchasing_purchaseorderversion
            WHERE id = NEW.version_id AND status <> 'brouillon') THEN
        RAISE EXCEPTION 'Une version soumise ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER line_frozen BEFORE INSERT OR UPDATE OR DELETE ON purchasing_purchaseorderline
    FOR EACH ROW EXECUTE FUNCTION purchasing_content_frozen();
CREATE TRIGGER fee_frozen BEFORE INSERT OR UPDATE OR DELETE ON purchasing_purchaseorderfee
    FOR EACH ROW EXECUTE FUNCTION purchasing_content_frozen();

CREATE FUNCTION purchasing_order_currency_frozen() RETURNS trigger AS $$
BEGIN
    IF NEW.currency <> OLD.currency AND EXISTS (SELECT 1 FROM purchasing_purchaseorderversion
            WHERE order_id = OLD.id AND status <> 'brouillon') THEN
        RAISE EXCEPTION 'La devise d''une commande soumise ne change pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER order_currency_frozen BEFORE UPDATE ON purchasing_purchaseorder
    FOR EACH ROW EXECUTE FUNCTION purchasing_order_currency_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0003_commandes")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

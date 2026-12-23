"""RLS et clés composées des retours et des avoirs ; validés, ils ne changent plus."""

from django.db import migrations

from apps.core.sql import composite, isolation

RETURN, LINE = "purchasing_purchasereturn", "purchasing_purchasereturnline"
CREDIT, NOTE = "purchasing_purchasereturncredit", "purchasing_purchasecreditnote"
INVOICE = "purchasing_purchaseinvoice"
TABLES = [RETURN, LINE, CREDIT, NOTE]
KEYS = [
    (RETURN, "establishment_id", "core_establishment"),
    (RETURN, "receipt_id", "purchasing_purchasereceipt"),
    (LINE, "purchase_return_id", RETURN),
    (LINE, "receipt_line_id", "purchasing_purchasereceiptline"),
    (LINE, "warehouse_id", "inventory_warehouse"),
    (LINE, "stock_movement_id", "inventory_stockmovement"),
    (CREDIT, "return_line_id", LINE),
    (CREDIT, "invoice_line_id", "purchasing_purchaseinvoiceline"),
    (NOTE, "establishment_id", "core_establishment"),
    (NOTE, "supplier_id", "purchasing_supplier"),
    (NOTE, "invoice_id", INVOICE),
    (NOTE, "purchase_return_id", RETURN),
    (NOTE, "file_id", "core_storedfile"),
]
# Seule une contrepassation touche un retour validé (RG-RET-05). Un avoir contrôlé est définitif
# (RG-RET-06) ; son fournisseur suit la fusion de deux fiches.
FROZEN = """
CREATE FUNCTION purchasing_return_frozen() RETURNS trigger AS $$
DECLARE
    moving text[] := ARRAY['status', 'reversed_at', 'reversed_by_id', 'reversal_reason',
        'version', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.status = 'brouillon' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE' OR OLD.status = 'contrepasse' OR NEW.status = 'brouillon'
        OR (to_jsonb(NEW) - moving) IS DISTINCT FROM (to_jsonb(OLD) - moving) THEN
        RAISE EXCEPTION 'Un retour validé ne se modifie pas : il se contrepasse.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER return_frozen BEFORE UPDATE OR DELETE ON purchasing_purchasereturn
    FOR EACH ROW EXECUTE FUNCTION purchasing_return_frozen();

CREATE FUNCTION purchasing_return_line_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM purchasing_purchasereturn
            WHERE id = OLD.purchase_return_id AND status <> 'brouillon')
        OR TG_OP <> 'DELETE' AND EXISTS (SELECT 1 FROM purchasing_purchasereturn
            WHERE id = NEW.purchase_return_id AND status <> 'brouillon') THEN
        RAISE EXCEPTION 'Un retour validé ne se modifie pas : il se contrepasse.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER return_line_frozen BEFORE INSERT OR UPDATE OR DELETE
    ON purchasing_purchasereturnline
    FOR EACH ROW EXECUTE FUNCTION purchasing_return_line_frozen();

CREATE FUNCTION purchasing_return_credit_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'La part facturée d''un retour ne se modifie pas.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER return_credit_frozen BEFORE UPDATE OR DELETE ON purchasing_purchasereturncredit
    FOR EACH ROW EXECUTE FUNCTION purchasing_return_credit_frozen();

CREATE FUNCTION purchasing_credit_note_frozen() RETURNS trigger AS $$
DECLARE
    moving text[] := ARRAY['supplier_id', 'version', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.status = 'saisi' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE'
        OR (to_jsonb(NEW) - moving) IS DISTINCT FROM (to_jsonb(OLD) - moving) THEN
        RAISE EXCEPTION 'Un avoir contrôlé est définitif.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER credit_note_frozen BEFORE UPDATE OR DELETE ON purchasing_purchasecreditnote
    FOR EACH ROW EXECUTE FUNCTION purchasing_credit_note_frozen();
"""
# Le montant réglé s'écrit avec le règlement ; les factures déjà réglées le reçoivent d'abord.
PAID = """
CREATE OR REPLACE FUNCTION purchasing_invoice_frozen() RETURNS trigger AS $$
DECLARE
    moving text[] := ARRAY['status', 'paid_on', 'paid_amount', 'payment_method',
        'payment_reference', 'paid_by_id', 'supplier_id', 'version', 'updated_at',
        'updated_by_id'];
BEGIN
    IF OLD.status IN ('saisie', 'en_ecart') THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE' OR (to_jsonb(NEW) - moving) IS DISTINCT FROM (to_jsonb(OLD) - moving)
        OR (OLD.status = 'rejetee') <> (NEW.status = 'rejetee')
        OR NEW.status IN ('saisie', 'en_ecart') THEN
        RAISE EXCEPTION 'Une facture contrôlée ne se modifie pas : un avoir la corrige.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
ALTER TABLE purchasing_purchaseinvoice NO FORCE ROW LEVEL SECURITY;
UPDATE purchasing_purchaseinvoice SET paid_amount = total - disputed WHERE status = 'payee';
ALTER TABLE purchasing_purchaseinvoice FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0013_retours_avoirs")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
        migrations.RunSQL(PAID),
    ]

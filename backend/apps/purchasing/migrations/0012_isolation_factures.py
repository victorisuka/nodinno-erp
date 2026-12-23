"""RLS et clés composées des factures fournisseurs ; une facture bonne à payer ne change plus."""

from django.db import migrations

from apps.core.sql import composite, isolation

INVOICE, LINE = "purchasing_purchaseinvoice", "purchasing_purchaseinvoiceline"
TABLES = [INVOICE, LINE]
KEYS = [
    (INVOICE, "establishment_id", "core_establishment"),
    (INVOICE, "supplier_id", "purchasing_supplier"),
    (INVOICE, "file_id", "core_storedfile"),
    (LINE, "invoice_id", INVOICE),
    (LINE, "order_id", "purchasing_purchaseorder"),
    (LINE, "tax_id", "purchasing_purchasetax"),
]
# Bonne à payer : seul son règlement s'écrit encore (RG-FFO-04). Rejetée : plus rien.
# Le fournisseur suit la fusion de deux fiches.
FROZEN = """
CREATE FUNCTION purchasing_invoice_frozen() RETURNS trigger AS $$
DECLARE
    moving text[] := ARRAY['status', 'paid_on', 'payment_method', 'payment_reference',
        'paid_by_id', 'supplier_id', 'version', 'updated_at', 'updated_by_id'];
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
CREATE TRIGGER invoice_frozen BEFORE UPDATE OR DELETE ON purchasing_purchaseinvoice
    FOR EACH ROW EXECUTE FUNCTION purchasing_invoice_frozen();

CREATE FUNCTION purchasing_invoice_line_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM purchasing_purchaseinvoice
            WHERE id = OLD.invoice_id AND status NOT IN ('saisie', 'en_ecart'))
        OR TG_OP <> 'DELETE' AND EXISTS (SELECT 1 FROM purchasing_purchaseinvoice
            WHERE id = NEW.invoice_id AND status NOT IN ('saisie', 'en_ecart')) THEN
        RAISE EXCEPTION 'Une facture contrôlée ne se modifie pas : un avoir la corrige.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER invoice_line_frozen BEFORE INSERT OR UPDATE OR DELETE
    ON purchasing_purchaseinvoiceline
    FOR EACH ROW EXECUTE FUNCTION purchasing_invoice_line_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0011_factures")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

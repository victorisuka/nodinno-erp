"""Les points consommés par une facture émise sont figés avec elle (CRM, 8.4)."""

from django.db import migrations

RULE = """
CREATE FUNCTION socle_invoice_loyalty_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status <> 'brouillon' AND (NEW.loyalty_ref, NEW.loyalty_points)
        IS DISTINCT FROM (OLD.loyalty_ref, OLD.loyalty_points)
    THEN
        RAISE EXCEPTION 'FACTURE_IMMUABLE : une pièce émise ne change plus'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER invoice_loyalty_frozen BEFORE UPDATE ON socle_invoice
    FOR EACH ROW EXECUTE FUNCTION socle_invoice_loyalty_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0029_remise_fidelite")]

    operations = [migrations.RunSQL(RULE)]

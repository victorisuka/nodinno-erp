"""RLS des additions ; une part réglée est figée, une ligne ne se facture qu'une fois (V-L4)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["pos_bill", "pos_billline", "pos_billrefund", "pos_billsending"]
KEYS = [
    ("pos_bill", "establishment_id", "core_establishment"),
    ("pos_bill", "order_id", "pos_order"),
    ("pos_bill", "invoice_id", "socle_invoice"),
    ("pos_bill", "customer_id", "socle_customer"),
    ("pos_bill", "session_id", "socle_cashsession"),
    ("pos_billline", "bill_id", "pos_bill"),
    ("pos_billline", "line_id", "pos_orderline"),
    ("pos_billrefund", "bill_id", "pos_bill"),
    ("pos_billrefund", "credit_note_id", "socle_invoice"),
    ("pos_billsending", "bill_id", "pos_bill"),
    ("pos_billsending", "invoice_id", "socle_invoice"),
]
# Restent libres sur une part réglée : la facture refaite au nom du client, et l'impression.
FROZEN = """
CREATE FUNCTION pos_bill_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status = 'annulee'
        OR (OLD.status = 'reglee' AND
            to_jsonb(NEW) - '{invoice_id,customer_id,ticket_printed_at,updated_at}'::text[]
            IS DISTINCT FROM
            to_jsonb(OLD) - '{invoice_id,customer_id,ticket_printed_at,updated_at}'::text[])
        OR (NEW.order_id, NEW.part, NEW.total_ht, NEW.total, NEW.currency)
            IS DISTINCT FROM (OLD.order_id, OLD.part, OLD.total_ht, OLD.total, OLD.currency)
    THEN
        RAISE EXCEPTION 'Une addition réglée ou annulée ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER bill_frozen BEFORE UPDATE OR DELETE ON pos_bill
    FOR EACH ROW EXECUTE FUNCTION pos_bill_frozen();

CREATE FUNCTION pos_bill_line_guard() RETURNS trigger AS $$
DECLARE
    billed numeric;
    sold numeric;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Une ligne d''addition ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT quantity - cancelled_quantity INTO sold FROM pos_orderline WHERE id = NEW.line_id;
    SELECT coalesce(sum(l.quantity), 0) INTO billed
        FROM pos_billline l JOIN pos_bill b ON b.id = l.bill_id
        WHERE l.line_id = NEW.line_id AND b.status <> 'annulee';
    IF billed + NEW.quantity > sold THEN
        RAISE EXCEPTION 'Une ligne ne se facture qu''une fois.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER bill_line_guard BEFORE INSERT OR UPDATE OR DELETE ON pos_billline
    FOR EACH ROW EXECUTE FUNCTION pos_bill_line_guard();

CREATE FUNCTION pos_bill_refund_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un remboursement ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER bill_refund_frozen BEFORE UPDATE OR DELETE ON pos_billrefund
    FOR EACH ROW EXECUTE FUNCTION pos_bill_refund_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pos", "0007_additions")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

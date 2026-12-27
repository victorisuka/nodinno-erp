"""Linge des clients : RLS, clés composées ; un ticket confirmé garde ses articles et ses prix."""

from django.db import migrations

from apps.core.sql import composite, isolation

ARTICLE, PRICE = "laundry_article", "laundry_price"
TICKET, LINE = "laundry_ticket", "laundry_ticketline"
PHOTO, CLAIM = "laundry_ticketphoto", "laundry_claim"
PLACE, INVOICE = "core_establishment", "socle_invoice"
KEYS = [
    (ARTICLE, "establishment_id", PLACE),
    (PRICE, "article_id", ARTICLE),
    (TICKET, "establishment_id", PLACE),
    (TICKET, "customer_id", "socle_customer"),
    (TICKET, "invoice_id", INVOICE),
    (LINE, "ticket_id", TICKET),
    (LINE, "article_id", ARTICLE),
    (PHOTO, "ticket_id", TICKET),
    (PHOTO, "file_id", "core_storedfile"),
    (CLAIM, "ticket_id", TICKET),
    (CLAIM, "line_id", LINE),
    (CLAIM, "credit_note_id", INVOICE),
]
FROZEN = """
-- Un ticket remis, annulé ou non réclamé ne change plus ; sa facture ne se remplace jamais.
CREATE FUNCTION laundry_ticket_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status IN ('remis', 'annule', 'non_reclame')
        OR (OLD.invoice_id IS NOT NULL AND NEW.invoice_id IS DISTINCT FROM OLD.invoice_id)
        OR (OLD.settlement <> '' AND NEW.settlement <> OLD.settlement)
    THEN
        RAISE EXCEPTION 'Ce ticket de blanchisserie ne se modifie plus.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER ticket_frozen BEFORE UPDATE OR DELETE ON laundry_ticket
    FOR EACH ROW EXECUTE FUNCTION laundry_ticket_frozen();

-- Après la confirmation, une ligne se retire et une autre la remplace (RG-BLA-01).
CREATE FUNCTION laundry_ticketline_frozen() RETURNS trigger AS $$
DECLARE
    kept text[] := ARRAY['withdrawn', 'updated_at', 'updated_by_id'];
    found_status text;
BEGIN
    SELECT status INTO found_status FROM laundry_ticket WHERE id = OLD.ticket_id;
    IF found_status <> 'depose' AND (TG_OP = 'DELETE' OR OLD.withdrawn
        OR to_jsonb(NEW) - kept <> to_jsonb(OLD) - kept)
    THEN
        RAISE EXCEPTION 'Un article d''un ticket confirmé ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER ticketline_frozen BEFORE UPDATE OR DELETE ON laundry_ticketline
    FOR EACH ROW EXECUTE FUNCTION laundry_ticketline_frozen();

-- Une réclamation décidée est définitive.
CREATE FUNCTION laundry_claim_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.outcome <> '' THEN
        RAISE EXCEPTION 'Une réclamation décidée ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER claim_frozen BEFORE UPDATE OR DELETE ON laundry_claim
    FOR EACH ROW EXECUTE FUNCTION laundry_claim_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("laundry", "0005_linge_des_clients")]

    operations = [
        *(migrations.RunSQL(isolation(t)) for t in (ARTICLE, PRICE, TICKET, LINE, PHOTO, CLAIM)),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]

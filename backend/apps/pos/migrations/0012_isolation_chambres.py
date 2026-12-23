"""RLS de la chambre du client ; une imputation ne change que pour être annulée (V-L6)."""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("pos_roomcharge", "bill_id", "pos_bill"),
    ("pos_roomcharge", "hotel_id", "core_establishment"),
    ("pos_roomcharge", "reversal_session_id", "socle_cashsession"),
    ("pos_inclusion", "line_id", "pos_orderline"),
    ("pos_inclusion", "hotel_id", "core_establishment"),
    ("pos_inclusion", "session_id", "socle_cashsession"),
]
# Une part réglée ne bouge que pour perdre son imputation sur chambre ; ensuite, plus jamais.
# Une ligne ne se facture qu'une fois : ni ce qui est réglé, ni ce qu'un séjour comprend.
GUARDS = """
CREATE OR REPLACE FUNCTION pos_bill_frozen() RETURNS trigger AS $$
DECLARE
    free text[] := '{invoice_id,customer_id,ticket_printed_at,updated_at}';
BEGIN
    IF OLD.status = 'reglee' AND OLD.charged_to_room THEN
        free := '{ticket_printed_at,updated_at}';
        IF TG_OP = 'UPDATE' AND NEW.status = 'imputation_annulee' THEN
            free := '{status,updated_at}';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' OR OLD.status IN ('annulee', 'imputation_annulee')
        OR (OLD.status = 'reglee' AND to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free)
        OR (NEW.order_id, NEW.part, NEW.total_ht, NEW.total, NEW.currency)
            IS DISTINCT FROM (OLD.order_id, OLD.part, OLD.total_ht, OLD.total, OLD.currency)
    THEN
        RAISE EXCEPTION 'Une addition réglée ou annulée ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION pos_bill_line_guard() RETURNS trigger AS $$
DECLARE
    billed numeric;
    included numeric;
    sold numeric;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Une ligne d''addition ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT quantity - cancelled_quantity INTO sold FROM pos_orderline WHERE id = NEW.line_id;
    SELECT coalesce(sum(l.quantity), 0) INTO billed
        FROM pos_billline l JOIN pos_bill b ON b.id = l.bill_id
        WHERE l.line_id = NEW.line_id AND b.status NOT IN ('annulee', 'imputation_annulee');
    SELECT coalesce(sum(quantity), 0) INTO included
        FROM pos_inclusion WHERE line_id = NEW.line_id AND withdrawn_at IS NULL;
    IF billed + included + NEW.quantity > sold THEN
        RAISE EXCEPTION 'Une ligne ne se facture qu''une fois.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION pos_inclusion_guard() RETURNS trigger AS $$
DECLARE
    settled numeric;
    included numeric;
    sold numeric;
    free text[] := '{withdrawn_at,withdrawn_by_id,updated_at,updated_by_id}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT quantity - cancelled_quantity INTO sold FROM pos_orderline WHERE id = NEW.line_id;
        SELECT coalesce(sum(l.quantity), 0) INTO settled
            FROM pos_billline l JOIN pos_bill b ON b.id = l.bill_id
            WHERE l.line_id = NEW.line_id AND b.status = 'reglee';
        SELECT coalesce(sum(quantity), 0) INTO included
            FROM pos_inclusion WHERE line_id = NEW.line_id AND withdrawn_at IS NULL;
        IF settled + included + NEW.quantity > sold THEN
            RAISE EXCEPTION 'Une ligne réglée n''est pas comprise dans un séjour.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' OR OLD.withdrawn_at IS NOT NULL
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free
    THEN
        RAISE EXCEPTION 'Un repas compris ne se modifie pas : il se retire.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER inclusion_guard BEFORE INSERT OR UPDATE OR DELETE ON pos_inclusion
    FOR EACH ROW EXECUTE FUNCTION pos_inclusion_guard();

CREATE FUNCTION pos_room_charge_frozen() RETURNS trigger AS $$
DECLARE
    free text[] := '{reversed_at,reversed_by_id,reversal_reason,reversal_date,'
        'reversal_session_id,updated_at,updated_by_id}';
BEGIN
    IF TG_OP = 'DELETE' OR OLD.reversed_at IS NOT NULL
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free
    THEN
        RAISE EXCEPTION 'Une imputation sur chambre ne se modifie pas : elle s''annule.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER room_charge_frozen BEFORE UPDATE OR DELETE ON pos_roomcharge
    FOR EACH ROW EXECUTE FUNCTION pos_room_charge_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pos", "0011_chambres")]

    operations = [
        migrations.RunSQL(isolation("pos_roomcharge") + isolation("pos_inclusion")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(GUARDS),
    ]

"""RLS des envois, annulations et codes PIN ; une ligne envoyée est figée (lot V-L3)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["pos_pin", "pos_pinattempt", "pos_preparationticket", "pos_cancellation"]
KEYS = [
    ("pos_pin", "membership_id", "core_membership"),
    ("pos_pinattempt", "pin_id", "pos_pin"),
    ("pos_pinattempt", "terminal_id", "pos_terminal"),
    ("pos_terminal", "server_pin_id", "pos_pin"),
    ("pos_preparationticket", "establishment_id", "core_establishment"),
    ("pos_preparationticket", "order_id", "pos_order"),
    ("pos_preparationticket", "station_id", "pos_station"),
    ("pos_orderline", "ticket_id", "pos_preparationticket"),
    ("pos_cancellation", "line_id", "pos_orderline"),
]
# `order_id` reste modifiable : le transfert de lignes (V-L7) garde leur contenu.
FROZEN = """
CREATE FUNCTION pos_line_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'saisie' THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP = 'DELETE' OR NEW.status = 'saisie'
        OR NEW.cancelled_quantity < OLD.cancelled_quantity
        OR (NEW.item_id, NEW.name, NEW.short_name, NEW.unit_price, NEW.sales_family, NEW.taxes,
            NEW.quantity, NEW.guest, NEW.course, NEW.note, NEW.allergy, NEW.ticket_id,
            NEW.sent_at, NEW.created_by_id)
        IS DISTINCT FROM
           (OLD.item_id, OLD.name, OLD.short_name, OLD.unit_price, OLD.sales_family, OLD.taxes,
            OLD.quantity, OLD.guest, OLD.course, OLD.note, OLD.allergy, OLD.ticket_id,
            OLD.sent_at, OLD.created_by_id)
    THEN
        RAISE EXCEPTION 'Une ligne envoyée est figée : annulez-la et ajoutez-en une autre.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER line_frozen BEFORE UPDATE OR DELETE ON pos_orderline
    FOR EACH ROW EXECUTE FUNCTION pos_line_frozen();

CREATE FUNCTION pos_line_option_frozen() RETURNS trigger AS $$
DECLARE
    changed uuid := CASE WHEN TG_OP = 'DELETE' THEN OLD.line_id ELSE NEW.line_id END;
BEGIN
    IF EXISTS (SELECT 1 FROM pos_orderline WHERE id = changed AND status <> 'saisie')
        OR (TG_OP = 'UPDATE' AND NEW.line_id <> OLD.line_id)
    THEN
        RAISE EXCEPTION 'Les choix d''une ligne envoyée sont figés.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER line_option_frozen BEFORE INSERT OR UPDATE OR DELETE ON pos_orderlineoption
    FOR EACH ROW EXECUTE FUNCTION pos_line_option_frozen();

CREATE FUNCTION pos_cancellation_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.seen_at IS NOT NULL
        OR (to_jsonb(NEW) - 'seen_at') IS DISTINCT FROM (to_jsonb(OLD) - 'seen_at')
    THEN
        RAISE EXCEPTION 'Une annulation ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER cancellation_frozen BEFORE UPDATE OR DELETE ON pos_cancellation
    FOR EACH ROW EXECUTE FUNCTION pos_cancellation_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pos", "0005_preparation_pin")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

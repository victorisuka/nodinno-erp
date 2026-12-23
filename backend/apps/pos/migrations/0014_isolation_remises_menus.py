"""RLS des menus, prix, remises et offerts ; une ligne ne change de commande qu'entière (V-L7)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "pos_pricerule",
    "pos_menustep",
    "pos_menustepitem",
    "pos_ordermenu",
    "pos_linediscount",
]
KEYS = [
    ("pos_pricerule", "item_id", "pos_menuitem"),
    ("pos_pricerule", "outlet_id", "pos_outlet"),
    ("pos_menustep", "menu_id", "pos_menuitem"),
    ("pos_menustepitem", "step_id", "pos_menustep"),
    ("pos_menustepitem", "item_id", "pos_menuitem"),
    ("pos_ordermenu", "order_id", "pos_order"),
    ("pos_ordermenu", "item_id", "pos_menuitem"),
    ("pos_orderline", "menu_id", "pos_ordermenu"),
    ("pos_linediscount", "line_id", "pos_orderline"),
    ("pos_linediscount", "session_id", "socle_cashsession"),
    ("pos_order", "merged_into_id", "pos_order"),
]
GUARDS = """
-- Envoi et convive ne changent qu'avec la commande : leurs numéros sont propres à chacune.
CREATE OR REPLACE FUNCTION pos_line_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'saisie' THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP = 'DELETE' OR NEW.status = 'saisie'
        OR NEW.cancelled_quantity < OLD.cancelled_quantity
        OR (NEW.item_id, NEW.name, NEW.short_name, NEW.unit_price, NEW.sales_family, NEW.taxes,
            NEW.quantity, NEW.course, NEW.note, NEW.allergy, NEW.menu_id, NEW.sent_at,
            NEW.created_by_id)
        IS DISTINCT FROM
           (OLD.item_id, OLD.name, OLD.short_name, OLD.unit_price, OLD.sales_family, OLD.taxes,
            OLD.quantity, OLD.course, OLD.note, OLD.allergy, OLD.menu_id, OLD.sent_at,
            OLD.created_by_id)
        OR (NEW.order_id = OLD.order_id
            AND (NEW.ticket_id, NEW.guest) IS DISTINCT FROM (OLD.ticket_id, OLD.guest))
    THEN
        RAISE EXCEPTION 'Une ligne envoyée est figée : annulez-la et ajoutez-en une autre.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Unités qui ne se paient pas : comprises dans un séjour, ou offertes.
CREATE FUNCTION pos_free_units(wanted uuid) RETURNS numeric AS $$
    SELECT coalesce((SELECT sum(quantity) FROM pos_inclusion
                     WHERE line_id = wanted AND withdrawn_at IS NULL), 0)
         + coalesce((SELECT sum(quantity) FROM pos_linediscount
                     WHERE line_id = wanted AND withdrawn_at IS NULL AND kind = 'offert'), 0);
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION pos_bill_line_guard() RETURNS trigger AS $$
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
        WHERE l.line_id = NEW.line_id AND b.status NOT IN ('annulee', 'imputation_annulee');
    IF billed + pos_free_units(NEW.line_id) + NEW.quantity > sold THEN
        RAISE EXCEPTION 'Une ligne ne se facture qu''une fois.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION pos_free_units_fit(wanted uuid, added numeric) RETURNS boolean AS $$
    SELECT pos_free_units(wanted) + added + coalesce((
            SELECT sum(l.quantity) FROM pos_billline l JOIN pos_bill b ON b.id = l.bill_id
            WHERE l.line_id = wanted AND b.status = 'reglee'), 0)
        <= (SELECT quantity - cancelled_quantity FROM pos_orderline WHERE id = wanted);
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION pos_inclusion_guard() RETURNS trigger AS $$
DECLARE
    free text[] := '{withdrawn_at,withdrawn_by_id,updated_at,updated_by_id}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT pos_free_units_fit(NEW.line_id, NEW.quantity) THEN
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

CREATE FUNCTION pos_line_discount_guard() RETURNS trigger AS $$
DECLARE
    free text[] := '{withdrawn_at,withdrawn_by_id,updated_at,updated_by_id}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.kind = 'offert' AND NOT pos_free_units_fit(NEW.line_id, NEW.quantity) THEN
            RAISE EXCEPTION 'Une ligne réglée ne s''offre plus.' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' OR OLD.withdrawn_at IS NOT NULL
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free
    THEN
        RAISE EXCEPTION 'Une remise ne se modifie pas : elle se retire.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER line_discount_guard BEFORE INSERT OR UPDATE OR DELETE ON pos_linediscount
    FOR EACH ROW EXECUTE FUNCTION pos_line_discount_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("pos", "0013_remises_menus")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(GUARDS),
    ]

"""RLS des additions portées au compte d'un événement ; elles ne changent que pour s'annuler."""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("pos_eventcharge", "bill_id", "pos_bill"),
    ("pos_eventcharge", "reversal_session_id", "socle_cashsession"),
]
GUARDS = """
-- Une part réglée ne bouge que pour perdre son imputation, sur chambre ou sur un événement.
CREATE OR REPLACE FUNCTION pos_bill_frozen() RETURNS trigger AS $$
DECLARE
    free text[] := '{invoice_id,customer_id,ticket_printed_at,updated_at}';
BEGIN
    IF OLD.status = 'reglee' AND (OLD.charged_to_room OR OLD.charged_to_event) THEN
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

CREATE FUNCTION pos_event_charge_frozen() RETURNS trigger AS $$
DECLARE
    free text[] := '{reversed_at,reversed_by_id,reversal_reason,reversal_date,'
        'reversal_session_id,updated_at,updated_by_id}';
BEGIN
    IF TG_OP = 'DELETE' OR OLD.reversed_at IS NOT NULL
        OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free
    THEN
        RAISE EXCEPTION 'Une imputation sur un événement ne se modifie pas : elle s''annule.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER event_charge_frozen BEFORE UPDATE OR DELETE ON pos_eventcharge
    FOR EACH ROW EXECUTE FUNCTION pos_event_charge_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pos", "0021_compte_evenement")]

    operations = [
        migrations.RunSQL(isolation("pos_eventcharge")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(GUARDS),
    ]

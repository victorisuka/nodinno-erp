"""Consommations au point de vente : RLS, clés composées, additions figées."""

from django.db import migrations

from apps.core.sql import composite, isolation

PLAN, ITEM, CHARGE = "events_tabplan", "events_tabitem", "events_tabcharge"
KEYS = [
    (PLAN, "booking_id", "events_booking"),
    (ITEM, "plan_id", PLAN),
    (CHARGE, "booking_id", "events_booking"),
]
# Le nom de l'organisateur s'efface à l'anonymisation ; le reste ne change plus.
FROZEN = """
CREATE FUNCTION events_tab_charge_frozen() RETURNS trigger AS $$
DECLARE
    free text[] := '{agreed_name,updated_at,updated_by_id}';
BEGIN
    IF OLD.cancelled_at IS NULL THEN
        free := free || '{cancelled_at,cancelled_by_id,cancel_reason}'::text[];
    END IF;
    IF TG_OP = 'DELETE' OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free THEN
        RAISE EXCEPTION 'Une addition rattachée ne se modifie pas : elle s''annule.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER tab_charge_frozen BEFORE UPDATE OR DELETE ON events_tabcharge
    FOR EACH ROW EXECUTE FUNCTION events_tab_charge_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("events", "0011_consommations")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in (PLAN, ITEM, CHARGE)),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]

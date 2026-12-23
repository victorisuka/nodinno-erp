"""RLS et clés composées du mode hors ligne ; ce qu'un terminal a envoyé ne se réécrit pas (V-L9)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["pos_terminalpresence", "pos_syncoperation"]
KEYS = [
    ("pos_terminalpresence", "terminal_id", "pos_terminal"),
    ("pos_syncoperation", "establishment_id", "core_establishment"),
    ("pos_syncoperation", "terminal_id", "pos_terminal"),
    ("pos_syncoperation", "order_id", "pos_order"),
    ("pos_syncoperation", "bill_id", "pos_bill"),
    ("pos_syncoperation", "session_id", "socle_cashsession"),
]
FROZEN = """
CREATE FUNCTION pos_sync_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status = 'ecartee'
        OR (OLD.status = 'appliquee' AND NEW.status <> 'appliquee')
        OR (NEW.terminal_id, NEW.operation_id, NEW.kind, NEW.payload, NEW.author_id,
            NEW.entered_at, NEW.received_at, NEW.order_ref)
            IS DISTINCT FROM (OLD.terminal_id, OLD.operation_id, OLD.kind, OLD.payload,
            OLD.author_id, OLD.entered_at, OLD.received_at, OLD.order_ref)
    THEN
        RAISE EXCEPTION 'Une opération reçue d''un terminal ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER sync_frozen BEFORE UPDATE OR DELETE ON pos_syncoperation
    FOR EACH ROW EXECUTE FUNCTION pos_sync_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pos", "0017_hors_ligne")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

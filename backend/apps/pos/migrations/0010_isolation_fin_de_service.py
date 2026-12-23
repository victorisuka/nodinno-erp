"""RLS et clés de la fin de service ; un rapport de caisse validée ne change plus (V-L5)."""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("pos_cancellation", "session_id", "socle_cashsession"),
    ("pos_billrefund", "session_id", "socle_cashsession"),
    ("pos_sessionreport", "session_id", "socle_cashsession"),
]
FROZEN = """
CREATE FUNCTION pos_session_report_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Le rapport d''une caisse validée ne se modifie pas.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER session_report_frozen BEFORE UPDATE OR DELETE ON pos_sessionreport
    FOR EACH ROW EXECUTE FUNCTION pos_session_report_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pos", "0009_fin_de_service")]

    operations = [
        migrations.RunSQL(isolation("pos_sessionreport")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

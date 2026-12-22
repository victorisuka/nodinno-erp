"""RLS des clôtures ; une journée clôturée ne se modifie ni ne se supprime (RG-CLO-04)."""

from django.db import migrations

from apps.core.sql import composite, isolation

FROZEN = """
CREATE FUNCTION pms_closure_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Une journée clôturée ne se rouvre pas : corrigez sur la journée en cours.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER closure_frozen BEFORE UPDATE OR DELETE ON pms_closure
    FOR EACH ROW EXECUTE FUNCTION pms_closure_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0013_cloture")]

    operations = [
        migrations.RunSQL(
            isolation("pms_closure")
            + composite("pms_closure", "establishment_id", "core_establishment")
        ),
        migrations.RunSQL(FROZEN),
    ]

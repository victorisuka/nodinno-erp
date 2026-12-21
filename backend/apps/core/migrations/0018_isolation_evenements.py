"""RLS des événements métier ; un événement publié ne se modifie ni ne se supprime."""

from django.db import migrations

from apps.core.sql import composite, isolation

IMMUTABLE = """
CREATE FUNCTION core_domain_event_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'EVENEMENT_IMMUABLE : un événement publié ne change plus'
        USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER domain_event_immutable BEFORE UPDATE OR DELETE ON core_domainevent
    FOR EACH ROW EXECUTE FUNCTION core_domain_event_immutable();
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0017_evenements_metier")]

    operations = [
        migrations.RunSQL(isolation("core_domainevent") + isolation("core_eventdelivery")),
        migrations.RunSQL(composite("core_eventdelivery", "event_id", "core_domainevent")),
        migrations.RunSQL(IMMUTABLE),
    ]

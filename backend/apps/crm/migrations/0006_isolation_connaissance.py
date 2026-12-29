"""Préférences, remarques et demandes du client : RLS, clés composées et remarque figée."""

from django.db import migrations

from apps.core.sql import composite, isolation

HOUSE, CUSTOMER = "core_establishment", "socle_customer"
TYPE, PREFERENCE, NOTE, REQUEST = TABLES = [
    f"crm_{name}"
    for name in ("preferencetype", "customerpreference", "customernote", "datarequest")
]
KEYS = [
    (PREFERENCE, "customer_id", CUSTOMER),
    (PREFERENCE, "establishment_id", HOUSE),
    (NOTE, "customer_id", CUSTOMER),
    (NOTE, "establishment_id", HOUSE),
    (NOTE, "replaces_id", NOTE),
    (REQUEST, "customer_id", CUSTOMER),
    (REQUEST, "establishment_id", HOUSE),
]
FROZEN = """
-- RG-PRE-03 : après 24 heures, une remarque se remplace. Masquée, elle ne se démasque pas.
CREATE FUNCTION crm_note_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.hidden_at IS NOT NULL
        AND (NEW.hidden_at, NEW.hidden_by_id, NEW.hidden_reason, NEW.body)
        IS DISTINCT FROM (OLD.hidden_at, OLD.hidden_by_id, OLD.hidden_reason, OLD.body)
        OR (NEW.establishment_id, NEW.author_id, NEW.created_at)
        IS DISTINCT FROM (OLD.establishment_id, OLD.author_id, OLD.created_at)
        OR OLD.created_at < now() - interval '24 hours'
        AND (NEW.body, NEW.visibility) IS DISTINCT FROM (OLD.body, OLD.visibility)
    THEN
        RAISE EXCEPTION 'Une remarque ne se modifie plus.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER note_frozen BEFORE UPDATE ON crm_customernote
    FOR EACH ROW EXECUTE FUNCTION crm_note_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("crm", "0005_connaissance")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]

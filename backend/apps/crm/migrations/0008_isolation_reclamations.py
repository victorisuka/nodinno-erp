"""Réclamations : RLS, clés composées, journal immuable et parole du client gardée telle quelle."""

from django.db import migrations

from apps.core.sql import composite, isolation

COMPLAINT, STEP, GESTURE, PHOTO = TABLES = [
    f"crm_{name}" for name in ("complaint", "complaintstep", "complaintgesture", "complaintphoto")
]
KEYS = [
    (COMPLAINT, "establishment_id", "core_establishment"),
    (COMPLAINT, "customer_id", "socle_customer"),
    (STEP, "complaint_id", COMPLAINT),
    (GESTURE, "complaint_id", COMPLAINT),
    (PHOTO, "complaint_id", COMPLAINT),
    (PHOTO, "file_id", "core_storedfile"),
]
FROZEN = """
-- Le journal ne se réécrit pas ; une anonymisation efface son texte, rien d'autre.
CREATE FUNCTION crm_complaintstep_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR (NEW.body <> '' AND NEW.body <> OLD.body)
        OR (NEW.complaint_id, NEW.kind, NEW.detail, NEW.author_id, NEW.created_at)
        IS DISTINCT FROM (OLD.complaint_id, OLD.kind, OLD.detail, OLD.author_id, OLD.created_at)
    THEN
        RAISE EXCEPTION 'Le journal d''une réclamation ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER step_frozen BEFORE UPDATE OR DELETE ON crm_complaintstep
    FOR EACH ROW EXECUTE FUNCTION crm_complaintstep_frozen();

CREATE FUNCTION crm_complaint_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR (NEW.description <> '' AND NEW.description <> OLD.description)
        OR (NEW.number, NEW.establishment_id, NEW.opened_by_id, NEW.created_at)
        IS DISTINCT FROM (OLD.number, OLD.establishment_id, OLD.opened_by_id, OLD.created_at)
    THEN
        RAISE EXCEPTION 'Une réclamation garde son numéro et la parole du client.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER complaint_frozen BEFORE UPDATE OR DELETE ON crm_complaint
    FOR EACH ROW EXECUTE FUNCTION crm_complaint_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("crm", "0007_reclamations")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]

"""Lots de lavage : RLS, clés composées ; ce qui est parti, puis ce qui est clos, ne change plus."""

from django.db import migrations

from apps.core.sql import composite, isolation

BATCH, LINE = "laundry_batch", "laundry_batchline"
KEYS = [
    (BATCH, "establishment_id", "core_establishment"),
    (BATCH, "from_place_id", "laundry_place"),
    (BATCH, "to_place_id", "laundry_place"),
    (LINE, "batch_id", BATCH),
    (LINE, "linen_type_id", "laundry_linentype"),
    ("laundry_discard", "batch_line_id", LINE),
]
FROZEN = """
-- Un lot clos ne reçoit plus que la facture de son prestataire.
CREATE FUNCTION laundry_batch_frozen() RETURNS trigger AS $$
DECLARE
    billed text[] := ARRAY[
        'invoice_ref', 'invoice_label', 'version', 'updated_at', 'updated_by_id'
    ];
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status = 'annule' OR (OLD.status = 'clos' AND
        to_jsonb(NEW) - billed <> to_jsonb(OLD) - billed)
    THEN
        RAISE EXCEPTION 'Un lot de lavage clos ou annulé ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER batch_frozen BEFORE UPDATE OR DELETE ON laundry_batch
    FOR EACH ROW EXECUTE FUNCTION laundry_batch_frozen();

-- Les quantités parties ne changent plus ; celles du retour, une fois saisies, non plus.
CREATE FUNCTION laundry_batchline_frozen() RETURNS trigger AS $$
DECLARE
    found_status text;
BEGIN
    SELECT status INTO found_status FROM laundry_batch
        WHERE id = CASE WHEN TG_OP = 'DELETE' THEN OLD.batch_id ELSE NEW.batch_id END;
    IF found_status = 'a_envoyer' THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP <> 'UPDATE' OR found_status NOT IN ('envoye', 'recu')
        OR (NEW.batch_id, NEW.linen_type_id, NEW.sent)
            IS DISTINCT FROM (OLD.batch_id, OLD.linen_type_id, OLD.sent)
        OR (OLD.clean IS NOT NULL AND (NEW.clean, NEW.rewash, NEW.damaged, NEW.missing, NEW.extra)
            IS DISTINCT FROM (OLD.clean, OLD.rewash, OLD.damaged, OLD.missing, OLD.extra))
    THEN
        RAISE EXCEPTION 'Le contenu d''un lot parti ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER batchline_frozen BEFORE INSERT OR UPDATE OR DELETE ON laundry_batchline
    FOR EACH ROW EXECUTE FUNCTION laundry_batchline_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("laundry", "0003_lots_de_lavage")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in (BATCH, LINE)),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]

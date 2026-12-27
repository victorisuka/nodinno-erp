"""Produits, uniformes, linge des chambres, rachats : RLS, clés composées, écritures figées."""

from django.db import migrations

from apps.core.sql import composite, isolation

HOUSE, TYPE, BATCH = "core_establishment", "laundry_linentype", "laundry_batch"
PROGRAM, PRODUCT, USED, CHANGE, ISSUE, PURCHASE = TABLES = [
    f"laundry_{name}"
    for name in (
        "program", "programproduct", "batchproduct", "roomchange", "uniformissue", "linenpurchase",
    )
]
KEYS = [
    (PROGRAM, "establishment_id", HOUSE),
    (PRODUCT, "program_id", PROGRAM),
    (USED, "batch_id", BATCH),
    (BATCH, "program_id", PROGRAM),
    (CHANGE, "establishment_id", HOUSE),
    (ISSUE, "establishment_id", HOUSE),
    (ISSUE, "linen_type_id", TYPE),
    (ISSUE, "place_id", "laundry_place"),
    (ISSUE, "member_id", "core_membership"),
    (ISSUE, "signature_id", "core_storedfile"),
    ("laundry_discard", "uniform_issue_id", ISSUE),
    (PURCHASE, "establishment_id", HOUSE),
    (PURCHASE, "linen_type_id", TYPE),
]
FROZEN = """
CREATE FUNCTION laundry_written_once() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Cette écriture de la blanchisserie ne se modifie pas.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER batchproduct_frozen BEFORE UPDATE OR DELETE ON laundry_batchproduct
    FOR EACH ROW EXECUTE FUNCTION laundry_written_once();
CREATE TRIGGER roomchange_frozen BEFORE UPDATE OR DELETE ON laundry_roomchange
    FOR EACH ROW EXECUTE FUNCTION laundry_written_once();

-- Ce qui a été signé ne change plus ; seuls les retours et les pertes s'y ajoutent.
CREATE FUNCTION laundry_uniformissue_frozen() RETURNS trigger AS $$
DECLARE
    later text[] := ARRAY[
        'returned', 'lost', 'returned_at', 'version', 'updated_at', 'updated_by_id'
    ];
BEGIN
    IF TG_OP = 'DELETE' OR to_jsonb(NEW) - later <> to_jsonb(OLD) - later
        OR NEW.returned < OLD.returned
    THEN
        RAISE EXCEPTION 'Une remise d''uniforme signée ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER uniformissue_frozen BEFORE UPDATE OR DELETE ON laundry_uniformissue
    FOR EACH ROW EXECUTE FUNCTION laundry_uniformissue_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("laundry", "0007_produits_et_uniformes")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]

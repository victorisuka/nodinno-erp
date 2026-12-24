"""Clôture annuelle : RLS, clés composées, exercice et à-nouveaux figés (12.3, RG-CLA-01)."""

from django.db import migrations

from apps.core.sql import composite, isolation

YEAR, SEAL = "accounting_fiscalyear", "accounting_bookseal"
WORK, NOTE, OPENING = (
    "accounting_inventorywork",
    "accounting_yearnote",
    "accounting_openingline",
)
TABLES = [WORK, NOTE, OPENING]
KEYS = [
    (YEAR, "seal_id", SEAL),
    (WORK, "year_id", YEAR),
    (NOTE, "year_id", YEAR),
    (OPENING, "year_id", YEAR),
    (OPENING, "account_id", "accounting_account"),
    (OPENING, "third_party_id", "accounting_thirdparty"),
    (OPENING, "establishment_id", "core_establishment"),
    (OPENING, "source_id", "accounting_entryline"),
]
# Un exercice clôturé ne se rouvre pas (12.4) ; ce qui l'accompagne ne bouge plus.
FROZEN = f"""
CREATE FUNCTION accounting_year_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'cloture' THEN
        RAISE EXCEPTION 'Un exercice clôturé ne change plus.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER year_frozen BEFORE UPDATE OR DELETE ON {YEAR}
    FOR EACH ROW EXECUTE FUNCTION accounting_year_frozen();

CREATE FUNCTION accounting_year_part_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN target := OLD.year_id; ELSE target := NEW.year_id; END IF;
    IF (SELECT status FROM {YEAR} WHERE id = target) = 'cloture' THEN
        RAISE EXCEPTION 'Un exercice clôturé ne change plus.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE FUNCTION accounting_opening_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Les à-nouveaux définitifs ne changent plus.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER opening_frozen BEFORE UPDATE OR DELETE ON {OPENING}
    FOR EACH ROW EXECUTE FUNCTION accounting_opening_frozen();
"""
for table in TABLES:
    FROZEN += f"""
CREATE TRIGGER year_part_frozen BEFORE INSERT OR UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION accounting_year_part_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0017_cloture_annuelle")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

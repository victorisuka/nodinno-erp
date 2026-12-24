"""États et clôtures : RLS, clés composées et contenu figé (17.2, RG-PRD-02)."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, PERIOD = "accounting_ledger", "accounting_period"
TABLE, SEAL, BOOK = "accounting_statementtable", "accounting_bookseal", "accounting_sealedbook"
TABLES = [TABLE, SEAL, BOOK]
KEYS = [
    (TABLE, "ledger_id", LEDGER),
    (SEAL, "ledger_id", LEDGER),
    (SEAL, "through_id", PERIOD),
    (SEAL, "table_id", TABLE),
    (PERIOD, "seal_id", SEAL),
    (BOOK, "seal_id", SEAL),
    (BOOK, "file_id", "core_storedfile"),
]
# Une table publiée se remplace, une clôture prononcée ne bouge plus, ni ses livres.
FROZEN = f"""
CREATE FUNCTION accounting_statement_table_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['status', 'version', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.status = 'brouillon' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'publiee' AND NEW.status = 'remplacee'
        AND to_jsonb(NEW) - loose = to_jsonb(OLD) - loose THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Une table publiée ne se modifie plus.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER statement_table_frozen BEFORE UPDATE OR DELETE ON {TABLE}
    FOR EACH ROW EXECUTE FUNCTION accounting_statement_table_frozen();

CREATE FUNCTION accounting_seal_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'scellee' THEN
        RAISE EXCEPTION 'Une clôture prononcée est définitive.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER seal_frozen BEFORE UPDATE OR DELETE ON {SEAL}
    FOR EACH ROW EXECUTE FUNCTION accounting_seal_frozen();

CREATE FUNCTION accounting_sealed_book_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'INSERT' THEN target := NEW.seal_id; ELSE target := OLD.seal_id; END IF;
    IF TG_OP = 'UPDATE' OR EXISTS (SELECT 1 FROM {SEAL}
            WHERE id = target AND status = 'scellee') THEN
        RAISE EXCEPTION 'Les livres d''une clôture sont définitifs.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER sealed_book_frozen BEFORE INSERT OR UPDATE OR DELETE ON {BOOK}
    FOR EACH ROW EXECUTE FUNCTION accounting_sealed_book_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0011_etats_et_clotures")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

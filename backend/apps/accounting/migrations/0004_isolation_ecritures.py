"""Écritures : RLS, clés composées, équilibre et immuabilité garantis par la base (17.2)."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, ACCOUNT = "accounting_ledger", "accounting_account"
JOURNAL, YEAR, PERIOD = "accounting_journal", "accounting_fiscalyear", "accounting_period"
DEPARTMENT, PARTY = "accounting_department", "accounting_thirdparty"
ENTRY, LINE, FILE = "accounting_entry", "accounting_entryline", "accounting_entryfile"
TABLES = [DEPARTMENT, PARTY, ENTRY, LINE, FILE]
KEYS = [
    (DEPARTMENT, "ledger_id", LEDGER),
    (PARTY, "ledger_id", LEDGER),
    (PARTY, "account_id", ACCOUNT),
    (ENTRY, "ledger_id", LEDGER),
    (ENTRY, "journal_id", JOURNAL),
    (ENTRY, "year_id", YEAR),
    (ENTRY, "period_id", PERIOD),
    (ENTRY, "source_id", ENTRY),
    (LINE, "entry_id", ENTRY),
    (LINE, "account_id", ACCOUNT),
    (LINE, "third_party_id", PARTY),
    (LINE, "establishment_id", "core_establishment"),
    (LINE, "department_id", DEPARTMENT),
    (FILE, "entry_id", ENTRY),
    (FILE, "file_id", "core_storedfile"),
]
# RG-ECR-01 et RG-ECR-05 : vérifié à la fin de chaque transaction, même pour du SQL direct.
# L'organisation de la ligne est posée le temps du contrôle : au moment de valider la
# transaction, le contexte de la requête peut être déjà retiré, et la RLS cacherait les lignes.
BALANCE = f"""
CREATE FUNCTION accounting_entry_balanced() RETURNS trigger AS $$
DECLARE
    target uuid;
    organisation uuid;
    previous text := current_setting('app.organisation_id', true);
    rows integer;
    gap numeric;
    apart integer;
BEGIN
    IF TG_OP = 'DELETE' THEN organisation := OLD.organisation_id;
    ELSE organisation := NEW.organisation_id; END IF;
    IF TG_TABLE_NAME = '{ENTRY}' THEN target := NEW.id;
    ELSIF TG_OP = 'DELETE' THEN target := OLD.entry_id;
    ELSE target := NEW.entry_id; END IF;
    PERFORM set_config('app.organisation_id', organisation::text, true);
    IF EXISTS (SELECT 1 FROM {ENTRY} WHERE id = target) THEN
        SELECT count(*), COALESCE(sum(debit - credit), 0) INTO rows, gap
            FROM {LINE} WHERE entry_id = target;
        SELECT count(*) INTO apart FROM (
            SELECT 1 FROM {LINE} WHERE entry_id = target
            GROUP BY establishment_id HAVING sum(debit - credit) <> 0) AS places;
        IF rows < 2 OR gap <> 0 OR apart > 0 THEN
            RAISE EXCEPTION 'Écriture déséquilibrée ou de moins de deux lignes.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    PERFORM set_config('app.organisation_id', COALESCE(previous, ''), true);
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER entry_balanced AFTER INSERT ON {ENTRY}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_entry_balanced();
CREATE CONSTRAINT TRIGGER line_balanced AFTER INSERT OR UPDATE OR DELETE ON {LINE}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_entry_balanced();
"""
# Décision C5 : une écriture validée ne change plus, sauf pour devenir « corrigée ».
# RG-PRD-02 : rien n'entre dans une période qui n'est pas ouverte.
FROZEN = f"""
CREATE FUNCTION accounting_entry_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['status', 'version', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.status IN ('validee', 'corrigee') THEN
        IF TG_OP = 'UPDATE' AND OLD.status = 'validee' AND NEW.status = 'corrigee'
            AND to_jsonb(NEW) - loose = to_jsonb(OLD) - loose THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Une écriture validée est immuable.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER entry_frozen BEFORE UPDATE OR DELETE ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_frozen();

CREATE FUNCTION accounting_entry_period() RETURNS trigger AS $$
BEGIN
    IF NEW.status <> 'corrigee'
        AND (SELECT status FROM {PERIOD} WHERE id = NEW.period_id) IS DISTINCT FROM 'ouverte' THEN
        RAISE EXCEPTION 'La période de cette écriture n''est pas ouverte.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER entry_period BEFORE INSERT OR UPDATE ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_period();

CREATE FUNCTION accounting_entry_part_frozen() RETURNS trigger AS $$
BEGIN
    IF (TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM {ENTRY}
            WHERE id = OLD.entry_id AND status IN ('validee', 'corrigee')))
        OR (TG_OP <> 'DELETE' AND EXISTS (SELECT 1 FROM {ENTRY}
            WHERE id = NEW.entry_id AND status IN ('validee', 'corrigee'))) THEN
        RAISE EXCEPTION 'Une écriture validée est immuable.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER line_frozen BEFORE INSERT OR UPDATE OR DELETE ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_part_frozen();
CREATE TRIGGER file_frozen BEFORE INSERT OR UPDATE OR DELETE ON {FILE}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_part_frozen();

CREATE FUNCTION accounting_line_complete() RETURNS trigger AS $$
DECLARE
    target {ACCOUNT}%ROWTYPE;
BEGIN
    SELECT * INTO target FROM {ACCOUNT} WHERE id = NEW.account_id;
    IF target.is_control AND NEW.third_party_id IS NULL THEN
        RAISE EXCEPTION 'Un compte collectif exige un tiers.' USING ERRCODE = 'check_violation';
    END IF;
    IF target.number ~ '^[67]' AND NEW.department_id IS NULL THEN
        RAISE EXCEPTION 'Les classes 6 et 7 exigent un service.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER line_complete BEFORE INSERT OR UPDATE ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION accounting_line_complete();
"""
for table, column in (
    (DEPARTMENT, "ledger_id"),
    (PARTY, "ledger_id"),
    (PARTY, "account_id"),
    (ENTRY, "ledger_id"),
    (LINE, "entry_id"),
):
    FROZEN += f"""
CREATE TRIGGER frozen_{column} BEFORE UPDATE ON {table}
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('{column}');
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0003_ecritures")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(BALANCE),
        migrations.RunSQL(FROZEN),
    ]

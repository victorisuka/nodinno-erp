"""Banque et taxes : RLS, clés composées, pointages équilibrés et contenu figé (9.5, 10.4)."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, JOURNAL = "accounting_ledger", "accounting_journal"
ACCOUNT, ENTRY, LINE = "accounting_account", "accounting_entry", "accounting_entryline"
TAX, BANK = "accounting_entrytax", "accounting_bankaccount"
STATEMENT, ROW = "accounting_treasurystatement", "accounting_treasuryline"
POINTING = "accounting_pointing"
SIDE_BANK, SIDE_BOOK = "accounting_pointedstatementline", "accounting_pointedentryline"
RETURN, RETURNED = "accounting_taxreturn", "accounting_taxreturnline"
TABLES = [TAX, BANK, STATEMENT, ROW, POINTING, SIDE_BANK, SIDE_BOOK, RETURN, RETURNED]
KEYS = [
    (TAX, "line_id", LINE),
    (BANK, "ledger_id", LEDGER),
    (BANK, "journal_id", JOURNAL),
    (STATEMENT, "ledger_id", LEDGER),
    (STATEMENT, "journal_id", JOURNAL),
    (ROW, "statement_id", STATEMENT),
    (POINTING, "ledger_id", LEDGER),
    (POINTING, "journal_id", JOURNAL),
    (POINTING, "entry_id", ENTRY),
    (POINTING, "closed_with_id", STATEMENT),
    (SIDE_BANK, "pointing_id", POINTING),
    (SIDE_BANK, "line_id", ROW),
    (SIDE_BOOK, "pointing_id", POINTING),
    (SIDE_BOOK, "line_id", LINE),
    (RETURN, "ledger_id", LEDGER),
    (RETURN, "entry_id", ENTRY),
    (RETURNED, "tax_return_id", RETURN),
    (RETURNED, "line_id", LINE),
]
FROZEN = f"""
CREATE FUNCTION accounting_entry_tax_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'INSERT' THEN target := NEW.line_id; ELSE target := OLD.line_id; END IF;
    IF TG_OP = 'UPDATE' OR EXISTS (SELECT 1 FROM {LINE} l JOIN {ENTRY} e ON e.id = l.entry_id
            WHERE l.id = target AND e.status IN ('validee', 'corrigee')) THEN
        RAISE EXCEPTION 'Une écriture validée est immuable.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER entry_tax_frozen BEFORE INSERT OR UPDATE OR DELETE ON {TAX}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_tax_frozen();

-- RG-TRE-01 : un relevé importé ne change plus ; il s'arrête, une seule fois.
CREATE FUNCTION accounting_statement_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['status', 'state', 'closed_at', 'closed_by_id', 'version', 'updated_at',
                          'updated_by_id'];
BEGIN
    IF OLD.status = 'a_rapprocher' AND (TG_OP = 'DELETE'
            OR to_jsonb(NEW) - loose = to_jsonb(OLD) - loose) THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    RAISE EXCEPTION 'Un relevé importé ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER statement_frozen BEFORE UPDATE OR DELETE ON {STATEMENT}
    FOR EACH ROW EXECUTE FUNCTION accounting_statement_frozen();

CREATE FUNCTION accounting_treasury_line_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
    loose text[] := ARRAY['note', 'updated_at', 'updated_by_id'];
BEGIN
    IF TG_OP = 'INSERT' THEN target := NEW.statement_id; ELSE target := OLD.statement_id; END IF;
    IF EXISTS (SELECT 1 FROM {STATEMENT} WHERE id = target AND status = 'arrete')
        OR (TG_OP = 'UPDATE' AND to_jsonb(NEW) - loose <> to_jsonb(OLD) - loose) THEN
        RAISE EXCEPTION 'Un relevé importé ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER treasury_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON {ROW}
    FOR EACH ROW EXECUTE FUNCTION accounting_treasury_line_frozen();

CREATE FUNCTION accounting_pointing_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['closed_with_id', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.closed_with_id IS NULL AND (TG_OP = 'DELETE'
            OR to_jsonb(NEW) - loose = to_jsonb(OLD) - loose) THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    RAISE EXCEPTION 'Un pointage retenu par un état arrêté ne change plus.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER pointing_frozen BEFORE UPDATE OR DELETE ON {POINTING}
    FOR EACH ROW EXECUTE FUNCTION accounting_pointing_frozen();

CREATE FUNCTION accounting_pointed_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'INSERT' THEN target := NEW.pointing_id; ELSE target := OLD.pointing_id; END IF;
    IF TG_OP = 'UPDATE' OR EXISTS (SELECT 1 FROM {POINTING}
            WHERE id = target AND closed_with_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Un pointage retenu par un état arrêté ne change plus.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER pointed_bank_frozen BEFORE INSERT OR UPDATE OR DELETE ON {SIDE_BANK}
    FOR EACH ROW EXECUTE FUNCTION accounting_pointed_frozen();
CREATE TRIGGER pointed_book_frozen BEFORE INSERT OR UPDATE OR DELETE ON {SIDE_BOOK}
    FOR EACH ROW EXECUTE FUNCTION accounting_pointed_frozen();

-- RG-FIS-01.
CREATE FUNCTION accounting_tax_return_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'arretee' THEN
        RAISE EXCEPTION 'Une déclaration arrêtée ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER tax_return_frozen BEFORE UPDATE OR DELETE ON {RETURN}
    FOR EACH ROW EXECUTE FUNCTION accounting_tax_return_frozen();

CREATE FUNCTION accounting_tax_return_line_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP <> 'INSERT' OR EXISTS (SELECT 1 FROM {RETURN}
            WHERE id = NEW.tax_return_id AND status = 'arretee') THEN
        RAISE EXCEPTION 'Une déclaration arrêtée ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER tax_return_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON {RETURNED}
    FOR EACH ROW EXECUTE FUNCTION accounting_tax_return_line_frozen();
"""
# Vérifié à la fin de chaque transaction, même pour du SQL direct : les deux côtés d'un pointage
# font le même montant, dans la devise du compte, et ses écritures sont bien sur ce compte.
# L'organisation est posée le temps du contrôle, comme pour l'équilibre des écritures (0004).
BALANCED = f"""
CREATE FUNCTION accounting_pointing_balanced() RETURNS trigger AS $$
DECLARE
    previous text := current_setting('app.organisation_id', true);
    organisation uuid;
    target uuid;
    own {ACCOUNT}%ROWTYPE;
    legal text;
    bank numeric;
    book numeric;
BEGIN
    IF TG_OP = 'DELETE' THEN target := OLD.pointing_id; organisation := OLD.organisation_id;
    ELSE target := NEW.pointing_id; organisation := NEW.organisation_id; END IF;
    PERFORM set_config('app.organisation_id', organisation::text, true);
    IF EXISTS (SELECT 1 FROM {POINTING} WHERE id = target) THEN
        SELECT a.* INTO own FROM {POINTING} p JOIN {JOURNAL} j ON j.id = p.journal_id
            JOIN {ACCOUNT} a ON a.id = j.account_id WHERE p.id = target;
        SELECT currency INTO legal FROM {LEDGER} WHERE id = own.ledger_id;
        SELECT COALESCE(sum(r.amount), 0) INTO bank
            FROM {SIDE_BANK} s JOIN {ROW} r ON r.id = s.line_id WHERE s.pointing_id = target;
        SELECT COALESCE(sum(CASE WHEN own.currency IN ('', legal) THEN l.debit - l.credit
                WHEN l.debit = 0 THEN -l.original_amount ELSE l.original_amount END), 0) INTO book
            FROM {SIDE_BOOK} s JOIN {LINE} l ON l.id = s.line_id WHERE s.pointing_id = target;
        IF bank <> book OR EXISTS (SELECT 1 FROM {SIDE_BOOK} s JOIN {LINE} l ON l.id = s.line_id
                WHERE s.pointing_id = target AND l.account_id <> own.id) THEN
            RAISE EXCEPTION 'Un pointage relie des lignes d''un même compte et d''un même montant.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    PERFORM set_config('app.organisation_id', COALESCE(previous, ''), true);
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER pointed_bank_balanced AFTER INSERT OR DELETE ON {SIDE_BANK}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_pointing_balanced();
CREATE CONSTRAINT TRIGGER pointed_book_balanced AFTER INSERT OR DELETE ON {SIDE_BOOK}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_pointing_balanced();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0013_banque_et_taxes")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
        migrations.RunSQL(BALANCED),
    ]

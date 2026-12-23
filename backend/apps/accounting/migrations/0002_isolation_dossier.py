"""RLS et clés composées du dossier comptable ; ce que la base elle-même refuse."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, ACCOUNT = "accounting_ledger", "accounting_account"
JOURNAL, YEAR, PERIOD = "accounting_journal", "accounting_fiscalyear", "accounting_period"
TABLES = [LEDGER, ACCOUNT, JOURNAL, YEAR, PERIOD]
KEYS = [
    (LEDGER, "legal_entity_id", "core_legalentity"),
    (ACCOUNT, "ledger_id", LEDGER),
    (ACCOUNT, "parent_id", ACCOUNT),
    (JOURNAL, "ledger_id", LEDGER),
    (JOURNAL, "account_id", ACCOUNT),
    (YEAR, "ledger_id", LEDGER),
    (PERIOD, "year_id", YEAR),
]
# RG-PRD-05 : deux exercices d'un dossier ne se chevauchent pas.
NO_OVERLAP = f"""
CREATE EXTENSION IF NOT EXISTS btree_gist;
ALTER TABLE {YEAR} ADD CONSTRAINT accounting_year_no_overlap EXCLUDE USING gist (
    ledger_id WITH =, daterange(starts_on, ends_on, '[]') WITH &&
);
"""
# RG-FIS-04 : la monnaie d'un dossier actif est figée, et il ne redevient pas un brouillon.
# RG-PRD-02 : une période clôturée ne change plus, quel que soit le droit de la personne.
# Le numéro d'un compte, le code et le type d'un journal les identifient : ils ne changent pas.
FROZEN = f"""
CREATE FUNCTION accounting_ledger_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'actif' AND (TG_OP = 'DELETE' OR NEW.status <> 'actif'
        OR NEW.currency <> OLD.currency OR NEW.legal_entity_id <> OLD.legal_entity_id) THEN
        RAISE EXCEPTION 'Un dossier comptable actif garde son entité, sa monnaie et son statut.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER ledger_frozen BEFORE UPDATE OR DELETE ON {LEDGER}
    FOR EACH ROW EXECUTE FUNCTION accounting_ledger_frozen();

CREATE FUNCTION accounting_period_sealed() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'cloturee' THEN
        RAISE EXCEPTION 'Une période clôturée ne se modifie ni ne se rouvre.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER period_sealed BEFORE UPDATE OR DELETE ON {PERIOD}
    FOR EACH ROW EXECUTE FUNCTION accounting_period_sealed();

"""
for table, column in (
    (ACCOUNT, "number"),
    (ACCOUNT, "ledger_id"),
    (JOURNAL, "code"),
    (JOURNAL, "type"),
    (JOURNAL, "ledger_id"),
):
    FROZEN += f"""
CREATE TRIGGER frozen_{column} BEFORE UPDATE ON {table}
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('{column}');
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0001_dossier")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(NO_OVERLAP),
        migrations.RunSQL(FROZEN),
    ]

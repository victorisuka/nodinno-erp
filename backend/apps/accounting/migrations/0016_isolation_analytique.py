"""Analytique et exports : RLS, clés composées, totaux nuls et contenu figé (11.6, 13.5)."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, ACCOUNT = "accounting_ledger", "accounting_account"
DEPARTMENT, PERIOD = "accounting_department", "accounting_period"
ESTABLISHMENT, LINE = "core_establishment", "accounting_entryline"
KEY, SHARE = "accounting_allocationkey", "accounting_keyshare"
ALLOCATION = "accounting_allocation"
ENTRY, PART = "accounting_analyticentry", "accounting_analyticline"
TEMPLATE, EXPORT = "accounting_exporttemplate", "accounting_accountingexport"
TABLES = [KEY, SHARE, ALLOCATION, ENTRY, PART, TEMPLATE, EXPORT]
KEYS = [
    (KEY, "ledger_id", LEDGER),
    (SHARE, "key_id", KEY),
    (SHARE, "establishment_id", ESTABLISHMENT),
    (SHARE, "department_id", DEPARTMENT),
    (ALLOCATION, "ledger_id", LEDGER),
    (ALLOCATION, "establishment_id", ESTABLISHMENT),
    (ALLOCATION, "department_id", DEPARTMENT),
    (ALLOCATION, "key_id", KEY),
    (ENTRY, "ledger_id", LEDGER),
    (ENTRY, "period_id", PERIOD),
    (ENTRY, "allocation_id", ALLOCATION),
    (PART, "entry_id", ENTRY),
    (PART, "account_id", ACCOUNT),
    (PART, "establishment_id", ESTABLISHMENT),
    (PART, "department_id", DEPARTMENT),
    (PART, "source_id", LINE),
    (TEMPLATE, "ledger_id", LEDGER),
    (EXPORT, "ledger_id", LEDGER),
    (EXPORT, "establishment_id", ESTABLISHMENT),
]
# Place habituelle des services proposés par Nodinno ; les autres restent à classer.
SECTIONS = {
    "exploite": ("HEB", "RES", "AUT"),
    "non_reparti": ("ADM", "INF", "VEN", "ENT", "ENE"),
    "apres_rbe": ("GES",),
}
CLASSIFY = "".join(
    f"UPDATE {DEPARTMENT} SET section = '{section}' WHERE section = ''"
    f" AND code IN ({', '.join(repr(code) for code in codes)});\n"
    for section, codes in SECTIONS.items()
)
FROZEN = f"""
CREATE FUNCTION accounting_analytic_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['undone_at', 'undone_by_id', 'undone_reason', 'updated_at',
                          'updated_by_id'];
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.undone_at IS NULL
        AND to_jsonb(NEW) - loose = to_jsonb(OLD) - loose THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Une écriture analytique ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER analytic_entry_frozen BEFORE UPDATE OR DELETE ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION accounting_analytic_frozen();

CREATE FUNCTION accounting_analytic_line_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Une écriture analytique ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER analytic_line_frozen BEFORE UPDATE OR DELETE ON {PART}
    FOR EACH ROW EXECUTE FUNCTION accounting_analytic_line_frozen();

CREATE FUNCTION accounting_export_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'La trace d''un export ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER export_frozen BEFORE UPDATE OR DELETE ON {EXPORT}
    FOR EACH ROW EXECUTE FUNCTION accounting_export_frozen();
"""
# RG-ANA-01 : le total de chaque compte reste celui de la comptabilité générale. L'organisation
# est posée le temps du contrôle, comme pour l'équilibre des écritures (0004).
BALANCED = f"""
CREATE FUNCTION accounting_analytic_balanced() RETURNS trigger AS $$
DECLARE
    previous text := current_setting('app.organisation_id', true);
BEGIN
    PERFORM set_config('app.organisation_id', NEW.organisation_id::text, true);
    IF EXISTS (SELECT 1 FROM {PART} WHERE entry_id = NEW.entry_id
            GROUP BY account_id HAVING sum(amount) <> 0) THEN
        RAISE EXCEPTION 'Une écriture analytique ne change le total d''aucun compte.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM set_config('app.organisation_id', COALESCE(previous, ''), true);
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER analytic_balanced AFTER INSERT ON {PART}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_analytic_balanced();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0015_analytique_et_exports")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        # Le propriétaire des tables classe les services de toutes les organisations.
        migrations.RunSQL(
            f"ALTER TABLE {DEPARTMENT} NO FORCE ROW LEVEL SECURITY;\n{CLASSIFY}"
            f"ALTER TABLE {DEPARTMENT} FORCE ROW LEVEL SECURITY;"
        ),
        migrations.RunSQL(FROZEN),
        migrations.RunSQL(BALANCED),
    ]

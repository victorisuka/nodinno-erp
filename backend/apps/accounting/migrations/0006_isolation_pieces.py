"""Pièces et règles : RLS, clés composées, durées sans recouvrement et immuabilité (17.2)."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, ACCOUNT, ENTRY = "accounting_ledger", "accounting_account", "accounting_entry"
RULE, VERSION, LINE = "accounting_postingrule", "accounting_ruleversion", "accounting_ruleline"
GROUP, DOCUMENT = "accounting_dailygroup", "accounting_sourcedocument"
PLACE = "core_establishment"
TABLES = [RULE, VERSION, LINE, GROUP, DOCUMENT]
KEYS = [
    (RULE, "ledger_id", LEDGER),
    (RULE, "establishment_id", PLACE),
    (VERSION, "rule_id", RULE),
    (LINE, "rule_version_id", VERSION),
    (LINE, "account_id", ACCOUNT),
    (LINE, "department_id", "accounting_department"),
    (LINE, "third_party_id", "accounting_thirdparty"),
    (GROUP, "ledger_id", LEDGER),
    (GROUP, "establishment_id", PLACE),
    (GROUP, "entry_id", ENTRY),
    (DOCUMENT, "ledger_id", LEDGER),
    (DOCUMENT, "event_id", "core_domainevent"),
    (DOCUMENT, "establishment_id", PLACE),
    (DOCUMENT, "entry_id", ENTRY),
    (DOCUMENT, "group_id", GROUP),
]
# Une seule version d'une règle vaut à une date.
NO_OVERLAP = f"""
ALTER TABLE {VERSION} ADD CONSTRAINT accounting_rule_no_overlap EXCLUDE USING gist (
    rule_id WITH =, daterange(valid_from, valid_to, '[]') WITH &&
) WHERE (status IN ('publiee', 'remplacee'));
"""
# RG-IMA-03 : une version publiée ne peut plus que se faire remplacer.
# RG-IMA-01 et 02 : une pièce ne se supprime pas ; comptabilisée, elle ne change plus.
FROZEN = f"""
CREATE FUNCTION accounting_rule_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['status', 'valid_to', 'version', 'updated_at', 'updated_by_id'];
BEGIN
    IF OLD.status IN ('publiee', 'remplacee') THEN
        IF TG_OP = 'UPDATE' AND OLD.status = 'publiee' AND NEW.status = 'remplacee'
            AND to_jsonb(NEW) - loose = to_jsonb(OLD) - loose THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Une règle publiée ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER rule_frozen BEFORE UPDATE OR DELETE ON {VERSION}
    FOR EACH ROW EXECUTE FUNCTION accounting_rule_frozen();

CREATE FUNCTION accounting_rule_line_frozen() RETURNS trigger AS $$
BEGIN
    IF (TG_OP <> 'INSERT' AND EXISTS (SELECT 1 FROM {VERSION}
            WHERE id = OLD.rule_version_id AND status IN ('publiee', 'remplacee')))
        OR (TG_OP <> 'DELETE' AND EXISTS (SELECT 1 FROM {VERSION}
            WHERE id = NEW.rule_version_id AND status IN ('publiee', 'remplacee'))) THEN
        RAISE EXCEPTION 'Une règle publiée ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER rule_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION accounting_rule_line_frozen();

CREATE FUNCTION accounting_document_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Une pièce reçue ne se supprime pas.' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'comptabilisee' THEN
        RAISE EXCEPTION 'Une pièce comptabilisée ne change plus.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER document_frozen BEFORE UPDATE OR DELETE ON {DOCUMENT}
    FOR EACH ROW EXECUTE FUNCTION accounting_document_frozen();
"""
for table, column in (
    (RULE, "ledger_id"),
    (RULE, "kind"),
    (RULE, "establishment_id"),
    (RULE, "family"),
    (RULE, "tax"),
    (RULE, "method"),
    (DOCUMENT, "event_id"),
    (DOCUMENT, "ledger_id"),
):
    FROZEN += f"""
CREATE TRIGGER frozen_{column} BEFORE UPDATE ON {table}
    FOR EACH ROW EXECUTE FUNCTION core_reject_frozen_change('{column}');
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0005_pieces_et_regles")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(NO_OVERLAP),
        migrations.RunSQL(FROZEN),
    ]

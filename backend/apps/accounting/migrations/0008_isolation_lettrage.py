"""Lettrage : RLS, clés composées, équilibre des groupes et immuabilité (8.2, 8.6 et 17.2)."""

from django.db import migrations

from apps.core.sql import composite, isolation

ACCOUNT, ENTRY, LINE = "accounting_account", "accounting_entry", "accounting_entryline"
PARTY = "accounting_thirdparty"
MATCHING, PART = "accounting_matching", "accounting_matchingline"
KEYS = [
    (PARTY, "merged_into_id", PARTY),
    (MATCHING, "ledger_id", "accounting_ledger"),
    (MATCHING, "account_id", ACCOUNT),
    (MATCHING, "third_party_id", PARTY),
    (MATCHING, "gap_entry_id", ENTRY),
    (PART, "matching_id", MATCHING),
    (PART, "line_id", LINE),
]
# Vérifié à la fin de chaque transaction, même pour du SQL direct :
# - RG-TIE-02 : un seul compte, un seul tiers (celui d'une fiche fusionnée compris), et un
#   groupe équilibré ;
# - une ligne n'est jamais lettrée au-delà de son montant, dans aucune des deux devises ;
# - seule une écriture validée se lettre.
# L'organisation est posée le temps du contrôle, comme pour l'équilibre des écritures (0004).
BALANCED = f"""
CREATE FUNCTION accounting_matching_balanced() RETURNS trigger AS $$
DECLARE
    previous text := current_setting('app.organisation_id', true);
    target {MATCHING}%ROWTYPE;
    source {LINE}%ROWTYPE;
    net numeric;
    used numeric;
    used_original numeric;
BEGIN
    PERFORM set_config('app.organisation_id', NEW.organisation_id::text, true);
    SELECT * INTO target FROM {MATCHING} WHERE id = NEW.matching_id;
    SELECT * INTO source FROM {LINE} WHERE id = NEW.line_id;
    IF source.account_id IS DISTINCT FROM target.account_id
        OR (SELECT COALESCE(merged_into_id, id) FROM {PARTY} WHERE id = source.third_party_id)
            IS DISTINCT FROM
            (SELECT COALESCE(merged_into_id, id) FROM {PARTY} WHERE id = target.third_party_id)
    THEN
        RAISE EXCEPTION 'Un lettrage relie les lignes d''un seul compte et d''un seul tiers.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF (SELECT status FROM {ENTRY} WHERE id = source.entry_id)
        NOT IN ('validee', 'corrigee') THEN
        RAISE EXCEPTION 'Une ligne en brouillard ne se lettre pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF (SELECT sum(amount) FROM {PART} WHERE matching_id = NEW.matching_id) <> 0 THEN
        RAISE EXCEPTION 'Un groupe de lettrage est équilibré.' USING ERRCODE = 'check_violation';
    END IF;
    net := source.debit - source.credit;
    SELECT sum(part.amount), sum(part.original_amount) INTO used, used_original
        FROM {PART} part JOIN {MATCHING} m ON m.id = part.matching_id
        WHERE part.line_id = NEW.line_id AND m.undone_at IS NULL;
    IF used * sign(net) < 0 OR abs(used) > abs(net)
        OR abs(used_original) > abs(source.original_amount) THEN
        RAISE EXCEPTION 'Une ligne ne se lettre pas au-delà de son montant.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM set_config('app.organisation_id', COALESCE(previous, ''), true);
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER matching_balanced AFTER INSERT ON {PART}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_matching_balanced();
"""
# Un groupe ne change pas : il se défait une fois, et reste lisible.
FROZEN = f"""
CREATE FUNCTION accounting_matching_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['undone_at', 'undone_by_id', 'undone_reason', 'updated_at',
                          'updated_by_id'];
BEGIN
    IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = '{MATCHING}' THEN
        IF OLD.undone_at IS NULL AND NEW.undone_at IS NOT NULL
            AND to_jsonb(NEW) - loose = to_jsonb(OLD) - loose THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'Un lettrage se défait, il ne se modifie pas.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER matching_frozen BEFORE UPDATE OR DELETE ON {MATCHING}
    FOR EACH ROW EXECUTE FUNCTION accounting_matching_frozen();
CREATE TRIGGER matching_line_frozen BEFORE UPDATE OR DELETE ON {PART}
    FOR EACH ROW EXECUTE FUNCTION accounting_matching_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0007_lettrage")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in (MATCHING, PART))),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(BALANCED),
        migrations.RunSQL(FROZEN),
    ]

"""Frais et règlements : RLS, clés composées et pièces figées (17.2)."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, ACCOUNT, ENTRY = "accounting_ledger", "accounting_account", "accounting_entry"
PLACE, PARTY = "core_establishment", "accounting_thirdparty"
FAMILY = "accounting_stockfamily"
EXPENSE, EXPENSE_LINE = "accounting_expenseinvoice", "accounting_expenseline"
ORDER, PAYMENT = "accounting_paymentorder", "accounting_paymentline"
TABLES = [FAMILY, EXPENSE, EXPENSE_LINE, ORDER, PAYMENT]
KEYS = [
    (FAMILY, "ledger_id", LEDGER),
    (EXPENSE, "ledger_id", LEDGER),
    (EXPENSE, "establishment_id", PLACE),
    (EXPENSE, "third_party_id", PARTY),
    (EXPENSE, "file_id", "core_storedfile"),
    (EXPENSE, "entry_id", ENTRY),
    (EXPENSE, "cancel_entry_id", ENTRY),
    (EXPENSE_LINE, "invoice_id", EXPENSE),
    (EXPENSE_LINE, "account_id", ACCOUNT),
    (EXPENSE_LINE, "department_id", "accounting_department"),
    (ORDER, "ledger_id", LEDGER),
    (ORDER, "establishment_id", PLACE),
    (ORDER, "journal_id", "accounting_journal"),
    (ORDER, "entry_id", ENTRY),
    (ORDER, "cancel_entry_id", ENTRY),
    (PAYMENT, "order_id", ORDER),
    (PAYMENT, "third_party_id", PARTY),
]
# Une facture comptée, un ordre soumis : le contenu ne change plus, seule la suite s'écrit.
FROZEN = f"""
CREATE FUNCTION accounting_payable_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['status', 'entry_id', 'cancel_entry_id', 'authors', 'decided_by_id',
        'decided_at', 'reason', 'paid_amount', 'executed_at', 'executed_by_id', 'file_hash',
        'file_taken_at', 'reference', 'paid_on', 'confirmed_by_id', 'version', 'updated_at',
        'updated_by_id'];
BEGIN
    IF OLD.status = 'brouillon' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE' OR to_jsonb(NEW) - loose <> to_jsonb(OLD) - loose THEN
        RAISE EXCEPTION 'Cette pièce ne se modifie plus.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER expense_frozen BEFORE UPDATE OR DELETE ON {EXPENSE}
    FOR EACH ROW EXECUTE FUNCTION accounting_payable_frozen();
CREATE TRIGGER order_frozen BEFORE UPDATE OR DELETE ON {ORDER}
    FOR EACH ROW EXECUTE FUNCTION accounting_payable_frozen();

CREATE FUNCTION accounting_expense_line_frozen() RETURNS trigger AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM {EXPENSE} WHERE status <> 'brouillon'
            AND id IN (OLD.invoice_id, CASE WHEN TG_OP = 'UPDATE' THEN NEW.invoice_id END)) THEN
        RAISE EXCEPTION 'Cette pièce ne se modifie plus.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER expense_line_frozen BEFORE UPDATE OR DELETE ON {EXPENSE_LINE}
    FOR EACH ROW EXECUTE FUNCTION accounting_expense_line_frozen();

CREATE FUNCTION accounting_payment_line_frozen() RETURNS trigger AS $$
DECLARE
    loose text[] := ARRAY['active', 'rejected', 'updated_at', 'updated_by_id'];
BEGIN
    IF EXISTS (SELECT 1 FROM {ORDER} WHERE status <> 'brouillon' AND id = OLD.order_id)
        AND (TG_OP = 'DELETE' OR to_jsonb(NEW) - loose <> to_jsonb(OLD) - loose) THEN
        RAISE EXCEPTION 'Cette pièce ne se modifie plus.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER payment_line_frozen BEFORE UPDATE OR DELETE ON {PAYMENT}
    FOR EACH ROW EXECUTE FUNCTION accounting_payment_line_frozen();
"""
# Factures à recevoir et avances versées se suivent par pièce, comme le 4191.
FOLLOWED = f"""
ALTER TABLE {ACCOUNT} NO FORCE ROW LEVEL SECURITY;
UPDATE {ACCOUNT} SET is_matchable = true
    WHERE NOT is_matchable AND (number LIKE '408%' OR number LIKE '4091%');
ALTER TABLE {ACCOUNT} FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0009_frais_et_reglements")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
        migrations.RunSQL(FOLLOWED),
    ]

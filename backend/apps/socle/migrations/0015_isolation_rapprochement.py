"""RLS du rapprochement ; une ligne de relevé importée garde sa date, son montant, sa référence."""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("socle_bankstatement", "establishment_id", "core_establishment"),
    ("socle_bankstatement", "method_id", "socle_paymentmethod"),
    ("socle_statementline", "statement_id", "socle_bankstatement"),
    ("socle_statementline", "payment_id", "socle_payment"),
]
FROZEN = """
CREATE FUNCTION socle_statement_line_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NEW.date IS DISTINCT FROM OLD.date
       OR NEW.amount IS DISTINCT FROM OLD.amount OR NEW.reference IS DISTINCT FROM OLD.reference
       OR NEW.statement_id IS DISTINCT FROM OLD.statement_id THEN
        RAISE EXCEPTION 'RELEVE_IMMUABLE : une ligne de relevé importée ne change pas'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER statement_line_frozen BEFORE UPDATE OR DELETE ON socle_statementline
    FOR EACH ROW EXECUTE FUNCTION socle_statement_line_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0014_rapprochement")]

    operations = [
        migrations.RunSQL(isolation("socle_bankstatement") + isolation("socle_statementline")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]

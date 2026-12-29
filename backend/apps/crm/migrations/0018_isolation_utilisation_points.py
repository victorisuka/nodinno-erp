"""Points réservés et valeur du mois : RLS, clés composées ; ce qui est arrêté est figé."""

from django.db import migrations

from apps.core.sql import composite, isolation

HOLD, VALUE = "crm_loyaltyhold", "crm_loyaltyvalue"
KEYS = [
    (HOLD, "account_id", "crm_loyaltyaccount"),
    (HOLD, "establishment_id", "core_establishment"),
    (HOLD, "rule_id", "crm_loyaltyversion"),
]
RULES = """
-- Une réservation consommée, libérée ou expirée ne revient pas.
CREATE FUNCTION crm_loyaltyhold_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status <> 'reservee'
        OR (NEW.account_id, NEW.context, NEW.context_ref, NEW.points, NEW.amount, NEW.currency,
            NEW.rule_id) IS DISTINCT FROM
           (OLD.account_id, OLD.context, OLD.context_ref, OLD.points, OLD.amount, OLD.currency,
            OLD.rule_id)
    THEN
        RAISE EXCEPTION 'Une réservation de points terminée ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER loyaltyhold_frozen BEFORE UPDATE OR DELETE ON crm_loyaltyhold
    FOR EACH ROW EXECUTE FUNCTION crm_loyaltyhold_frozen();

CREATE FUNCTION crm_loyaltyvalue_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'La valeur d''un mois arrêté ne se modifie pas.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER loyaltyvalue_frozen BEFORE UPDATE OR DELETE ON crm_loyaltyvalue
    FOR EACH ROW EXECUTE FUNCTION crm_loyaltyvalue_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("crm", "0017_utilisation_points")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in (HOLD, VALUE)),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(RULES),
    ]

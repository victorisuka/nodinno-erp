"""Fidélité : RLS, clés composées ; un règlement publié et un mouvement de points sont figés."""

from django.db import migrations

from apps.core.sql import composite, isolation

NAMES = "program version house account step movement adjustment".split()
PROGRAM, VERSION, HOUSE, ACCOUNT, STEP, MOVEMENT, ADJUSTMENT = TABLES = [
    f"crm_loyalty{name}" for name in NAMES
]
PLACE = "core_establishment"
KEYS = [
    (VERSION, "program_id", PROGRAM),
    (HOUSE, "establishment_id", PLACE),
    (ACCOUNT, "customer_id", "socle_customer"),
    (ACCOUNT, "establishment_id", PLACE),
    (ACCOUNT, "terms_id", VERSION),
    (ACCOUNT, "merged_into_id", ACCOUNT),
    (STEP, "account_id", ACCOUNT),
    (MOVEMENT, "account_id", ACCOUNT),
    (MOVEMENT, "establishment_id", PLACE),
    (MOVEMENT, "rule_id", VERSION),
    (ADJUSTMENT, "account_id", ACCOUNT),
    (ADJUSTMENT, "establishment_id", PLACE),
]
RULES = """
-- RG-FID-09 : une règle publiée ne change plus ; seule sa prise d'effet se note.
CREATE FUNCTION crm_loyaltyversion_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.published_at IS NOT NULL AND (TG_OP = 'DELETE'
        OR (NEW.program_id, NEW.number, NEW.base_rate, NEW.point_value, NEW.currency, NEW.families,
            NEW.excluded_sources, NEW.exclude_events, NEW.expiry_months, NEW.approval_over,
            NEW.levels, NEW.terms, NEW.valid_from, NEW.published_at, NEW.reduced)
        IS DISTINCT FROM
        (OLD.program_id, OLD.number, OLD.base_rate, OLD.point_value, OLD.currency, OLD.families,
            OLD.excluded_sources, OLD.exclude_events, OLD.expiry_months, OLD.approval_over,
            OLD.levels, OLD.terms, OLD.valid_from, OLD.published_at, OLD.reduced))
    THEN
        RAISE EXCEPTION 'Un règlement publié ne change plus.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER loyaltyversion_frozen BEFORE UPDATE OR DELETE ON crm_loyaltyversion
    FOR EACH ROW EXECUTE FUNCTION crm_loyaltyversion_frozen();

-- 13.5 : un mouvement se corrige par un autre mouvement. Son motif peut seulement s'effacer, à
-- l'anonymisation.
CREATE FUNCTION crm_loyaltymovement_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE'
        OR (NEW.account_id, NEW.kind, NEW.points, NEW.occurred_on, NEW.establishment_id,
            NEW.base_amount, NEW.rule_id, NEW.multiplier, NEW.piece_ref, NEW.reference,
            NEW.source_ref, NEW.author_id, NEW.created_at) IS DISTINCT FROM
           (OLD.account_id, OLD.kind, OLD.points, OLD.occurred_on, OLD.establishment_id,
            OLD.base_amount, OLD.rule_id, OLD.multiplier, OLD.piece_ref, OLD.reference,
            OLD.source_ref, OLD.author_id, OLD.created_at)
        OR NEW.reason NOT IN (OLD.reason, '')
    THEN
        RAISE EXCEPTION 'Un mouvement de points ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER loyaltymovement_frozen BEFORE UPDATE OR DELETE ON crm_loyaltymovement
    FOR EACH ROW EXECUTE FUNCTION crm_loyaltymovement_frozen();

CREATE FUNCTION crm_loyaltystep_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un changement de niveau ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER loyaltystep_frozen BEFORE UPDATE OR DELETE ON crm_loyaltystep
    FOR EACH ROW EXECUTE FUNCTION crm_loyaltystep_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("crm", "0015_fidelite")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(RULES),
    ]

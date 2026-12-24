"""Immobilisations, budgets, trésorerie et consolidation : RLS, clés composées, budget approuvé
figé, cumul des amortissements limité à la base (RG-IMM-01)."""

from django.db import migrations

from apps.core.sql import composite, isolation

LEDGER, YEAR, PERIOD, ENTRY, LINE, ACCOUNT, DEPARTMENT, PARTY = (
    f"accounting_{name}"
    for name in (
        "ledger",
        "fiscalyear",
        "period",
        "entry",
        "entryline",
        "account",
        "department",
        "thirdparty",
    )
)
PLACE, FILE = "core_establishment", "core_storedfile"
FAMILY, ASSET, COST, COMPONENT, DEPRECIATION, COUNT, SIGHTING = (
    f"accounting_{name}"
    for name in (
        "assetfamily",
        "asset",
        "assetcost",
        "assetcomponent",
        "depreciation",
        "assetcount",
        "assetsighting",
    )
)
BUDGET, BUDGET_LINE, ALERT, SCHEDULE = (
    f"accounting_{name}" for name in ("budget", "budgetline", "budgetalert", "cashschedule")
)
GROUP, MEMBER, KNOWN, ELIMINATION = (
    f"accounting_{name}"
    for name in ("consolidation", "consolidationmember", "groupparty", "elimination")
)
TABLES = [
    FAMILY,
    ASSET,
    COST,
    COMPONENT,
    DEPRECIATION,
    COUNT,
    SIGHTING,
    BUDGET,
    BUDGET_LINE,
    ALERT,
    SCHEDULE,
    GROUP,
    MEMBER,
    KNOWN,
    ELIMINATION,
]
KEYS = [
    (FAMILY, "ledger_id", LEDGER),
    (FAMILY, "asset_account_id", ACCOUNT),
    (FAMILY, "depreciation_account_id", ACCOUNT),
    (FAMILY, "charge_account_id", ACCOUNT),
    (ASSET, "ledger_id", LEDGER),
    (ASSET, "family_id", FAMILY),
    (ASSET, "establishment_id", PLACE),
    (ASSET, "department_id", DEPARTMENT),
    (ASSET, "photo_id", FILE),
    (ASSET, "account_id", ACCOUNT),
    (ASSET, "service_entry_id", ENTRY),
    (ASSET, "exit_entry_id", ENTRY),
    (COST, "asset_id", ASSET),
    (COST, "line_id", LINE),
    (COMPONENT, "asset_id", ASSET),
    (COMPONENT, "depreciation_account_id", ACCOUNT),
    (COMPONENT, "charge_account_id", ACCOUNT),
    (DEPRECIATION, "component_id", COMPONENT),
    (DEPRECIATION, "period_id", PERIOD),
    (DEPRECIATION, "entry_id", ENTRY),
    (COUNT, "ledger_id", LEDGER),
    (COUNT, "establishment_id", PLACE),
    (SIGHTING, "count_id", COUNT),
    (SIGHTING, "asset_id", ASSET),
    (BUDGET, "ledger_id", LEDGER),
    (BUDGET, "year_id", YEAR),
    (BUDGET, "establishment_id", PLACE),
    (BUDGET_LINE, "budget_id", BUDGET),
    (BUDGET_LINE, "department_id", DEPARTMENT),
    (ALERT, "line_id", BUDGET_LINE),
    (SCHEDULE, "ledger_id", LEDGER),
    (GROUP, "ledger_id", LEDGER),
    (MEMBER, "consolidation_id", GROUP),
    (MEMBER, "ledger_id", LEDGER),
    (KNOWN, "third_party_id", PARTY),
    (KNOWN, "ledger_id", LEDGER),
    (ELIMINATION, "consolidation_id", GROUP),
    (ELIMINATION, "creditor_id", LEDGER),
    (ELIMINATION, "debtor_id", LEDGER),
]
RULES = f"""
CREATE FUNCTION accounting_depreciation_guard() RETURNS trigger AS $$
DECLARE
    base numeric;
    done numeric;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.component_id, NEW.period_id, NEW.entry_id, NEW.amount)
            IS DISTINCT FROM (OLD.component_id, OLD.period_id, OLD.entry_id, OLD.amount) THEN
        RAISE EXCEPTION 'Une dotation passée ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    SELECT cost - residual - opening INTO base FROM {COMPONENT} WHERE id = NEW.component_id;
    SELECT COALESCE(sum(amount), 0) INTO done FROM {DEPRECIATION}
        WHERE component_id = NEW.component_id AND active AND id <> NEW.id;
    IF NEW.active AND done + NEW.amount > base THEN
        RAISE EXCEPTION 'Le cumul des amortissements dépasse la base amortissable.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER depreciation_guard BEFORE INSERT OR UPDATE ON {DEPRECIATION}
    FOR EACH ROW EXECUTE FUNCTION accounting_depreciation_guard();

CREATE FUNCTION accounting_budget_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'brouillon' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'approuve' AND NEW.status = 'remplace'
            AND (NEW.year_id, NEW.establishment_id, NEW.number, NEW.approved_at, NEW.approved_by_id)
                = (OLD.year_id, OLD.establishment_id, OLD.number, OLD.approved_at,
                   OLD.approved_by_id) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Un budget approuvé ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER budget_frozen BEFORE UPDATE OR DELETE ON {BUDGET}
    FOR EACH ROW EXECUTE FUNCTION accounting_budget_frozen();

CREATE FUNCTION accounting_budget_line_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN target := OLD.budget_id; ELSE target := NEW.budget_id; END IF;
    IF (SELECT status FROM {BUDGET} WHERE id = target) <> 'brouillon' THEN
        RAISE EXCEPTION 'Un budget approuvé ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER budget_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON {BUDGET_LINE}
    FOR EACH ROW EXECUTE FUNCTION accounting_budget_line_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0019_immobilisations_budgets_consolidation")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(RULES),
    ]
